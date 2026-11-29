#!/usr/bin/env python3
"""Static accessibility smoke checks on the app shell."""
from pathlib import Path
import sys

html = (Path(__file__).resolve().parents[1] / "web" / "index.html").read_text(encoding="utf-8")
required = [
    'lang="en"',
    'aria-label="Main"',
    'aria-label="Playback"',
    'aria-label="Mobile"',
    'id="unified-search-input"',
    'for="jam-name"',
    'id="data-mode-select"',
    'id="settings-dialog"',
    'role="status"',
    'aria-live="polite"',
]
missing = [item for item in required if item not in html]
if missing:
    print("Missing accessibility markers:", missing)
    sys.exit(1)
if "Show password" in html:
    sys.exit(1)
print("a11y-smoke-ok")
