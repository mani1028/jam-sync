# JamSync — Listen to YouTube Audio Together

[![Python](https://img.shields.io/badge/Python-3.9+-blue.svg)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110+-green.svg)](https://fastapi.tiangolo.com)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**JamSync** is a free, open-source, lightweight web app for listening to YouTube audio with friends in real time. One person hosts, everyone else joins via a share link — playback stays in sync.

## Live demo

[https://jam1.onrender.com](https://jam1.onrender.com)

![App Screenshot](Screenshot.jpeg)

## Features

- **Trending on startup** — language-based trending grid, tap to play instantly
- **Mobile-first UI** — bottom tabs, touch-friendly, works on phones
- **Everyone controls** — all jam participants can play, pause, seek, and queue
- **Low-bandwidth sync** — lightweight WebSocket updates every 2.5s (not every second)
- **Real-time sync** — play, pause, seek, and track changes stay aligned across devices
- **Shared playlist** — build a queue together
- **Jam rooms** — create a session, share a link, listen with friends
- **Live chat** — simple in-room messaging
- **Lightweight** — single Python file, no database, no build step

## Quick start (Mac / Linux)

> **Use branch `main`** (or `cursor/youtube-only-lightweight-42c9` — same code after sync).  
> There is **no `dev` branch**. After pull, check http://localhost:8000/version shows **3.1.0**.

### 1. Get the latest code

```bash
git clone https://github.com/mani1028/jam-sync.git
cd jam-sync
git pull origin main
```

### 2. One-command run (recommended)

```bash
bash scripts/run.sh
```

This creates `.venv`, installs `yt-dlp` + FastAPI, and starts the server.

### 3. Manual setup (if you already have a venv)

```bash
cd jam-sync
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install --upgrade pip
pip install -r requirements.txt    # fixes: ModuleNotFoundError: yt_dlp
python -m uvicorn app:app --reload --host 0.0.0.0 --port 8000
```

Open [http://localhost:8000](http://localhost:8000)

Verify install: [http://localhost:8000/version](http://localhost:8000/version) → should show `"version": "3.1.0"`

### Common errors

| Error | Fix |
|-------|-----|
| `No module named 'yt_dlp'` | Run `pip install -r requirements.txt` inside your venv |
| `couldn't find remote ref dev` | Use `git pull origin main` (there is no `dev` branch) |
| `uvicorn: command not found` | Use `python -m uvicorn app:app --reload` |
| Old UI / stream errors | Run `git pull origin main` and hard-refresh browser |

### Python version

- **Recommended:** Python 3.11 or 3.12
- Python 3.14 may work; if install fails, use 3.12: `brew install python@3.12`

### How to use

1. Click **Add Songs** to search YouTube or paste a link.
2. Click **Start Jam** to create a room and copy the invite link.
3. Friends open the link, enter a name, and join.
4. The host controls playback; everyone hears the same track in sync.

## Tech stack

| Layer | Technology |
|-------|------------|
| Backend | Python, FastAPI, WebSockets |
| Audio source | YouTube via [yt-dlp](https://github.com/yt-dlp/yt-dlp) |
| Frontend | HTML, Tailwind CSS (CDN), vanilla JavaScript |
| Real-time | WebSocket + zlib-compressed JSON |

## Project structure

```
jam-sync/
├── app.py              # FastAPI server + embedded frontend
├── requirements.txt    # Python dependencies
├── README.md           # This file
├── ROADMAP.md          # Planned improvements
├── LICENSE             # MIT
└── Screenshot.jpeg     # App preview
```

## Deployment

### Render (jam1.onrender.com)

**The live demo will keep showing "Failed to get YouTube stream" until you redeploy.**

1. Render dashboard → your web service → **Settings** → Branch = **`main`**
2. **Manual Deploy** → **Deploy latest commit**
3. Verify: `bash scripts/verify.sh https://jam1.onrender.com`

Expected: `/version` returns `3.1.0` and the UI shows **JamSync** with bottom tabs (Trending | Player | Queue | Jam), not white "Synq Player" / "Search Songs".

### Render / Railway / Fly.io

Set the start command:

```bash
uvicorn app:app --host 0.0.0.0 --port $PORT
```

Or use the included `render.yaml` blueprint (branch `main`, health check `/health`).

### Production (Gunicorn)

```bash
pip install gunicorn
gunicorn -k uvicorn.workers.UvicornWorker -w 2 -b 0.0.0.0:8000 app:app
```

**Notes:**

- Jam sessions are stored in memory and reset on server restart.
- Playback uses the **YouTube IFrame API in the browser** — there is no `/youtube/stream` endpoint.
- Keep `yt-dlp` updated for search/trending metadata.

## API overview

| Endpoint | Description |
|----------|-------------|
| `GET /` | Web UI |
| `GET /create-jam?name=Host` | Create a jam room |
| `GET /youtube/search?query=...` | Search YouTube |
| `GET /youtube/trending?lang=hi&limit=12` | Trending songs on startup |
| `GET /youtube/meta/{video_id}` | Video metadata |
| `GET /version` | App version (must be `3.1.0`+) |
| `GET /youtube/discover?lang=...` | Random language playlist |
| `WS /ws/jam/{jam_id}?username=...` | Real-time sync |

## Recent changes

- **v3.1** — YouTube IFrame playback only; removed `/youtube/stream` (fixes stream errors)
- Removed Netlify-hosted MP3 catalog
- Mobile-first UI with trending on startup
- Everyone in a jam can control playback

See [CHANGELOG.md](CHANGELOG.md) and [ROADMAP.md](ROADMAP.md).

## Contributing

1. Fork the repo
2. Create a branch (`git checkout -b feature/my-change`)
3. Commit and push
4. Open a pull request

## License

MIT — see [LICENSE](LICENSE).

## Contact

Mani Kanta — chelamalla.manikanta28@gmail.com  
Project: [https://github.com/mani1028/jam-sync](https://github.com/mani1028/jam-sync)
