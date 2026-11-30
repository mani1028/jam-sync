"""WebSocket jam protocol: authz, clock sync, scheduled playback, recovery."""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
from typing import Any, Optional

from fastapi import WebSocket, WebSocketDisconnect

from sync_room import (
    MAX_PARTICIPANTS,
    MAX_QUEUE_SIZE,
    MAX_WS_PAYLOAD_BYTES,
    Participant,
    Room,
    clock_sync_reply,
    store,
    validate_message,
    validate_username,
    wall_ms,
)

logger = logging.getLogger("uvicorn.error")


async def send_json(ws: WebSocket, data: dict) -> None:
    try:
        await ws.send_json(data)
    except Exception:
        logger.debug("ws send failed", exc_info=True)


async def broadcast(room: Room, message: dict, exclude: Optional[WebSocket] = None) -> None:
    dead = []
    for ws, pid in list(room.connections.items()):
        if ws is exclude:
            continue
        try:
            await ws.send_json(message)
        except Exception:
            dead.append(ws)
    for ws in dead:
        pid = room.connections.pop(ws, None)
        if pid and pid in room.participants:
            room.participants[pid].connected = False


def slim_track(track: Optional[dict]) -> Optional[dict]:
    if not track:
        return None
    source = track.get("source") or "youtube"
    if source in {"audius", "jamendo"}:
        return {
            "id": track.get("id"),
            "source": source,
            "title": track.get("title"),
            "artist": track.get("artist"),
            "duration": track.get("duration") or 0,
            "thumbnail": track.get("thumbnail"),
            "audio_url": track.get("audio_url") if source == "jamendo" else None,
        }
    vid = track.get("video_id") or str(track.get("id", "")).removeprefix("yt_")
    return {
        "id": track.get("id") or f"yt_{vid}",
        "video_id": vid,
        "title": track.get("title"),
        "artist": track.get("artist"),
        "duration": track.get("duration") or 0,
        "source": "youtube",
    }


async def emit_playback(room: Room, actor: str, exclude: Optional[WebSocket] = None) -> None:
    snap = room.playback.snapshot()
    await broadcast(room, {
        "type": "playback",
        "actor": actor,
        "playback": snap,
        "server_time_ms": wall_ms(),
    }, exclude=exclude)


async def emit_room(room: Room, exclude: Optional[WebSocket] = None) -> None:
    for ws, pid in list(room.connections.items()):
        if ws is exclude:
            continue
        await send_json(ws, room.room_snapshot(pid))


async def transfer_host(room: Room) -> Optional[str]:
    connected = [p for p in room.participants.values() if p.connected and p.participant_id != room.host_id]
    if not connected:
        return None
    nxt = connected[0]
    old = room.participants.get(room.host_id)
    if old:
        old.role = "guest"
    nxt.role = "host"
    room.host_id = nxt.participant_id
    room.touch()
    return nxt.participant_id


async def handle_disconnect(room: Room, ws: WebSocket, participant_id: str) -> None:
    room.connections.pop(ws, None)
    p = room.participants.get(participant_id)
    if p:
        p.connected = False
        p.ready = False
    room.touch()

    if participant_id == room.host_id:
        new_host = await transfer_host(room)
        if new_host:
            await broadcast(room, {
                "type": "host_transfer",
                "host_id": new_host,
                "participants": room.public_participants(),
                "server_time_ms": wall_ms(),
            })
            await emit_room(room)
        else:
            await broadcast(room, {"type": "jam_ended", "reason": "Everyone left the room"})
            store.delete(room.room_id)
            return
    else:
        await broadcast(room, {
            "type": "participants_update",
            "participants": room.public_participants(),
            "host_id": room.host_id,
        })

    if room.participant_count() == 0:
        store.delete(room.room_id)


async def jam_websocket(websocket: WebSocket, jam_id: str) -> None:
    await websocket.accept()
    params = dict(websocket.query_params)
    username = (params.get("username") or "Guest").strip()
    invite = (params.get("t") or params.get("token") or "").strip()
    resume_id = (params.get("pid") or "").strip()

    if not validate_username(username):
        await websocket.close(code=1008, reason="Invalid username")
        return

    room = store.get(jam_id)
    if not room:
        await websocket.close(code=1008, reason="Jam session not found")
        return

    if room.private and invite != room.invite_token and resume_id not in room.participants:
        await websocket.close(code=1008, reason="Invalid or expired invitation")
        return

    # Duplicate name check among connected participants
    for p in room.participants.values():
        if p.connected and p.name == username and p.participant_id != resume_id:
            await websocket.close(code=1008, reason="Username already taken")
            return

    if resume_id and resume_id in room.participants:
        participant_id = resume_id
        participant = room.participants[participant_id]
        participant.name = username
        participant.connected = True
        participant.last_heartbeat_ms = __import__("sync_room").monotonic_ms()
    else:
        if room.participant_count() >= MAX_PARTICIPANTS:
            await websocket.close(code=1008, reason="Room is full")
            return
        # First socket for pre-created host seat
        host = room.host()
        if host and not host.connected and host.name == username:
            participant_id = host.participant_id
            participant = host
            participant.connected = True
        elif host and not any(ws for ws, pid in room.connections.items() if pid == room.host_id) and host.name == username:
            participant_id = host.participant_id
            participant = host
            participant.connected = True
        else:
            participant_id = secrets.token_hex(4)
            participant = Participant(participant_id=participant_id, name=username, role="guest")
            room.participants[participant_id] = participant

    # Replace prior connection for same participant
    for old_ws, pid in list(room.connections.items()):
        if pid == participant_id and old_ws is not websocket:
            room.connections.pop(old_ws, None)
            try:
                await old_ws.close(code=4000, reason="Replaced by new connection")
            except Exception:
                pass

    room.connections[websocket] = participant_id
    room.touch()

    await send_json(websocket, room.room_snapshot(participant_id))
    await broadcast(room, {
        "type": "participants_update",
        "participants": room.public_participants(),
        "host_id": room.host_id,
    }, exclude=websocket)

    try:
        while True:
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=30)
            except asyncio.TimeoutError:
                await send_json(websocket, {"type": "heartbeat", "server_time_ms": wall_ms()})
                continue

            if len(raw.encode("utf-8")) > MAX_WS_PAYLOAD_BYTES:
                await send_json(websocket, {"type": "error", "code": "payload_too_large"})
                continue

            try:
                data = json.loads(raw)
            except Exception:
                continue

            if not isinstance(data, dict):
                continue

            if room.rate_limited(participant_id):
                await send_json(websocket, {"type": "error", "code": "rate_limited"})
                continue

            typ = data.get("type")
            room.touch()
            participant.last_heartbeat_ms = __import__("sync_room").monotonic_ms()

            event_id = data.get("event_id")
            if event_id:
                if event_id in room.seen_event_ids:
                    continue
                room.seen_event_ids.add(str(event_id))
                if len(room.seen_event_ids) > 500:
                    room.seen_event_ids = set(list(room.seen_event_ids)[-250:])

            client_seq = data.get("client_seq")
            if client_seq is not None:
                try:
                    cseq = int(client_seq)
                except (TypeError, ValueError):
                    continue
                if cseq <= participant.last_seq_acked:
                    continue
                participant.last_seq_acked = cseq

            if typ == "heartbeat":
                await send_json(websocket, {"type": "heartbeat", "server_time_ms": wall_ms()})

            elif typ == "clock_sync":
                t0 = data.get("t0")
                if t0 is None:
                    continue
                reply = clock_sync_reply(float(t0))
                await send_json(websocket, reply)

            elif typ == "ready":
                participant.ready = bool(data.get("ready", True))
                await broadcast(room, {
                    "type": "ready_status",
                    "participants": room.public_participants(),
                })

            elif typ == "sync_request":
                await send_json(websocket, room.room_snapshot(participant_id))

            elif typ in {"play", "pause", "seek", "song_change", "player_state_update", "song_ended",
                         "next", "previous", "room_init", "host_init"}:
                if not room.can_control_playback(participant_id):
                    await send_json(websocket, {"type": "error", "code": "forbidden", "action": typ})
                    continue
                await handle_playback_command(room, websocket, participant, data)

            elif typ in {"playlist_update", "queue_add", "queue_remove", "queue_reorder"}:
                if not room.can_manage_queue(participant_id):
                    await send_json(websocket, {"type": "error", "code": "forbidden", "action": typ})
                    continue
                await handle_queue_command(room, websocket, participant, data)

            elif typ == "set_modes":
                if participant_id != room.host_id:
                    await send_json(websocket, {"type": "error", "code": "forbidden", "action": typ})
                    continue
                if data.get("control_mode") in {"collaborative", "host_only"}:
                    room.control_mode = data["control_mode"]
                if data.get("queue_mode") in {"collaborative", "host_only"}:
                    room.queue_mode = data["queue_mode"]
                await emit_room(room)

            elif typ == "transfer_host":
                if participant_id != room.host_id:
                    await send_json(websocket, {"type": "error", "code": "forbidden", "action": typ})
                    continue
                target = data.get("participant_id")
                if target not in room.participants or not room.participants[target].connected:
                    await send_json(websocket, {"type": "error", "code": "not_found"})
                    continue
                room.participants[room.host_id].role = "guest"
                room.host_id = target
                room.participants[target].role = "host"
                await broadcast(room, {
                    "type": "host_transfer",
                    "host_id": target,
                    "participants": room.public_participants(),
                })
                await emit_room(room)

            elif typ == "end_room":
                if participant_id != room.host_id:
                    await send_json(websocket, {"type": "error", "code": "forbidden", "action": typ})
                    continue
                await broadcast(room, {"type": "jam_ended", "reason": f"{participant.name} ended the jam"})
                for ws in list(room.connections):
                    try:
                        await ws.close(code=1000, reason="Room ended")
                    except Exception:
                        pass
                store.delete(room.room_id)
                return

            elif typ == "chat_message":
                msg = data.get("message", "")
                if validate_message(msg):
                    chat = {
                        "type": "chat_message",
                        "sender": participant.name,
                        "sender_id": participant_id,
                        "message": msg.strip()[:500],
                        "timestamp": __import__("datetime").datetime.now().strftime("%H:%M"),
                        "is_host": participant_id == room.host_id,
                    }
                    room.chat = (room.chat + [chat])[-40:]
                    await broadcast(room, chat)

            elif typ == "leave":
                await handle_disconnect(room, websocket, participant_id)
                try:
                    await websocket.close(code=1000)
                except Exception:
                    pass
                return

    except WebSocketDisconnect:
        await handle_disconnect(room, websocket, participant_id)
    except Exception:
        logger.exception("Unexpected WebSocket error")
        await handle_disconnect(room, websocket, participant_id)
        try:
            await websocket.close(code=1011, reason="Internal server error")
        except Exception:
            pass


async def handle_playback_command(room: Room, ws: WebSocket, participant: Participant, data: dict) -> None:
    typ = data.get("type")
    schedule = bool(data.get("schedule", True))
    scheduled_at = room.compute_schedule_ms() if schedule else None

    if typ in {"room_init", "host_init"}:
        queue = data.get("playlist") or data.get("queue") or room.queue
        room.queue = [slim_track(t) for t in queue if t][:MAX_QUEUE_SIZE]
        room.playback.queue_version += 1
        track = slim_track(data.get("song") or data.get("track") or room.playback.track)
        playing = bool(data.get("is_playing", False))
        position = float(data.get("position", 0.0) or 0.0)
        room.set_track(track, playing, position, scheduled_at_ms=None)
        await emit_room(room)
        return

    if typ == "song_change":
        track = slim_track(data.get("song") or data.get("track"))
        position = float(data.get("position", 0.0) or 0.0)
        playing = bool(data.get("is_playing", True))
        # Notify prepare first
        await broadcast(room, {
            "type": "prepare",
            "track": track,
            "deadline_ms": wall_ms() + 2500,
            "server_time_ms": wall_ms(),
        })
        room.set_track(track, playing, position, scheduled_at_ms=scheduled_at)
        await emit_playback(room, participant.name)
        await broadcast(room, {
            "type": "queue_update",
            "queue": room.queue,
            "queue_version": room.playback.queue_version,
        })
        return

    if typ == "play":
        position = data.get("position")
        room.apply_play_pause(True, None if position is None else float(position), scheduled_at)
        await emit_playback(room, participant.name, exclude=None)
        return

    if typ == "pause":
        position = data.get("position")
        room.apply_play_pause(False, None if position is None else float(position), scheduled_at_ms=None)
        room.playback.scheduled_at_ms = None
        await emit_playback(room, participant.name)
        return

    if typ == "seek":
        position = float(data.get("position", 0.0) or 0.0)
        room.apply_seek(position, scheduled_at_ms=scheduled_at)
        await emit_playback(room, participant.name)
        return

    if typ == "player_state_update":
        # Authoritative update from controller — convert to play/pause with position
        playing = bool(data.get("is_playing", room.playback.playing))
        position = float(data.get("position", room.playback.expected_position()) or 0.0)
        video_id = data.get("video_id")
        current = room.playback.track or {}
        current_id = current.get("video_id") or str(current.get("id", "")).removeprefix("yt_")
        if video_id and current_id and video_id != current_id and video_id != current.get("id"):
            return
        if playing == room.playback.playing:
            # Position heartbeat from host — update reference without reschedule spam
            room.playback.ref_position_sec = position
            room.playback.ref_server_ms = wall_ms()
            room.playback.sequence += 1
            await emit_playback(room, participant.name, exclude=ws)
        else:
            room.apply_play_pause(playing, position, scheduled_at if playing else None)
            await emit_playback(room, participant.name)
        return

    if typ == "song_ended":
        queue_version_before = room.playback.queue_version
        nxt = room.consume_finished_track()
        if room.playback.queue_version != queue_version_before:
            await broadcast(room, {
                "type": "queue_update",
                "queue": room.queue,
                "queue_version": room.playback.queue_version,
                "actor": participant.name,
            })
        if nxt:
            await broadcast(room, {
                "type": "prepare",
                "track": nxt,
                "deadline_ms": wall_ms() + 2500,
                "server_time_ms": wall_ms(),
            })
            room.set_track(nxt, True, 0.0, scheduled_at_ms=scheduled_at)
        else:
            room.set_track(None, False, 0.0, scheduled_at_ms=None)
        await emit_playback(room, participant.name)
        return

    if typ == "next":
        nxt = room.next_track_from_queue()
        if not nxt:
            return
        await broadcast(room, {"type": "prepare", "track": nxt, "deadline_ms": wall_ms() + 2500, "server_time_ms": wall_ms()})
        room.set_track(nxt, True, 0.0, scheduled_at_ms=scheduled_at)
        await emit_playback(room, participant.name)
        return

    if typ == "previous":
        prev = room.previous_track_from_queue()
        if not prev:
            return
        await broadcast(room, {"type": "prepare", "track": prev, "deadline_ms": wall_ms() + 2500, "server_time_ms": wall_ms()})
        room.set_track(prev, True, 0.0, scheduled_at_ms=scheduled_at)
        await emit_playback(room, participant.name)
        return


async def handle_queue_command(room: Room, ws: WebSocket, participant: Participant, data: dict) -> None:
    typ = data.get("type")
    if typ == "playlist_update":
        queue = data.get("playlist") or data.get("queue") or []
        room.queue = [slim_track(t) for t in queue if t][:MAX_QUEUE_SIZE]
        room.playback.queue_version += 1
        if not room.playback.track and room.queue:
            room.set_track(room.queue[0], False, 0.0, scheduled_at_ms=None)
            await emit_playback(room, participant.name)
        await broadcast(room, {
            "type": "queue_update",
            "queue": room.queue,
            "queue_version": room.playback.queue_version,
            "actor": participant.name,
        })
        return

    if typ == "queue_add":
        track = slim_track(data.get("track") or data.get("song"))
        if not track:
            return
        if any(t.get("id") == track.get("id") for t in room.queue):
            return
        if len(room.queue) >= MAX_QUEUE_SIZE:
            await send_json(ws, {"type": "error", "code": "queue_full"})
            return
        room.queue.append(track)
        room.playback.queue_version += 1
        await broadcast(room, {
            "type": "queue_update",
            "queue": room.queue,
            "queue_version": room.playback.queue_version,
            "actor": participant.name,
        })
        return

    if typ == "queue_remove":
        track_id = data.get("track_id") or data.get("id")
        room.queue = [t for t in room.queue if t.get("id") != track_id]
        room.playback.queue_version += 1
        await broadcast(room, {
            "type": "queue_update",
            "queue": room.queue,
            "queue_version": room.playback.queue_version,
            "actor": participant.name,
        })
        return

    if typ == "queue_reorder":
        order = data.get("order") or []
        by_id = {t.get("id"): t for t in room.queue}
        new_q = [by_id[i] for i in order if i in by_id]
        for t in room.queue:
            if t.get("id") not in {x.get("id") for x in new_q}:
                new_q.append(t)
        room.queue = new_q[:MAX_QUEUE_SIZE]
        room.playback.queue_version += 1
        await broadcast(room, {
            "type": "queue_update",
            "queue": room.queue,
            "queue_version": room.playback.queue_version,
            "actor": participant.name,
        })
