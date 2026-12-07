# Video Studio Harness

Entry point for every video or reels job in this workspace.
Core model: **compile video as code you can direct line by line — never generate AI video.**

## Workflow
1. **Scaffold** a new project folder under `projects/<slug>/` with `BRIEF.md`, `STORY.md`, `REVIEW.md`, `raw/`, `music/`, `reels/`, `out/`.
2. **Short Intake (before cutting):**
   Ask in one short message for anything missing:
   - Footage source (public Google Drive folder link or local folder path)
   - Creator handle & target niche/audience
   - Vibe / reference links (if none, search and pull 5–10 viral TikTok/IG refs in the niche yourself)
   - Target reel count (user specifies how many they need; default 20 if unspecified)
3. **Test-Cut Gate (never skip on a new project):**
   Before rendering a full batch, render **2–3 test cuts in distinct styles** (e.g., beat-synced recap montage, single-take original audio, framed/aesthetic cut) and publish them to the local swipe review app (`http://127.0.0.1:8792`). Get the user's pick before building the rest.
4. **Grooves (one file per stage):**
   - `BRIEF.md` — creator, handle, niche, count, links
   - `clips.json` — ffprobe metadata (`engine/drive_pull.py`)
   - `catalog.json` — deep clip analysis (`engine/analyze_video.py`, native Gemini video+audio or contact strips)
   - `STORY.md` — one-line narrative arc per reel (setup -> tension -> payoff) written BEFORE authoring `reel.json`
   - `reels/<Type>/<NN slug>/reel.json` — exact shot/caption/music spec
   - `REVIEW.md` — round notes and changes
5. **Pre-render Lint & QA:**
   - Gate every `reel.json` with `.venv/bin/python engine/lint.py projects/<slug>/reels/*/*/reel.json`. Fix every ERROR before rendering.
   - Render with `.venv/bin/python engine/reelkit.py --project projects/<slug> render`.
   - Run mechanical QA with `.venv/bin/python engine/framecheck.py --no-vlm <mp4>` (or full VLM if Ollama is installed), and if `GEMINI_API_KEY` is set, run `.venv/bin/python engine/analyze_video.py --qa <mp4>` so a native video model watches the finished cut + audio.
6. **Publish & Refine Loop:**
   - Publish to the local swipe app: `.venv/bin/python engine/publish_local.py --project projects/<slug> --set <slug> --handle @creator`.
   - When the user finishes swiping and leaving timecoded comments/dislikes, run:
     - `.venv/bin/python engine/hook_tracker.py <slug>`
     - `.venv/bin/python engine/feedback_report.py <slug>`
   - **Rule-first learning:** before fixing a recurring note, add it to `style/rules.json` and/or `style/TASTE.md` so the agent never repeats the mistake. Then recut only the affected reels into v2s and republish.
