# Changelog

## 2026-06-27 — Mobile release (on `main`)

- Mobile-first UI with bottom tabs (Trending, Player, Queue, Jam)
- Trending playlists on startup by browser language
- YouTube IFrame playback (works in browser)
- Everyone in a jam has full playback control
- Low-bandwidth sync (2.5s interval)
- Removed Netlify MP3 catalog — YouTube only

## Test

```bash
git pull origin main
pip install -r requirements.txt
uvicorn app:app --reload
```

Live: https://jam1.onrender.com
