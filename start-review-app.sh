#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
PORT="${PORT:-8792}"
URL="http://127.0.0.1:${PORT}/studio"

if command -v lsof >/dev/null 2>&1 && lsof -iTCP:"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1; then
  echo "Reels Studio already running at $URL"
  open "$URL" 2>/dev/null || true
  exit 0
fi

echo "Starting Reels Studio + Swipe Review App at $URL ..."
(sleep 1 && open "$URL" 2>/dev/null || true) &
exec node review-app/server.js
