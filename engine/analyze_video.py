#!/usr/bin/env python3
"""Native video+audio clip analyzer (Gemini Video API) with contact-sheet fallback.

Modes:
  1) Catalog raw clips -> <project>/catalog.json:
     python3 engine/analyze_video.py --project projects/<slug>
  2) Watch a rendered reel (video + audio) for QA:
     python3 engine/analyze_video.py --qa projects/<slug>/out/01\ -\ slug.mp4

Requires GEMINI_API_KEY in environment or .env for native video+audio analysis.
Without GEMINI_API_KEY, generates contact-sheet strips in <project>/strips/ so any vision-capable AI can catalog them.
"""
import argparse
import json
import os
import subprocess
import sys
import time

KIT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_env():
    for p in (os.path.join(KIT_ROOT, ".env"), ".env"):
        if os.path.exists(p):
            for ln in open(p):
                ln = ln.strip()
                if ln and not ln.startswith("#") and "=" in ln:
                    k, v = ln.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def downscale_proxy(src_path, out_path):
    if os.path.exists(out_path) and os.path.getsize(out_path) > 10_000:
        return out_path
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", src_path,
            "-vf", "scale='min(480,iw)':-2,fps=15",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
            "-c:a", "aac", "-b:a", "64k", "-ac", "1", out_path,
        ],
        check=True,
    )
    return out_path


def make_contact_strip(src_path, dur, out_jpg):
    n = 8 if dur <= 16 else min(24, int(dur // 2))
    fps = max(0.1, n / max(dur, 0.5))
    cols = min(8, n)
    rows = (n + cols - 1) // cols
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", src_path,
            "-vf", f"fps={fps:.4f},scale=240:-2,tile={cols}x{rows}",
            "-frames:v", "1", out_jpg,
        ],
        check=True,
    )
    return out_jpg


CATALOG_PROMPT = """You are cataloging a raw phone video clip for a short-form vertical Reels editor.
Watch AND listen to the entire clip and return ONLY valid JSON matching this schema:
{
  "what_happens": "concise 1-2 sentence description of the action",
  "setting": "location/lighting",
  "people": "who is visible (note if selfie/facing camera)",
  "sideways": false,
  "action_level": "high | medium | low",
  "camera_stability": "steady | handheld_ok | shaky | mid_pan",
  "audio_notes": "spoken lines, laughs, crowd energy, or silent/wind",
  "hook_strength": 1,
  "best_window": {"in": 0.0, "out": 2.0, "why": "exact best moment"},
  "usable_windows": [{"in": 0.0, "out": 2.0, "action": "what happens"}],
  "avoid_for": ["blur", "pocket", "shaky", "empty_start"]
}
Set hook_strength from 1 (boring/static) to 10 (instant person-in-motion or strong reaction).
Timestamps must be accurate to within 0.2s."""

QA_PROMPT = """You are QA for a finished vertical Instagram Reel. Watch AND listen to the entire video.
Return ONLY valid JSON:
{
  "pass": true,
  "hook_holds_first_2s": true,
  "audio_issues": "none | mixed_audio | dead_air | clipped | abrupt_cut",
  "caption_issues": "none | over_face | cut_off | unreadable | too_long | describes_footage",
  "pacing_notes": "concise note on cut rhythm and ending loop",
  "fixes": ["specific timestamped fix if pass is false"]
}"""


def gemini_video_call(video_path, prompt, model="gemini-2.5-flash"):
    from google import genai

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    uploaded = client.files.upload(file=video_path)
    while uploaded.state.name == "PROCESSING":
        time.sleep(1.5)
        uploaded = client.files.get(name=uploaded.name)
    if uploaded.state.name != "ACTIVE":
        raise RuntimeError(f"Gemini file upload failed: {uploaded.state.name}")
    try:
        resp = client.models.generate_content(
            model=model,
            contents=[uploaded, prompt],
            config={"response_mime_type": "application/json"},
        )
        return json.loads(resp.text)
    finally:
        try:
            client.files.delete(name=uploaded.name)
        except Exception:
            pass


def catalog_project(project_dir, model):
    proj = os.path.abspath(project_dir)
    clips = json.load(open(os.path.join(proj, "clips.json")))
    cat_path = os.path.join(proj, "catalog.json")
    existing = json.load(open(cat_path)) if os.path.exists(cat_path) else {}
    has_key = bool(os.environ.get("GEMINI_API_KEY"))

    proxy_dir = os.path.join(proj, "tmp", "proxies")
    strip_dir = os.path.join(proj, "strips")
    os.makedirs(proxy_dir, exist_ok=True)
    os.makedirs(strip_dir, exist_ok=True)

    for c in clips:
        cid = c["id"]
        if cid in existing and existing[cid].get("what_happens"):
            continue
        src_p = os.path.join(proj, c["file"])
        if has_key:
            print(f"[{cid}] native video+audio analysis ({c['dur']}s)...", flush=True)
            proxy = downscale_proxy(src_p, os.path.join(proxy_dir, f"{cid}.mp4"))
            try:
                res = gemini_video_call(proxy, CATALOG_PROMPT, model=model)
                res.update(id=cid, file=c["file"], dur=c["dur"], w=c["w"], h=c["h"])
                existing[cid] = res
                json.dump(existing, open(cat_path, "w"), indent=1)
            except Exception as e:
                print(f"  WARN {cid}: {e}")
        else:
            jpg = os.path.join(strip_dir, f"{cid}.jpg")
            make_contact_strip(src_p, c["dur"], jpg)
            existing[cid] = dict(id=cid, file=c["file"], dur=c["dur"], w=c["w"], h=c["h"], strip=f"strips/{cid}.jpg")
            print(f"[{cid}] generated contact strip -> strips/{cid}.jpg (set GEMINI_API_KEY for native video analysis)")

    json.dump(existing, open(cat_path, "w"), indent=1)
    print(f"Saved catalog ({len(existing)} clips) -> {cat_path}")


def main():
    load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", help="Project directory containing clips.json")
    ap.add_argument("--qa", help="Rendered MP4 to watch + QA with native video+audio")
    ap.add_argument("--model", default="gemini-2.5-flash")
    args = ap.parse_args()

    if args.qa:
        if not os.environ.get("GEMINI_API_KEY"):
            raise SystemExit("GEMINI_API_KEY required for --qa (or use engine/framecheck.py --no-vlm)")
        res = gemini_video_call(os.path.abspath(args.qa), QA_PROMPT, model=args.model)
        print(json.dumps(res, indent=2))
        return
    if args.project:
        catalog_project(args.project, args.model)
        return
    ap.print_help()


if __name__ == "__main__":
    main()
