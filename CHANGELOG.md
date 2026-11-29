# Changelog

## 2026-11-30 — v4.1.0 (low-data architecture)

- Solo / Jam-lite / Jam-full bandwidth modes + Settings data controls
- Honest sync UI (RTT, median drift, YouTube best-effort label)
- Bounded artwork/metadata cache with storage usage + clear cache
- Architecture doc; UI smoke contracts; quality gates use project venv

## 2026-11-30 — v4.0.0 (authoritative sync + premium shell)

- Authoritative room playback state with NTP-style clock sync, scheduled play/seek, sequences
- Drift correction (rate/seek) for HTML5 audio; best-effort thresholds for YouTube embeds
- Jam rooms: codes, invite tokens, host transfer, collaborative/host-only permissions, rate limits
- UI: Home / Search / Jam / Library, compact dark tokens, Media Session, sleep timer, PWA shell v4
- Tests, quality gates, Render/env docs; see `docs/LIMITATIONS.md`

## 2026-06-27 — v3.2.3 (sync latency + UI stability)

- Faster jam sync: 1s updates, play/pause immediate, latency-adjusted position
- Remove backdrop-filter/gradient effects that caused WebGL flicker on mobile
- Fix broken loading overlay (was using missing Tailwind classes)
- Lighter skeleton animation; throttle progress bar repaints

## 2026-06-27 — v3.2.2 (playback errors)

- Filter label/VEVO uploads that block in-app embedding; prefer lyric videos
- Telugu trending/discover searches target "telugu song lyrics"
- Stop infinite "Cannot play" loop (max 4 skips, then pause)
- Embed-blocked videos skip immediately (no useless retries)
- YouTube privacy-enhanced player (nocookie) for better compatibility

## 2026-06-27 — v3.2.1 (sync fix)

- Stop echoing sync/song_change back to sender (fixes song restarting from 0)
- Same song: seek only, no full YouTube reload
- Wider seek threshold (4s) to reduce jitter on slow networks
- Guests no longer double-sync on join; reconnect sync only when needed

## 2026-06-27 — v3.2.0 (low internet + audio)

- Cached trending list (localStorage + server fallback playlist)
- Smaller thumbnails and slim WebSocket payloads on slow networks
- YouTube player: low quality mode, buffering retry, play error retry
- Adaptive sync interval (5s on 2G/3G/save-data)
- Server search timeout with instant Telugu fallback songs

## 2026-06-27 — v3.1.4

- Blue UI theme across the app
- Player tab: **Up Next** queue list directly below player with track numbers and count badge

## 2026-06-27 — v3.1.3

- Trending tab always loads **Telugu** songs (`lang=te`)

## 2026-06-27 — v3.1.2 (UI + jam hotfix)

- **Trending tab** — scrollable playlist list; tap any row to play
- **Player tab** — queue shown below controls; Play Random Songs button kept
- **Jam fix** — `active_jams` restored (required for Start Jam / `/create-jam`)

## 2026-06-27 — v3.1.1 (hotfix)

- **Restored** `active_jams` in-memory store (accidentally removed in v3.1.0 — broke `/health` and jam rooms)
- Added `scripts/verify.sh` to confirm you are not running old Synq/stream code

## 2026-06-27 — v3.1.0 (YouTube IFrame only — no server stream)

- **Removed** `/youtube/stream` — playback uses YouTube IFrame API in browser only
- Add/search/trending never call stream extraction (fixes "Failed to get YouTube stream")
- No-cache headers so Render/browser serves latest UI
- Check version: https://jam1.onrender.com/version should show `3.1.0`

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
