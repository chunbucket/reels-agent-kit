# Reels Agent Kit

A self-contained, local Reels/TikTok editing agent + Instagram-style swipe review app for macOS.

Open this folder in **Claude Code**, **Codex**, **Cursor**, or **Hermes**, drop a Google Drive link (or local folder) of raw phone footage, review the generated cuts on a local swipe app with timecoded comments, and tune the agent's style to your own taste.

## Quick Start (3 steps)

### 1. Run setup (once)
```bash
bash setup.sh
```
This installs `ffmpeg`, `yt-dlp`, `node` (via Homebrew if missing), creates `.venv` with the Python dependencies (`pillow`, `numpy`, `librosa`, `google-genai`), and creates `.env` from `.env.example`.

Optional (recommended): paste a free/paid `GEMINI_API_KEY` into `.env` so the agent can watch and listen to raw clips natively with Gemini's video+audio API instead of static frame strips.

### 2. Open the local Reels Studio & Swipe Review App
Double-click **`Open Review App.command`** in Finder (or run `bash start-review-app.sh`).
It opens **`http://127.0.0.1:8792/studio`** in your browser where you can:
- **Choose a local folder** right from Finder (no Google Drive upload needed) — or paste a public Google Drive link
- Set your handle, vibe, and exact reel count, then click **Import & Probe Clips**
- Edit `style/TASTE.md` visually in the browser
- Click **Login to Vercel** and **Deploy to Vercel** to publish a shareable `*.vercel.app` swipe link under your own Vercel account
- Switch to the **Swipe Review Feed** (`http://127.0.0.1:8792`) to watch cuts with one-tap sound, scrub, like/dislike, and leave **timecoded comments**

### 3. Open this folder in your AI coding agent
Open this folder in **Claude Code**, **Codex**, **Cursor**, or **Hermes** (`CLAUDE.md` and `AGENTS.md` auto-load the full agent brain) and say:

> Cut 20 reels from this Google Drive link: https://drive.google.com/drive/folders/... — handle @myhandle, vibe is casual travel recap.

The agent will:
1. Pull & probe your clips (`engine/drive_pull.py`)
2. Catalog every usable moment (`engine/analyze_video.py`)
3. Make **2–3 test cuts** first and publish them to your local swipe app so you pick a direction
4. Lint and render the full batch (whatever count you requested) and publish to your swipe app
5. Read your timecoded comments + dead hooks (`engine/feedback_report.py`, `engine/hook_tracker.py`), update your style rules, and recut v2s

## How to Tune the Agent to Your Style
- **Edit `style/TASTE.md`** in plain English (voice, caption length, pacing, music genre, framing).
- **Edit `style/rules.json`** to add, tweak, or disable (`"active": false`) any mechanical or judgment rule.
- **Or just leave comments in the swipe app** and tell your agent: *"Read my review app feedback, update my rules, and recut."*

## Folder Map
- `CLAUDE.md` / `AGENTS.md` — agent startup instructions
- `skills/` — editing harness (`video-studio.md`) and reels craft/edge cases (`reels-production.md`)
- `style/` — your customizable `TASTE.md` and `rules.json`
- `engine/` — `reelkit.py` (ffmpeg renderer), `lint.py`, `drive_pull.py`, `analyze_video.py`, `beats.py`, `framecheck.py`, `publish_local.py`, `hook_tracker.py`, `feedback_report.py`
- `review-app/` — zero-dependency local Node.js swipe review app
- `fonts/` — TikTok Sans + Alte Haas Grotesk Bold
