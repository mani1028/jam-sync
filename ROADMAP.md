# JamSync product roadmap

JamSync’s focus is fast, invitation-based listening rooms with Telugu discovery and a personal music library. The first product test is whether two friends can open a link and hear the same track quickly on everyday phones.

## Current release

- Responsive player and persistent controls, Telugu music picks, queue, room invites, and chat.
- YouTube search and direct links with an optional official Data API key and embedded playback.
- On-device audio imports, saved YouTube track references, and timestamped `.lrc` files.
- Offline app shell and local audio on a browser profile that has already loaded the app online.

## 1. Make shared listening dependable

- Add end-to-end release checks for host and guest controls, late joins, network loss, reconnects, and switching songs while a client buffers.
- Use server timestamps and one periodic position source per room. Account for lag before correcting playback. Add short-lived shared room persistence when running several server instances.
- Include moderation and host permissions, invite expiration, and a clear reconnect action.
- Track a warm room join target below 2 seconds at the 95th percentile, while measuring YouTube playback startup separately. Target less than 1 second between ready players on a stable connection.

## 2. Improve Telugu discovery and lyrics

- Build curated Telugu mixes by artist, film, decade, and mood. Support Telugu script and Romanized Telugu queries. Validate discovery against a fixed set of common and uncommon queries.
- Add an optional licensed lyrics provider with exact recording and duration matching. Keep file import available and label lyric coverage explicitly.
- Add playlists, recent tracks, and accountless sharing. Give users control over local history.
- Track provider quota, cache hit rate, and failed embeds. Keep the first-party compressed app shell under 100 KB and measure playback on low-end Android.

## 3. Add optional cloud accounts

- Use Supabase Auth and managed Postgres for user-owned playlists, favorites, and preferences when people want cross-device sync. Keep audio files on-device by default.
- Use the YouTube Data API for online catalog metadata. Continue using WebSockets for live room events. Persist room snapshots with expiration if restart recovery is needed.
- Test that each account can see only its own private library and that two devices converge after offline edits.

## 4. Decide on a native Android companion

- Prototype Android Media3 for files and licensed streams. Evaluate background playback, lock-screen controls, and crossfade on those sources.
- Pilot an installable web experience first. Build a native companion if everyday users need better device-file handling or native playback controls.
- Compare against Convx for player polish, OpenTune for library and lyrics depth, and OuterTune for local library workflows. Use fewer steps to join a room and reliably find Telugu music as the competitive tests.
