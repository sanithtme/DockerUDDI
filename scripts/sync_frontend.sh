#!/usr/bin/env bash
# Copy the single browser UI (frontend/static) into both Python packages that serve it:
#   demo_web       - in-container web UI   (demo web)
#   workspace_web  - host workspace portal (demo-portal)
# The UI detects which server it is talking to via /api/health "mode".
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
for target in demo_web workspace_web; do
  dest="$ROOT/backend/src/$target/static"
  mkdir -p "$dest"
  rm -f "$dest"/*
  cp "$ROOT/frontend/static/"* "$dest/"
done
echo "Frontend synchronized into demo_web and workspace_web package assets."
