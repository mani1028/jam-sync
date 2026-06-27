#!/usr/bin/env bash
# Quick check: are you running JamSync v3.1+ (not the old Synq/stream build)?
set -euo pipefail
BASE="${1:-http://localhost:8000}"
echo "Checking $BASE ..."

version_json=$(curl -fsS "$BASE/version" 2>/dev/null) || {
  echo "FAIL: /version not found — you are on OLD code (Synq / stream API)."
  echo "  Fix: git pull origin main && pip install -r requirements.txt && restart server"
  echo "  Render: Manual Deploy from branch main, then re-check $BASE/version"
  exit 1
}

echo "$version_json" | grep -q '"3\.1' || {
  echo "FAIL: unexpected version: $version_json"
  exit 1
}

html=$(curl -fsS "$BASE/")
echo "$html" | grep -q 'tab-home' || {
  echo "FAIL: page missing new UI (tab-home). Hard-refresh browser or redeploy."
  exit 1
}
echo "$html" | grep -q 'getYouTubeStream' && {
  echo "FAIL: page still contains getYouTubeStream (old broken stream code)."
  exit 1
}

echo "OK: JamSync v3.1+ — iframe playback, no /youtube/stream"
echo "$version_json"
