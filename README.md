# JamSync

**Different places. Same beat.**

JamSync is a premium, ultra-lightweight music player focused on synchronized listening with friends. Each participant plays the same authorized source; the server exchanges room state, timestamps, and commands over WebSockets — not audio.

## Run locally

```bash
bash scripts/run.sh
```

Open [http://localhost:8000](http://localhost:8000).

```bash
bash scripts/verify.sh
python -m unittest discover -s tests -v
```

## Use

- **Home** — start/join a Jam, recent tracks, lightweight picks.
- **Free catalog (no music DB)** — Home Discover streams public **Audius** tracks; Search defaults to Audius. YouTube embed and optional Jamendo remain available.
- **Jam** — create/join rooms, invite link + room code, sync quality, chat.
- **Library** — local audio imports and saved track references (IndexedDB).

Playback shortcuts: `Space`, `←`/`→`, `N`/`P`, `/` for search.

## Sync engine

- Authoritative room playback state (track, position, rate, sequence, schedule time).
- NTP-inspired clock sync with RTT/jitter sampling.
- Scheduled play/seek with adaptive delay.
- Drift monitoring and rate/seek correction on HTML5 audio; best-effort for YouTube embeds.
- Host transfer, permissions, invite tokens, rate limits, reconnect recovery.
- **Data modes:** Auto / Low / Full — Solo, Jam-lite, and Jam-full for weak networks.
- **Storage:** Bounded artwork (≤10 MB) and metadata (≤2 MB) caches; clear from Settings.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/LIMITATIONS.md](docs/LIMITATIONS.md).

## Catalog

Set optional server env vars from [`.env.example`](.env.example):

- `YOUTUBE_DATA_API_KEY` — official YouTube Data API search
- `JAMENDO_CLIENT_ID` — Jamendo search/streams
- `AUDIUS_API_KEY` — optional Audius quota
- `CORS_ORIGINS` — production origins

Without keys, yt-dlp metadata and Audius public search still work where available.

## Deploy

See [docs/DEPLOY.md](docs/DEPLOY.md). Render blueprint: `render.yaml`. Health: `/health`.

## Layout

| Path | Purpose |
|---|---|
| `app.py` | FastAPI HTTP + WebSocket entry |
| `sync_room.py` / `jam_ws.py` | Authoritative rooms + sync protocol |
| `music_catalog.py` | Audius/Jamendo adapters |
| `web/` | App shell, player, sync client, PWA worker |

[MIT License](LICENSE)
