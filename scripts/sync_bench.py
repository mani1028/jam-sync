#!/usr/bin/env python3
"""Two-client sync smoke: clock sync + playback schedule delivery latency."""
from __future__ import annotations

import asyncio
import json
import statistics
import sys
import time
import urllib.parse
import urllib.request

try:
    import websockets
except ImportError:
    print("Install websockets: pip install websockets")
    sys.exit(1)

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8020"


def http_json(path: str):
    with urllib.request.urlopen(BASE + path, timeout=10) as resp:
        return json.loads(resp.read().decode())


async def client(name: str, jam_id: str, token: str, host_id: str | None = None):
    host = BASE.replace("http://", "").replace("https://", "")
    proto = "wss" if BASE.startswith("https") else "ws"
    qs = urllib.parse.urlencode({"username": name, "t": token, **({"pid": host_id} if host_id else {})})
    uri = f"{proto}://{host}/ws/jam/{jam_id}?{qs}"
    samples = []
    async with websockets.connect(uri) as ws:
        room = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        assert room.get("type") == "room_state"
        for _ in range(5):
            t0 = time.time() * 1000
            await ws.send(json.dumps({"type": "clock_sync", "t0": t0}))
            while True:
                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                if msg.get("type") == "clock_sync":
                    t3 = time.time() * 1000
                    rtt = (t3 - msg["t0"]) - (msg["t2"] - msg["t1"])
                    offset = ((msg["t1"] - msg["t0"]) + (msg["t2"] - t3)) / 2
                    samples.append({"rtt": rtt, "offset": offset})
                    break
                # drain other messages
        return room, samples, ws


async def main():
    created = http_json("/create-jam?name=BenchHost")
    jam_id = created["jam_id"]
    token = created["invite_token"]
    host_id = created["host_id"]

    host = BASE.replace("http://", "").replace("https://", "")
    proto = "wss" if BASE.startswith("https") else "ws"

    async with websockets.connect(
        f"{proto}://{host}/ws/jam/{jam_id}?{urllib.parse.urlencode({'username': 'BenchHost', 't': token, 'pid': host_id})}"
    ) as host_ws, websockets.connect(
        f"{proto}://{host}/ws/jam/{jam_id}?{urllib.parse.urlencode({'username': 'BenchGuest', 't': token})}"
    ) as guest_ws:
        # drain initial room_state
        for ws in (host_ws, guest_ws):
            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
            assert msg["type"] == "room_state"

        # clock samples from guest
        rtts = []
        for _ in range(8):
            t0 = time.time() * 1000
            await guest_ws.send(json.dumps({"type": "clock_sync", "t0": t0}))
            while True:
                msg = json.loads(await asyncio.wait_for(guest_ws.recv(), timeout=5))
                if msg.get("type") == "clock_sync":
                    t3 = time.time() * 1000
                    rtt = (t3 - msg["t0"]) - (msg["t2"] - msg["t1"])
                    rtts.append(rtt)
                    break

        track = {
            "id": "yt_dQw4w9WgXcQ",
            "video_id": "dQw4w9WgXcQ",
            "title": "Bench Track",
            "artist": "Bench",
            "source": "youtube",
            "duration": 213,
        }
        sent = time.time() * 1000
        await host_ws.send(json.dumps({
            "type": "song_change",
            "song": track,
            "is_playing": True,
            "position": 0,
            "schedule": True,
            "client_seq": 1,
            "event_id": "bench-1",
        }))

        delivery = None
        schedule_lead = None
        while True:
            msg = json.loads(await asyncio.wait_for(guest_ws.recv(), timeout=5))
            if msg.get("type") == "playback":
                delivery = time.time() * 1000 - sent
                pb = msg["playback"]
                if pb.get("scheduled_at_ms"):
                    schedule_lead = pb["scheduled_at_ms"] - msg.get("server_time_ms", time.time() * 1000)
                break

        rtts_sorted = sorted(rtts)
        report = {
            "base": BASE,
            "clock_rtt_ms": {
                "median": statistics.median(rtts),
                "p95": rtts_sorted[min(len(rtts_sorted) - 1, int(len(rtts_sorted) * 0.95))],
                "max": max(rtts),
                "n": len(rtts),
            },
            "command_delivery_ms": delivery,
            "schedule_lead_ms": schedule_lead,
            "note": "Localhost RTT/delivery only. Not audible output sync. YouTube embed drift not measured here.",
        }
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
