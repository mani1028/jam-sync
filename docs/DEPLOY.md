# JamSync deployment

## Local

```bash
bash scripts/run.sh
```

Open http://localhost:8000

Optional env vars: see `.env.example`.

Verify:

```bash
bash scripts/verify.sh http://localhost:8000
python -m unittest discover -s tests -v
```

## Render

1. Create a **Web Service** from this repo (or use `render.yaml`).
2. Runtime: Python. Build: `pip install -r requirements.txt`.
3. Start: `uvicorn app:app --host 0.0.0.0 --port $PORT`
4. Health check path: `/health`
5. Set secrets in the Render dashboard only (`YOUTUBE_DATA_API_KEY`, `JAMENDO_CLIENT_ID`, `CORS_ORIGINS`, …).
6. Deploy over HTTPS so the service worker and invite copy work.

### Free-tier limits (verify current Render docs)

- Cold starts after idle
- Ephemeral filesystem (in-memory rooms reset on restart)
- Single instance — room state is not shared across replicas
- WebSocket support exists but connections drop on restart/redeploy

The client reconnects with exponential backoff and requests `room_state` recovery after reconnect.

## Architecture note

Audio is **not** routed through JamSync. Each client plays the authorized source (YouTube embed, Audius/Jamendo stream, or local file). The server exchanges room state, timestamps, and commands only.
