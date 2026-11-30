"""Authoritative Jam room state, clock sync, and permission enforcement."""
from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

# Room capacity and resource bounds
MAX_PARTICIPANTS = 8
MAX_QUEUE_SIZE = 100
MAX_MESSAGE_CHARS = 500
MAX_USERNAME_LEN = 20
MIN_USERNAME_LEN = 3
ROOM_IDLE_TTL_SEC = 300
ROOM_HARD_TTL_SEC = 6 * 3600
INVITE_TOKEN_BYTES = 12
RATE_LIMIT_WINDOW_SEC = 1.0
RATE_LIMIT_MAX_MESSAGES = 20
MAX_WS_PAYLOAD_BYTES = 32_768

# Drift / scheduling defaults (documented engineering targets)
SCHEDULE_BASE_MS = 140
SCHEDULE_RTT_MULT = 1.25
SCHEDULE_JITTER_MULT = 1.5
SCHEDULE_MAX_MS = 1200
SCHEDULE_MIN_MS = 60
PREPARE_TIMEOUT_MS = 2500


def monotonic_ms() -> float:
    return time.monotonic() * 1000.0


def wall_ms() -> float:
    return time.time() * 1000.0


def validate_username(name: str) -> bool:
    if not name or len(name) < MIN_USERNAME_LEN or len(name) > MAX_USERNAME_LEN:
        return False
    return all(c.isalnum() or c in (" ", "-", "_") for c in name)


def validate_message(msg: str) -> bool:
    return bool(msg and 0 < len(msg.strip()) <= MAX_MESSAGE_CHARS)


def generate_room_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(6))


def generate_invite_token() -> str:
    return secrets.token_urlsafe(INVITE_TOKEN_BYTES)


@dataclass
class Participant:
    participant_id: str
    name: str
    role: str  # host | guest
    connected: bool = True
    last_heartbeat_ms: float = field(default_factory=monotonic_ms)
    ready: bool = False
    last_seq_acked: int = 0
    clock_offset_ms: float = 0.0
    rtt_ms: float = 0.0
    message_timestamps: List[float] = field(default_factory=list)


@dataclass
class PlaybackState:
    track: Optional[dict] = None
    provider: str = "none"
    playing: bool = False
    ref_position_sec: float = 0.0
    ref_server_ms: float = field(default_factory=wall_ms)
    playback_rate: float = 1.0
    scheduled_at_ms: Optional[float] = None
    sequence: int = 0
    version: int = 0
    queue_version: int = 0

    def expected_position(self, now_ms: Optional[float] = None) -> float:
        now = now_ms if now_ms is not None else wall_ms()
        if not self.playing:
            return self.ref_position_sec
        elapsed_sec = max(0.0, (now - self.ref_server_ms) / 1000.0)
        return self.ref_position_sec + elapsed_sec * self.playback_rate

    def snapshot(self) -> dict:
        return {
            "track": self.track,
            "provider": self.provider,
            "playing": self.playing,
            "ref_position_sec": self.ref_position_sec,
            "ref_server_ms": self.ref_server_ms,
            "playback_rate": self.playback_rate,
            "scheduled_at_ms": self.scheduled_at_ms,
            "sequence": self.sequence,
            "version": self.version,
            "queue_version": self.queue_version,
            "expected_position_sec": self.expected_position(),
        }


@dataclass
class Room:
    room_id: str
    code: str
    invite_token: str
    name: str
    private: bool
    host_id: str
    control_mode: str  # collaborative | host_only
    queue_mode: str  # collaborative | host_only
    created_at_ms: float = field(default_factory=wall_ms)
    last_activity_ms: float = field(default_factory=monotonic_ms)
    participants: Dict[str, Participant] = field(default_factory=dict)
    connections: Dict[Any, str] = field(default_factory=dict)  # websocket -> participant_id
    queue: List[dict] = field(default_factory=list)
    playback: PlaybackState = field(default_factory=PlaybackState)
    seen_event_ids: Set[str] = field(default_factory=set)
    shuffle: bool = False
    repeat: str = "off"  # off | one | all
    chat: List[dict] = field(default_factory=list)

    def touch(self) -> None:
        self.last_activity_ms = monotonic_ms()

    def participant_count(self) -> int:
        return sum(1 for p in self.participants.values() if p.connected)

    def host(self) -> Optional[Participant]:
        return self.participants.get(self.host_id)

    def public_participants(self) -> List[dict]:
        out = []
        for p in self.participants.values():
            if not p.connected:
                continue
            out.append({
                "id": p.participant_id,
                "name": p.name,
                "role": p.role,
                "ready": p.ready,
                "rtt_ms": round(p.rtt_ms, 1),
            })
        return out

    def room_snapshot(self, you_id: Optional[str] = None) -> dict:
        return {
            "type": "room_state",
            "room_id": self.room_id,
            "code": self.code,
            "name": self.name,
            "private": self.private,
            "host_id": self.host_id,
            "control_mode": self.control_mode,
            "queue_mode": self.queue_mode,
            "queue": self.queue,
            "shuffle": self.shuffle,
            "repeat": self.repeat,
            "participants": self.public_participants(),
            "playback": self.playback.snapshot(),
            "server_time_ms": wall_ms(),
            "you_id": you_id,
            "you_are_host": you_id == self.host_id if you_id else False,
            "invite_path": f"/?jam={self.room_id}&t={self.invite_token}",
            "max_participants": MAX_PARTICIPANTS,
        }

    def can_control_playback(self, participant_id: str) -> bool:
        if participant_id == self.host_id:
            return True
        return self.control_mode == "collaborative" and participant_id in self.participants

    def can_manage_queue(self, participant_id: str) -> bool:
        if participant_id == self.host_id:
            return True
        return self.queue_mode == "collaborative" and participant_id in self.participants

    def rate_limited(self, participant_id: str) -> bool:
        p = self.participants.get(participant_id)
        if not p:
            return True
        now = monotonic_ms()
        p.message_timestamps = [t for t in p.message_timestamps if now - t < RATE_LIMIT_WINDOW_SEC * 1000]
        if len(p.message_timestamps) >= RATE_LIMIT_MAX_MESSAGES:
            return True
        p.message_timestamps.append(now)
        return False

    def bump_playback(self, **kwargs) -> dict:
        for key, value in kwargs.items():
            setattr(self.playback, key, value)
        self.playback.sequence += 1
        self.playback.version += 1
        self.playback.ref_server_ms = wall_ms()
        self.touch()
        return self.playback.snapshot()

    def set_track(self, track: Optional[dict], playing: bool, position: float = 0.0,
                  scheduled_at_ms: Optional[float] = None) -> dict:
        provider = (track or {}).get("source") or ("youtube" if track else "none")
        return self.bump_playback(
            track=track,
            provider=provider,
            playing=playing,
            ref_position_sec=float(position or 0.0),
            playback_rate=1.0,
            scheduled_at_ms=scheduled_at_ms,
        )

    def apply_play_pause(self, playing: bool, position: Optional[float] = None,
                         scheduled_at_ms: Optional[float] = None) -> dict:
        pos = self.playback.expected_position() if position is None else float(position)
        return self.bump_playback(
            playing=playing,
            ref_position_sec=pos,
            scheduled_at_ms=scheduled_at_ms,
            playback_rate=1.0,
        )

    def apply_seek(self, position: float, playing: Optional[bool] = None,
                   scheduled_at_ms: Optional[float] = None) -> dict:
        return self.bump_playback(
            playing=self.playback.playing if playing is None else playing,
            ref_position_sec=float(position),
            scheduled_at_ms=scheduled_at_ms,
            playback_rate=1.0,
        )

    def compute_schedule_ms(self) -> float:
        rtts = [p.rtt_ms for p in self.participants.values() if p.connected and p.rtt_ms > 0]
        if not rtts:
            delay = SCHEDULE_BASE_MS
        else:
            rtts_sorted = sorted(rtts)
            p95 = rtts_sorted[min(len(rtts_sorted) - 1, int(len(rtts_sorted) * 0.95))]
            median = rtts_sorted[len(rtts_sorted) // 2]
            jitter = max(0.0, p95 - median)
            delay = SCHEDULE_BASE_MS + SCHEDULE_RTT_MULT * p95 + SCHEDULE_JITTER_MULT * jitter
        return wall_ms() + max(SCHEDULE_MIN_MS, min(SCHEDULE_MAX_MS, delay))

    def consume_finished_track(self) -> Optional[dict]:
        """Drop the finished track when repeat is off; return the next track to play."""
        current = self.playback.track or {}
        current_id = current.get("id")
        if self.repeat == "one" and current:
            return current
        if self.repeat == "off" and current_id:
            before = len(self.queue)
            self.queue = [track for track in self.queue if track.get("id") != current_id]
            if len(self.queue) != before:
                self.playback.queue_version += 1
            return self.queue[0] if self.queue else None
        return self.next_track_from_queue()

    def next_track_from_queue(self) -> Optional[dict]:
        if not self.queue:
            return None
        current = self.playback.track or {}
        current_id = current.get("id")
        idx = next((i for i, s in enumerate(self.queue) if s.get("id") == current_id), -1)
        if self.repeat == "one" and current:
            return current
        if idx == -1:
            return self.queue[0]
        nxt = idx + 1
        if nxt >= len(self.queue):
            if self.repeat == "all":
                return self.queue[0]
            return None
        return self.queue[nxt]

    def previous_track_from_queue(self) -> Optional[dict]:
        if not self.queue:
            return None
        current = self.playback.track or {}
        current_id = current.get("id")
        idx = next((i for i, s in enumerate(self.queue) if s.get("id") == current_id), -1)
        if idx <= 0:
            return self.queue[0]
        return self.queue[idx - 1]


class RoomStore:
    def __init__(self) -> None:
        self.rooms: Dict[str, Room] = {}
        self.code_index: Dict[str, str] = {}

    def create(self, host_name: str, room_name: str = "", private: bool = False,
               control_mode: str = "collaborative", queue_mode: str = "collaborative") -> Room:
        room_id = secrets.token_hex(4)
        while room_id in self.rooms:
            room_id = secrets.token_hex(4)
        code = generate_room_code()
        while code in self.code_index:
            code = generate_room_code()
        host_id = secrets.token_hex(4)
        room = Room(
            room_id=room_id,
            code=code,
            invite_token=generate_invite_token(),
            name=(room_name or f"{host_name}'s Jam")[:60],
            private=private,
            host_id=host_id,
            control_mode=control_mode if control_mode in {"collaborative", "host_only"} else "collaborative",
            queue_mode=queue_mode if queue_mode in {"collaborative", "host_only"} else "collaborative",
        )
        room.participants[host_id] = Participant(
            participant_id=host_id, name=host_name, role="host"
        )
        self.rooms[room_id] = room
        self.code_index[code] = room_id
        return room

    def get(self, room_id: str) -> Optional[Room]:
        return self.rooms.get(room_id)

    def get_by_code(self, code: str) -> Optional[Room]:
        rid = self.code_index.get((code or "").strip().upper())
        return self.rooms.get(rid) if rid else None

    def delete(self, room_id: str) -> None:
        room = self.rooms.pop(room_id, None)
        if room:
            self.code_index.pop(room.code, None)

    def cleanup_expired(self) -> List[str]:
        now_mono = monotonic_ms()
        now_wall = wall_ms()
        expired = []
        for room_id, room in list(self.rooms.items()):
            idle = (now_mono - room.last_activity_ms) / 1000.0
            age = (now_wall - room.created_at_ms) / 1000.0
            if idle > ROOM_IDLE_TTL_SEC or age > ROOM_HARD_TTL_SEC or room.participant_count() == 0:
                expired.append(room_id)
        for room_id in expired:
            self.delete(room_id)
        return expired


store = RoomStore()


def clock_sync_reply(client_send_ms: float) -> dict:
    recv = wall_ms()
    return {
        "type": "clock_sync",
        "t0": float(client_send_ms),
        "t1": recv,
        "t2": wall_ms(),
    }


def estimate_offset(t0: float, t1: float, t2: float, t3: float) -> tuple[float, float]:
    """NTP-inspired offset and RTT. Offset is server - client approximation for client correction."""
    rtt = (t3 - t0) - (t2 - t1)
    offset = ((t1 - t0) + (t2 - t3)) / 2.0
    return offset, max(0.0, rtt)
