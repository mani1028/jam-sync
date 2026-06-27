#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d ".venv" ]; then
  echo "Creating virtual environment..."
  python3 -m venv .venv
fi

# shellcheck disable=SC1091
source .venv/bin/activate

echo "Installing dependencies..."
python -m pip install --upgrade pip
pip install -r requirements.txt

echo ""
echo "Starting JamSync on http://localhost:8000"
echo "Version check: http://localhost:8000/version"
echo ""
python -m uvicorn app:app --reload --host 0.0.0.0 --port 8000
