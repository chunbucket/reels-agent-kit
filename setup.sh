#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

echo "==> Checking system tools (ffmpeg, yt-dlp, node, python3)..."
if command -v brew >/dev/null 2>&1; then
  for pkg in ffmpeg yt-dlp node; do
    if ! command -v "$pkg" >/dev/null 2>&1; then
      echo "Installing $pkg via Homebrew..."
      brew install "$pkg"
    fi
  done
else
  for cmd in ffmpeg node python3; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
      echo "Missing $cmd. Install Homebrew (https://brew.sh) or install $cmd manually."
      exit 1
    fi
  done
fi

echo "==> Setting up Python virtual environment (.venv)..."
PY="${PYTHON:-python3}"
if [ ! -d ".venv" ]; then
  "$PY" -m venv .venv
fi
.venv/bin/pip install --upgrade pip --quiet
.venv/bin/pip install pillow numpy librosa google-genai --quiet

if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "==> Created .env from .env.example (optional: add GEMINI_API_KEY for native video+audio analysis)"
fi

mkdir -p projects review-app/data review-app/media

echo ""
echo "Setup complete!"
echo "  1. Start the local swipe review app:  bash start-review-app.sh"
echo "  2. Open this folder in Claude Code, Codex, Cursor, or Hermes."
echo "  3. Edit style/TASTE.md anytime to tune your editing style."
