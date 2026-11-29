#!/usr/bin/env bash
set -euo pipefail
base="${1:-http://localhost:8000}"

version=$(curl -fsS "$base/version")
[[ "$version" == *'"sync":"authoritative-v1"'* ]]
html=$(curl -fsS "$base/")
[[ "$html" == *'tab-library'* && "$html" == *'player-bar'* && "$html" == *'tab-jam'* && "$html" == *'data-tab="search"'* ]]
for asset in /assets/player.css /assets/player.js /assets/library.js /assets/sync.js /assets/storage_cache.js /assets/rotation.webp /sw.js; do
    curl -fsS "$base$asset" -o /dev/null
done
html=$(curl -fsS "$base/")
[[ "$html" == *'data-mode-select'* && "$html" == *'storage_cache.js'* && "$html" == *'low-data-toggle'* ]]

# Room create + join-by-code smoke
create=$(curl -fsS "$base/create-jam?name=VerifyHost")
jam_id=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["jam_id"])' <<<"$create")
code=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["code"])' <<<"$create")
curl -fsS "$base/join-jam?code=$code" | grep -q "$jam_id"
curl -fsS "$base/get-jam-playlist/$jam_id" | grep -q '"playlist"'
curl -fsS "$base/health" | grep -q '"status":"ok"'

printf 'JamSync player, sync assets, rooms, and health checks passed.\n%s\n' "$version"
