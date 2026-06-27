# JamSync Roadmap

This document outlines what changed recently and what is planned next.

## Completed (this release)

- [x] Remove Netlify static MP3 storage and manifest
- [x] YouTube-only audio via direct stream extraction (yt-dlp)
- [x] Store playlists by `video_id`; resolve fresh URLs at playback
- [x] Enforce host-only controls (server + client)
- [x] Fix guest auto-play on playlist render
- [x] Fix dead playlist management → Clear Playlist
- [x] Paste YouTube link / URL search support
- [x] Simplify autoplay and next-track logic in jam sessions
- [x] Update README and project branding to JamSync

## Short term

- [ ] Split `app.py` into `main.py`, `routes/`, and `static/` for maintainability
- [ ] Pin and auto-update `yt-dlp` in CI
- [ ] Host handoff when the host disconnects (instead of ending the session)
- [ ] Persist rooms briefly in Redis for deploy/restart resilience
- [ ] Optional server-side audio proxy for CORS/expiry edge cases
- [ ] PWA support (installable, offline shell)

## Medium term

- [ ] Room passwords or invite tokens
- [ ] Queue voting (guests suggest, host approves)
- [ ] Spotify / SoundCloud adapters (same sync model)
- [ ] Docker image for one-command deploy
- [ ] Rate limiting on YouTube extraction endpoints

## Long term

- [ ] Self-hosted relay for regions where direct YouTube streams fail
- [ ] Mobile-native wrapper (Capacitor / Tauri)
- [ ] Optional user accounts and saved playlists

## Known limitations

| Limitation | Workaround |
|------------|------------|
| YouTube URLs expire after a few hours | App re-fetches via `/youtube/stream/{video_id}` |
| Sessions lost on server restart | Re-create jam and re-share link |
| Host leaving ends the session | Host should stay connected or re-host |
| No video — audio only | By design for lightweight listening |
| yt-dlp can break when YouTube changes | Update `yt-dlp` regularly |

## Architecture (target)

```mermaid
flowchart LR
    Browser -->|WebSocket| FastAPI
    Browser -->|search / stream| FastAPI
    FastAPI -->|extract audio URL| YouTube
    Browser -->|HTML5 audio| CDN[googlevideo.com]
```

## How to help

Pick an unchecked item, open an issue to discuss approach, then submit a PR. Small, focused changes are preferred.
