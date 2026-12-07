#!/usr/bin/env python3
"""Download a public Google Drive folder (or scan a local folder) and build clips.json via ffprobe.

Usage:
  python3 engine/drive_pull.py --project projects/<slug> --drive "https://drive.google.com/drive/folders/<ID>"
  python3 engine/drive_pull.py --project projects/<slug> --local /path/to/clips
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".webp"}


def extract_folder_id(url):
    m = re.search(r"folders/([A-Za-z0-9_-]+)", url)
    if m:
        return m.group(1)
    m = re.search(r"[?&]id=([A-Za-z0-9_-]+)", url)
    return m.group(1) if m else url.strip()


def list_drive_folder(folder_id, seen=None):
    seen = seen or set()
    if folder_id in seen:
        return []
    seen.add(folder_id)
    url = f"https://drive.google.com/embeddedfolderview?id={folder_id}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", errors="replace")
    files = []
    for fid, name in re.findall(r'file/d/([A-Za-z0-9_-]+).*?flip-entry-title">([^<]+)', html, re.S):
        files.append((fid, name.strip()))
    for sub_id in set(re.findall(r"folders/([A-Za-z0-9_-]+)", html)):
        if sub_id != folder_id:
            files.extend(list_drive_folder(sub_id, seen))
    dedup = {}
    for fid, name in files:
        dedup[fid] = name
    return list(dedup.items())


def download_drive_file(fid, name, raw_dir):
    safe = name.replace("/", "_")
    dest = os.path.join(raw_dir, safe)
    if os.path.exists(dest) and os.path.getsize(dest) > 100_000:
        return dest, "cached"
    part = dest + ".part"
    dl = f"https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t"
    r = subprocess.run(["curl", "-sL", dl, "-o", part], capture_output=True)
    if r.returncode != 0 or not os.path.exists(part) or os.path.getsize(part) < 10_000:
        if os.path.exists(part):
            os.remove(part)
        return dest, "failed"
    os.replace(part, dest)
    return dest, "downloaded"


def ffprobe_clip(path):
    raw = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
        text=True,
    )
    info = json.loads(raw)
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        return None
    a = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []):
        if "rotation" in sd:
            rot = int(sd["rotation"])
    if not rot and "tags" in v and "rotate" in v["tags"]:
        rot = int(v["tags"]["rotate"])
    if abs(rot) in (90, 270):
        w, h = h, w
    dur = float(info.get("format", {}).get("duration") or v.get("duration") or 0)
    return dict(w=w, h=h, dur=round(dur, 3), audio=a is not None, meta_rot=rot)


def probe_all(project_dir):
    raw_dir = os.path.join(project_dir, "raw")
    files = sorted(
        f for f in os.listdir(raw_dir)
        if not f.startswith(".") and os.path.splitext(f)[1].lower() in VIDEO_EXTS
    )
    clips = []
    for idx, fname in enumerate(files, 1):
        full = os.path.join(raw_dir, fname)
        try:
            meta = ffprobe_clip(full)
        except Exception as e:
            print(f"SKIP {fname}: {e}")
            continue
        if not meta or meta["dur"] < 0.5:
            continue
        clips.append(dict(
            id=f"c{idx:03d}",
            file=f"raw/{fname}",
            w=meta["w"],
            h=meta["h"],
            dur=meta["dur"],
            audio=meta["audio"],
            meta_rot=meta["meta_rot"],
        ))
    out_path = os.path.join(project_dir, "clips.json")
    json.dump(clips, open(out_path, "w"), indent=1)
    print(f"Wrote {len(clips)} clips to {out_path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--drive", help="Public Google Drive folder URL or ID")
    ap.add_argument("--local", help="Local directory of clips to copy/symlink")
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    raw_dir = os.path.join(proj, "raw")
    os.makedirs(raw_dir, exist_ok=True)
    os.makedirs(os.path.join(proj, "music"), exist_ok=True)
    os.makedirs(os.path.join(proj, "reels"), exist_ok=True)

    if args.drive:
        fid = extract_folder_id(args.drive)
        items = list_drive_folder(fid)
        print(f"Found {len(items)} files in Drive folder {fid}")
        with ThreadPoolExecutor(4) as ex:
            futs = [ex.submit(download_drive_file, i, n, raw_dir) for i, n in items]
            for f in futs:
                dest, st = f.result()
                print(f"  [{st}] {os.path.basename(dest)}")
    elif args.local:
        src_dir = os.path.abspath(args.local)
        for fname in sorted(os.listdir(src_dir)):
            ext = os.path.splitext(fname)[1].lower()
            if ext in VIDEO_EXTS or ext in PHOTO_EXTS:
                src_p = os.path.join(src_dir, fname)
                dst_p = os.path.join(raw_dir, fname)
                if not os.path.exists(dst_p):
                    shutil.copy2(src_p, dst_p)
    probe_all(proj)


if __name__ == "__main__":
    main()
