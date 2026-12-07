# Social Reels Production Craft & Edge Cases

Always read `style/TASTE.md` and `style/rules.json` before authoring. Anything the user puts in `style/TASTE.md` overrides defaults here.

## Batch Size & Deliverables
- Confirm the exact reel count the user wants on intake (default 20 if unspecified; no hard cap).
- Each reel gets **one caption** (no a/b/c caption variants).
- Output goes into one flat folder: `projects/<slug>/out/NN - slug.mp4`.
- Generate `CAPTIONS.txt` alongside the batch with one post description per reel, hashtags, and which song to pick in-app.

## Footage Intake & Traps
- **Google Drive folders:** `engine/drive_pull.py` downloads public ("anyone with the link") folders in parallel with atomic `.part` renames so interrupted downloads never leave corrupt files.
- **Sideways phone clips:** Phone cameras sometimes embed `rotation=-90` on sideways footage. Always check frames/catalog `sideways: true`; fix by adding `"rot": "transpose=1"` (or `transpose=2`) in `clips.json` and swapping `w`/`h`. Never store numeric rotation in `rot` (ffmpeg expects a filter string).
- **Client identity:** If there are multiple people in the clips, confirm which person is the creator before writing first-person ("me"/"my") hooks.
- **Landscape clips:** Do not blindly 9:16-crop wide shots (it zooms in ~3x and looks bad). Use `"land": "fit"` (full width with bars) or `"land": "letterbox"` when the subject is wide.
- **Clip variety:** Cap any single clip at 3–4 reels per batch so reels don't feel like near-duplicates.

## Captions (House Style)
- **One hook line on shot 1 (<= 5–6 words, held <= 2s), then no text.** A reel with zero text is also fine.
- **Hooks must work cold** — no "and then", no unexplained pronouns, no narrating what is already visible on screen ("fire", "crowd", "sunset").
- **Plain, human, first-person voice.** Avoid AI/millennial templates ("pov:", "my roman empire", "nobody: / me:", "era", "therapy").
- **Safe zones:** Keep text in the middle band (`y` 0.35–0.75, centered around `x` 0.44 when `y >= 0.45` to clear the right-hand like/share rail). Never put text at the very top or very bottom.
- **No emoji in burned-in captions:** TikTok Sans has no color emoji glyphs (they render as empty boxes). Put emoji in `CAPTIONS.txt` instead.

## Pacing, Framing & Photo Overlays
- **First 2 seconds decide retention:** Open on a person doing something or reacting with instant motion — never empty atmosphere, a static product, or walking in.
- **Something changes every 1.5–2.0s** on montages (cut, photo overlay appearing, or background cutting under an overlay).
- **Never fade to black** (anywhere, especially the end). Cut on motion so the reel loops cleanly.
- **No Ken Burns / push-in zooms.** Keep `zoom: 1.0`.
- **Photos / Polaroids:** Overlay flat (`"ov": {"still": "raw/photo.jpg", "w": 0.66, "xc": 0.5, "yc": 0.5, "s": 0.0}`) over playing footage rather than black-background stills. No drop shadow, no zoom, no caption on top of the photo, never reuse the same photo twice in one reel.

## Music & Audio QC
- **Strict single audio source:** Either music only (`orig_audio: 0`, every shot `a: 0`) OR original clip audio only (`music: null`, `orig_audio: 1.0`) OR voiceover only. `reelkit.py` and `lint.py` both block mixed audio.
- **Different sound per reel** (max 2x per batch).
- **Skip bad tracks:** Avoid generic commercial stock music, tracks with stray creator voiceovers, and explicit/slur tracks.
- **Hook window:** Use `engine/beats.py` (`librosa`) to snap cuts to real beats and pick the loudest window capped at 80% of track length (so it doesn't grab the outro).
- **Match vibe to creator:** Match genre/energy to the niche in `style/TASTE.md`.

## Native Video Analysis & QA
- If `GEMINI_API_KEY` is set in `.env`, run `engine/analyze_video.py --project projects/<slug>` to analyze raw 480p video+audio natively (captures motion stability, spoken tone, laughs, and exact `in/out` timestamps in one pass).
- After rendering, run `engine/framecheck.py --no-vlm <mp4>` on every reel, and `engine/analyze_video.py --qa <mp4>` to watch the finished cut + audio before publishing to the swipe app.
- For 4K masters after the user approves the 1080p cuts: run `RK4K=1 .venv/bin/python engine/reelkit.py --project projects/<slug> render`.
