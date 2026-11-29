# JamSync architecture (low bandwidth / low storage)

## Principles

1. Control plane ≠ media plane — server never routes audio.
2. Assume weak networks — Solo / Jam-lite / Jam-full modes.
3. Bound every cache — PWA shell, artwork ≤10 MB, metadata ≤2 MB.
4. One FastAPI process until multi-instance is required.
5. Honest sync metrics — RTT + median drift; YouTube labeled best-effort.

## Modes

| Mode | Trigger | Behavior |
|---|---|---|
| Solo | Not in a room | No WebSocket |
| Solo-low | Low data / slow network | Tiny thumbs, longer fetch timeout |
| Jam-lite | Low data or high RTT/jitter | 3s position heartbeats, 2s drift checks |
| Jam-full | Good network in a room | 1s heartbeats/drift, scheduled play |

## Modules

- `sync_room.py` / `jam_ws.py` — authoritative rooms
- `web/sync.js` — clock + drift client
- `web/storage_cache.js` — LRU artwork/metadata bounds
- `web/player.js` — playback + UI + bandwidth policy

See `LIMITATIONS.md` and `DEPLOY.md`.
