#!/usr/bin/env python3
"""Fail closed on obvious secrets in tracked source (not a full scanner)."""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules", ".engineering"}
PATTERNS = [
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN (RSA |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"(?i)api[_-]?key\s*=\s*['\"][A-Za-z0-9_\-]{20,}['\"]"),
    re.compile(r"(?i)secret\s*=\s*['\"][^'\"]{12,}['\"]"),
]

hits = []
for path in ROOT.rglob("*"):
    if not path.is_file():
        continue
    if any(part in SKIP_DIRS for part in path.parts):
        continue
    if path.suffix not in {".py", ".js", ".html", ".css", ".md", ".yml", ".yaml", ".txt", ".sh", ".json"}:
        continue
    if path.name in {".env"}:
        continue
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        continue
    for pat in PATTERNS:
        if pat.search(text):
            # Allow documented placeholders in .env.example
            if path.name == ".env.example":
                continue
            hits.append(f"{path.relative_to(ROOT)}: {pat.pattern}")

if hits:
    print("Potential secrets found:")
    print("\n".join(hits))
    sys.exit(1)
print("secret-scan-ok")
