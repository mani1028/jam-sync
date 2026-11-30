#!/usr/bin/env python3
"""Lightweight UI contract smoke (no browser binary required)."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
css = (ROOT / "web" / "player.css").read_text(encoding="utf-8")
js = (ROOT / "web" / "player.js").read_text(encoding="utf-8")
storage = (ROOT / "web" / "storage_cache.js").read_text(encoding="utf-8")

checks = [
    ("primary nav tabs", all(f'data-tab="{t}"' in html for t in ("home", "search", "jam", "playlist", "library"))),
    ("mobile nav present", 'class="mobile-nav"' in html),
    ("design tokens", "--bg: #101010" in css and "--surface: #191919" in css),
    ("no remote font CSS", "fonts.googleapis" not in html),
    ("system font stack", "system-ui" in css),
    ("low data class support", "low-data" in css and "applyDataModeUi" in js),
    ("media session", "mediaSession" in js),
    ("storage cache module", "JamSyncStorage" in storage and "evictLru" in storage and "putPlaylist" in storage),
    ("honest youtube label", "YouTube best-effort" in js),
    ("prefer free streams in jam", "preferFreeStreamIfAvailable" in js),
    ("progressive search", "Checking free streams" in js or "search-progress" in js),
    ("desktop side player", "has-side-player" in css and "syncSidePlayerLayout" in js),
    ("consume finished tracks", "consumeFinishedPlaylistTrack" in js),
    ("start jam from playlist", "startJamWithPlaylist" in js),
]

html_extra = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
checks.append(("gesture + playlist modules", "gestures.js" in html_extra and "playlists_api.js" in html_extra))
checks.append(("playlist export/import", "export-playlists-btn" in html_extra and "import-playlists-json" in html_extra))

failed = [name for name, ok in checks if not ok]
if failed:
    print("UI smoke failed:", ", ".join(failed))
    sys.exit(1)
print("ui-smoke-ok", len(checks))
