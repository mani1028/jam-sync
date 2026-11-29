# Known limitations (verified / documented)

## Synchronization

- **YouTube IFrame API** does not expose reliable sub-frame seeking or stable playback-rate control for sync. Drift correction for YouTube uses larger seek thresholds (~1.2–1.6 s) and best-effort position updates. The UI labels this **YouTube best-effort**. Sub-30 ms audible sync is **not** claimed for YouTube embeds.
- **HTML5 audio** (Audius, Jamendo, local files) supports finer seeking and temporary rate correction (0.98×–1.02×). Measured browser `currentTime` drift is not the same as audible output sync (Bluetooth/OS buffering still apply).
- Sync badge shows quality class, RTT, and median drift estimate — not headphone A/B proof.
- **Jam-lite** (low data / high RTT) slows heartbeats; do not expect “Excellent” sync on 2G.
- Clock sync is NTP-inspired at the application layer; it estimates offset/RTT and does not require accurate device wall clocks.
- In-memory rooms are lost on process restart. Clients reconnect and show an ended/expired room if state is gone.

## Providers

- **No local music DB:** Discover/Home defaults to **Telugu / India** via public Audius search (`/music/trending?lang=te`). Audio streams from Audius; JamSync only proxies metadata. Coverage depends on what artists uploaded to Audius (not a full Tollywood catalog).
- Metadata/search APIs do not grant DRM-free full-catalog streaming rights beyond each provider’s terms.
- YouTube has **no official audio-only stream** for third-party apps. JamSync uses the official IFrame embed only, requests the lowest available quality, and keeps the video surface minimal (artwork-first UI). Blocked/embedding-restricted videos are skipped when detected.
- Unofficial YouTube audio URL extraction (e.g. googlevideo progressive audio) is **not** used — it violates YouTube terms and is intentionally out of scope.
- Home Discover prefers **Audius** Telugu/India HTML5. Text search queries **YouTube first**, then matching **Audius / Jamendo / Internet Archive** streams in parallel.
- Internet Archive coverage is whatever the public has uploaded (often incomplete for commercial Telugu film songs). Rights vary by item; JamSync only links public `archive.org` audio files.
- Jamendo requires a free `JAMENDO_CLIENT_ID` from Jamendo’s developer portal. Audius works with only `app_name`; optional `AUDIUS_API_KEY` for higher limits.
- Local files in Library are per-browser IndexedDB — still no server music database.

## Product scope

- No managed user accounts or cross-device cloud library yet (IndexedDB is per browser profile).
- Room capacity starts at 8 participants.
- Cache bounds: artwork/metadata are not aggressively persisted server-side; PWA shell cache is versioned and replaceable.
