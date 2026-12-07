#!/usr/bin/env python3
"""Publish rendered reels from projects/<slug>/out/ into the local review-app.

Usage:
  python3 engine/publish_local.py --project projects/<slug> --set <set_key> --handle @creator
  python3 engine/publish_local.py --project projects/<slug> --set <set_key> --handle @creator --hide-old
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess

KIT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_DATA = os.path.join(KIT_ROOT, "review-app", "data")
APP_MEDIA = os.path.join(KIT_ROOT, "review-app", "media")
MANIFEST_PATH = os.path.join(APP_DATA, "manifest.json")


def ffprobe_dur(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
        text=True,
    ).strip()
    return round(float(out), 2)


def make_poster(mp4, jpg):
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", "0.3", "-i", mp4, "-frames:v", "1", "-vf", "scale=540:-2", jpg],
        check=True,
    )


def find_reel_json(proj, num, slug):
    hits = sorted(glob.glob(os.path.join(proj, "reels*", "**", f"{num} {slug}", "reel.json"), recursive=True))
    if hits:
        return hits[0]
    for f in glob.glob(os.path.join(proj, "reels*", "**", "reel.json"), recursive=True):
        try:
            r = json.load(open(f))
            if str(r.get("id")) == str(num):
                return f
        except Exception:
            pass
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--set", required=True, dest="set_key")
    ap.add_argument("--handle", default="@creator")
    ap.add_argument("--out-dir", default="out")
    ap.add_argument("--hide-old", action="store_true", help="Hide previous reels in this set when publishing a new round")
    args = ap.parse_args()

    os.makedirs(APP_DATA, exist_ok=True)
    os.makedirs(APP_MEDIA, exist_ok=True)
    manifest = json.load(open(MANIFEST_PATH)) if os.path.exists(MANIFEST_PATH) else []
    by_id = {m["id"]: m for m in manifest}

    if args.hide_old:
        for m in manifest:
            if m.get("set") == args.set_key:
                m["hidden"] = True

    proj = os.path.abspath(args.project)
    mp4s = sorted(glob.glob(os.path.join(proj, args.out_dir, "*.mp4")))
    added = 0
    for mp4 in mp4s:
        if mp4.endswith(".tmp.mp4"):
            continue
        base = os.path.basename(mp4)[:-4]
        num, _, slug = base.partition(" - ")
        slug = slug or base
        rid = re.sub(r"[^a-z0-9_-]", "", f"{args.set_key}-{num}".lower())
        rj = find_reel_json(proj, num, slug)
        cap = slug
        if rj:
            try:
                r = json.load(open(rj))
                for v in (r.get("variants") or {}).values():
                    cs = v.get("captions") or []
                    if cs and cs[0].get("text"):
                        cap = cs[0]["text"]
                    break
            except Exception:
                pass
        dst_mp4 = os.path.join(APP_MEDIA, f"{rid}.mp4")
        dst_jpg = os.path.join(APP_MEDIA, f"{rid}.jpg")
        shutil.copy2(mp4, dst_mp4)
        make_poster(dst_mp4, dst_jpg)
        item = dict(
            id=rid,
            set=args.set_key,
            num=num,
            file=os.path.basename(mp4),
            caption=cap,
            user=args.handle,
            dur=ffprobe_dur(dst_mp4),
            source=mp4,
            reel_json=rj,
            hidden=False,
        )
        if rid in by_id:
            by_id[rid].update(item)
        else:
            manifest.append(item)
            by_id[rid] = item
        added += 1

    json.dump(manifest, open(MANIFEST_PATH, "w"), indent=1)
    print(f"Published {added} reels for set '{args.set_key}' -> http://127.0.0.1:8792/?set={args.set_key}")


if __name__ == "__main__":
    main()
