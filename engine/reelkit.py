#!/usr/bin/env python3
"""reelkit: modular vertical reel renderer with 3-layer content-hash caching.

Source of truth: <project>/reels/<Type>/<NN slug>/reel.json
  {
    "id": "01",
    "slug": "morning-rush",
    "type": "Montage",
    "music": {"track": "song.m4a", "t": 12.3, "gain": 1.0} | null,
    "orig_audio": 0.0,
    "vo": {"file": "vo/line.wav", "gain": 1.0, "delay": 0.0} | null,
    "shots": [{"clip": "c001", "in": 0.5, "dur": 1.8, "x": 0.5, "zoom": 1.0, "land": "crop", "a": 0.0}],
    "labels": [],
    "variants": {"a": {"captions": [{"text": "first day in the kitchen", "s": 0, "e": 1.8, "y": 0.48, "style": "tiktok"}]}}
  }

Usage:
  python3 engine/reelkit.py --project projects/<slug> render [REEL_ID ...] [--force]
  python3 engine/reelkit.py --project projects/<slug> swap REEL SHOT_IDX CLIP [IN]
  python3 engine/reelkit.py --project projects/<slug> trim REEL SHOT_IDX IN [DUR]
  python3 engine/reelkit.py --project projects/<slug> caption REEL VAR "text"
  python3 engine/reelkit.py --project projects/<slug> sheet REEL [VAR]
  python3 engine/reelkit.py --project projects/<slug> list

Env vars:
  RK_PROJECT  default project dir if --project is omitted
  RK4K=1      render 2160x3840 4K masters to out_4k/
  RK_REELS    override reels glob root (e.g. reels/Batch2)
  RK_OUT      override output directory (required when RK_REELS is set)
"""
import hashlib
import glob
import json
import os
import platform
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from PIL import Image, ImageDraw, ImageFilter, ImageFont

KIT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RK4K = os.environ.get("RK4K") == "1"
W, H, FPS = (2160, 3840, 30) if RK4K else (1080, 1920, 30)
SC = W / 1080.0
VER = "v3"
LB_AR = 1.5
CAPSTYLE = "outline2"
USE_VT = platform.system() == "Darwin"

GRADES = {
    "film": "eq=contrast=1.08:saturation=1.12:gamma=0.97,colorbalance=rs=0.05:gs=0.01:bs=-0.05:rh=0.03:bh=-0.04,vignette=PI/5",
    "warm": "eq=contrast=1.05:saturation=1.08:gamma=0.98,colorbalance=rs=0.04:gs=0.01:bs=-0.04:rm=0.03:bm=-0.03",
    "natural": "eq=contrast=1.04:saturation=1.06",
    "none": "null",
}

ROOT = ""
OUTD = "out_4k" if RK4K else "out"
CLIPS = {}
FONT = os.path.join(KIT_ROOT, "fonts", "TikTokSans.ttf")


def init_project(project_dir):
    global ROOT, OUTD, CLIPS, FONT
    ROOT = os.path.abspath(project_dir)
    if os.environ.get("RK_REELS") and not os.environ.get("RK_OUT"):
        raise SystemExit("Refusing RK_REELS without RK_OUT (prevents stale cleanup from wiping another output dir)")
    OUTD = os.environ.get("RK_OUT") or ("out_4k" if RK4K else "out")
    local_font = os.path.join(ROOT, "fonts", "TikTokSans.ttf")
    if os.path.exists(local_font):
        FONT = local_font
    clips_path = os.path.join(ROOT, "clips.json")
    if not os.path.exists(clips_path):
        raise SystemExit(f"Missing {clips_path}. Run engine/drive_pull.py first.")
    CLIPS = {c["id"]: dict(c, dur=c.get("dur", c.get("duration"))) for c in json.load(open(clips_path))}
    for d in ("cache/seg", "cache/base", "cache/cap", OUTD, "sheets_review", "tmp"):
        os.makedirs(os.path.join(ROOT, d), exist_ok=True)


def vcodec_args(bitrate):
    if USE_VT:
        return ["-c:v", "h264_videotoolbox", "-b:v", bitrate, "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"]


def src(c):
    return c.get("file_4k", c["file"]) if RK4K else c["file"]


def h(obj):
    return hashlib.sha1(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:16]


def run(args):
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr[-1500:])
    return r


def font(size, weight="Medium"):
    f = ImageFont.truetype(FONT, size)
    try:
        f.set_variation_by_name(weight)
    except Exception:
        pass
    return f


def wrap(d, text, f, maxw):
    out = []
    for para in text.split("\n"):
        cur = ""
        for w in para.split(" "):
            t = (cur + " " + w).strip()
            if d.textlength(t, font=f) <= maxw or not cur:
                cur = t
            else:
                out.append(cur)
                cur = w
        out.append(cur)
    return out


def caption_png(cap):
    key = h([cap, VER, CAPSTYLE, W])
    path = os.path.join(ROOT, "cache", "cap", f"{key}.png")
    if os.path.exists(path):
        return path
    style = cap.get("style", "tiktok")
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    size = int(SC * cap.get("size", {"tiktok": 44, "label": 44, "big": 80}.get(style, 44)))
    f = font(size, "Medium")
    lh = int(size * 1.25)
    # Center inside IG middle safe polygon (x 0.063..0.824 avoids right rail)
    xc = float(cap.get("x", 0.44 if float(cap.get("y", 0.48)) >= 0.45 else 0.5))
    maxw = int(W * 0.72)
    lines = wrap(d, cap["text"], f, maxw)
    y0 = int(H * float(cap.get("y", 0.48)) - lh * len(lines) / 2)
    if style == "title":
        lines = cap["text"].split("\n")
        sizes = cap.get("sizes") or [int(140 * SC) if len(l) > 4 or i != 1 else int(56 * SC) for i, l in enumerate(lines)]
        fonts = [font(sz, "Bold") for sz in sizes]
        hs = [int(sz * 1.08) for sz in sizes]
        y = int(H * float(cap.get("y", 0.5)) - sum(hs) / 2)
        sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        for i, ln in enumerate(lines):
            tw = d.textlength(ln, font=fonts[i])
            sd.text(((W - tw) / 2, y), ln, font=fonts[i], fill=(0, 0, 0, 140))
            d.text(((W - tw) / 2, y), ln, font=fonts[i], fill=(255, 255, 255, 255))
            y += hs[i]
        sh = sh.filter(ImageFilter.GaussianBlur(10))
        sh.alpha_composite(img)
        img = sh
    else:
        for i, ln in enumerate(lines):
            tw = d.textlength(ln, font=f)
            lx = max(int(W * 0.065), min(int(W * 0.82 - tw), int(W * xc - tw / 2)))
            d.text(
                (lx, y0 + i * lh),
                ln,
                font=f,
                fill=(255, 255, 255, 255),
                stroke_width=max(2, int(3 * SC)),
                stroke_fill=(0, 0, 0, 255),
            )
    tmp = path + f".{os.getpid()}.{threading.get_ident()}.png"
    img.save(tmp)
    os.replace(tmp, path)
    return path


def overlay_png(ov):
    kx = [ov.get("xc", 0.5), ov.get("rot", 0)]
    key = h([ov["still"], ov.get("w", 0.66), ov.get("yc", 0.5), W, "ov2-noshadow"] + kx)
    path = os.path.join(ROOT, "cache", "cap", f"ov_{key}.png")
    if os.path.exists(path):
        return path
    im = Image.open(os.path.join(ROOT, ov["still"])).convert("RGB")
    tw = int(W * ov.get("w", 0.66))
    th = int(im.height * tw / im.width)
    im = im.resize((tw, th), Image.LANCZOS).convert("RGBA")
    if ov.get("rot"):
        im = im.rotate(ov["rot"], resample=Image.BICUBIC, expand=True)
    x = int(W * ov.get("xc", 0.5) - im.width / 2)
    y = int(H * ov.get("yc", 0.5) - im.height / 2)
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    canvas.alpha_composite(im, (x, y))
    tmp = path + f".{os.getpid()}.{threading.get_ident()}.png"
    canvas.save(tmp)
    os.replace(tmp, path)
    return path


def audio_mode(reel):
    has_music = bool(reel.get("music"))
    has_vo = bool(reel.get("vo"))
    orig = float(reel.get("orig_audio") or 0)
    loud_shots = [
        i for i, s in enumerate(reel["shots"])
        if (s.get("audio_from") if s.get("still") else True) and float(s.get("a", 1.0)) > 0
    ]
    has_orig = orig > 0 and bool(loud_shots)
    active = [name for name, on in (("music", has_music), ("orig", has_orig), ("vo", has_vo)) if on]
    if len(active) > 1:
        raise ValueError(f"Reel {reel.get('id')} violates single audio source rule: active={active}")
    return active[0] if active else "silent"


def still_seg(shot):
    spec = dict(
        still=shot["still"], dur=shot["dur"], fit=shot.get("fit", 1.0),
        bg=shot.get("bg", "#0e0e0e"), yc=shot.get("yc", 0.5), W=W, v=VER + "st1",
    )
    af_src = shot.get("audio_from")
    if af_src:
        spec.update(audio_from=af_src, a=shot.get("a", 1.0), asrc=src(CLIPS[af_src["clip"]]))
    path = os.path.join(ROOT, "cache", "seg", f"{h(spec)}.mp4")
    if os.path.exists(path):
        return path
    im = Image.open(os.path.join(ROOT, shot["still"])).convert("RGB")
    tw = int(W * spec["fit"])
    th = int(im.height * tw / im.width)
    if th > H * 0.9:
        th = int(H * 0.9)
        tw = int(im.width * th / im.height)
    im = im.resize((tw, th), Image.LANCZOS)
    canvas = Image.new("RGB", (W, H), spec["bg"])
    canvas.paste(im, ((W - tw) // 2, int(H * spec["yc"] - th / 2)))
    tag = f".{os.getpid()}.{threading.get_ident()}"
    png = path.replace(".mp4", f"{tag}.png")
    tmpp = path.replace(".mp4", f"{tag}.mov")
    canvas.save(png)
    if af_src:
        ain = ["-ss", f"{af_src['in']:.3f}", "-t", f"{shot['dur'] + 0.15:.3f}", "-i", os.path.join(ROOT, spec["asrc"])]
        amap = [
            "-filter_complex",
            f"[1:a]asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,volume={spec['a']},apad,atrim=duration={shot['dur']}[a]",
            "-map", "0:v", "-map", "[a]",
        ]
    else:
        ain = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        amap = []
    run([
        "ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", str(FPS), "-i", png, *ain, *amap,
        "-vf", "format=yuv420p,setsar=1", *vcodec_args("40M" if RK4K else "14M"),
        "-r", str(FPS), "-c:a", "pcm_s16le", "-t", f"{shot['dur']:.3f}", tmpp,
    ])
    os.replace(tmpp, path)
    os.remove(png)
    return path


def seg(shot, grade):
    if shot.get("still"):
        return still_seg(shot)
    c = CLIPS[shot["clip"]]
    sp = float(shot.get("speed", 1.0))
    need = shot["dur"] * sp
    t = max(0.0, min(float(shot.get("in", 0.0)), c["dur"] - need - 0.03))
    if need > c["dur"] - t:
        sp = max(0.5, (c["dur"] - t - 0.03) / shot["dur"])
        need = shot["dur"] * sp
    spec = dict(
        clip=shot["clip"], t=round(t, 3), dur=shot["dur"], sp=round(sp, 4),
        x=shot.get("x", 0.5), zoom=shot.get("zoom", 1.0), land=shot.get("land", "crop"),
        grade=grade, v=VER, rot=c.get("rot"), yb=shot.get("yb", 0.5),
        lb=LB_AR if shot.get("land") == "letterbox" else None,
        a=shot.get("a", 1.0), W=W, src=src(c), ov=shot.get("ov"),
    )
    path = os.path.join(ROOT, "cache", "seg", f"{h(spec)}.mp4")
    if os.path.exists(path):
        return path
    pts = f"setpts=(PTS-STARTPTS)/{sp}" if sp != 1.0 else "setpts=PTS-STARTPTS"
    if c.get("rot"):
        pts = c["rot"] + "," + pts
    z = spec["zoom"]
    if spec["land"] == "fit" and c["w"] > c["h"]:
        vf = f"{pts},fps={FPS},scale={W}:-2,pad={W}:{H}:0:(oh-ih)/2:black"
    elif spec["land"] == "letterbox":
        bh = int(W / LB_AR) // 2 * 2
        yb = shot.get("yb", 0.5)
        vf = (
            f"{pts},fps={FPS},scale={int(W * z)}:{int(bh * z)}:force_original_aspect_ratio=increase,"
            f"crop={W}:{bh}:(iw-{W})*{spec['x']}:(ih-{bh})*{yb},pad={W}:{H}:0:({H}-{bh})/2:black"
        )
    elif c["h"] >= c["w"]:
        vf = f"{pts},fps={FPS},scale={int(W * z)}:{int(H * z)}:force_original_aspect_ratio=increase,crop={W}:{H}"
    elif spec["land"] == "crop":
        vf = f"{pts},fps={FPS},scale=-2:{int(H * z)},crop={W}:{H}:(iw-{W})*{spec['x']}:(ih-{H})/2"
    else:
        vf = (
            f"{pts},fps={FPS},split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
            f"boxblur=30:3,eq=brightness=-0.08[bg];[b]scale={W}:-2[fg];[bg][fg]overlay=0:(H-h)/2"
        )
    gfilt = GRADES.get(grade, GRADES["natural"])
    vf += f",setsar=1,{gfilt},trim=duration={shot['dur']}"
    af = (
        f"asetpts=PTS-STARTPTS{(',atempo=' + str(sp)) if sp != 1.0 else ''},aresample=48000,"
        f"aformat=channel_layouts=stereo,volume={shot.get('a', 1.0)},apad,atrim=duration={shot['dur']}"
    )
    has_a = c.get("audio", True)
    tag = f".{os.getpid()}.{threading.get_ident()}"
    tmpp = path.replace(".mp4", f"{tag}.mov")
    args = ["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-t", f"{need + 0.15:.3f}", "-i", os.path.join(ROOT, src(c))]
    if not has_a:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    vchain = f"[0:v]{vf}[v]"
    if shot.get("ov"):
        png = overlay_png(shot["ov"])
        oi = 2 if not has_a else 1
        args += ["-loop", "1", "-framerate", str(FPS), "-t", f"{shot['dur'] + 0.2:.3f}", "-i", png]
        os_ = float(shot["ov"].get("s", 0.0))
        vchain = (
            f"[0:v]{vf}[b];[{oi}:v]format=rgba,setpts=PTS-STARTPTS[o];"
            f"[b][o]overlay=0:0:eof_action=repeat:enable='gte(t,{os_:.3f})',format=yuv420p[v]"
        )
    args += [
        "-filter_complex", f"{vchain};[{0 if has_a else 1}:a]{af}[a]",
        "-map", "[v]", "-map", "[a]",
        *vcodec_args("40M" if RK4K else "14M"),
        "-r", str(FPS), "-c:a", "pcm_s16le", "-t", f"{shot['dur']:.3f}", tmpp,
    ]
    run(args)
    os.replace(tmpp, path)
    return path


def base(reel):
    grade = reel.get("grade", "warm")
    mode = audio_mode(reel)
    segs = [seg(s, grade) for s in reel["shots"]]
    total = round(sum(s["dur"] for s in reel["shots"]), 3)
    spec = dict(
        segs=[os.path.basename(s) for s in segs], music=reel.get("music"),
        orig=reel.get("orig_audio", 0), vo=reel.get("vo"), v=VER, mode=mode,
    )
    path = os.path.join(ROOT, "cache", "base", f"{h(spec)}.mp4")
    if os.path.exists(path):
        return path, total
    tag = f".{os.getpid()}.{threading.get_ident()}"
    lst = path + f"{tag}.txt"
    cat = path.replace(".mp4", f"{tag}_cat.mov")
    tmp = path + f"{tag}.tmp.mp4"
    open(lst, "w").write("".join(f"file '{s}'\n" for s in segs))
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", cat])
    args = ["ffmpeg", "-y", "-v", "error", "-i", cat]
    filt = []
    if mode == "orig":
        filt.append(f"[0:a]volume={reel['orig_audio']},alimiter=limit=0.95,aformat=channel_layouts=stereo[aout]")
    elif mode == "music":
        m = reel["music"]
        args += ["-ss", str(m.get("t", 0)), "-i", os.path.join(ROOT, "music", m["track"])]
        filt.append(
            f"[1:a]atrim=duration={total},asetpts=PTS-STARTPTS,aresample=48000,volume={m.get('gain', 1.0)},"
            f"afade=t=in:d=0.03,afade=t=out:st={max(0, total - 0.08)}:d=0.08,apad,atrim=duration={total},"
            f"alimiter=limit=0.95,aformat=channel_layouts=stereo[aout]"
        )
    elif mode == "vo":
        vo = reel["vo"]
        dl = int(vo.get("delay", 0) * 1000)
        args += ["-i", os.path.join(ROOT, vo["file"])]
        filt.append(
            f"[1:a]aresample=48000,adelay={dl}|{dl},volume={vo.get('gain', 1.0)},apad,atrim=duration={total},aformat=channel_layouts=stereo[aout]"
        )
    else:
        filt.append("[0:a]volume=0,aformat=channel_layouts=stereo[aout]")
    args += [
        "-filter_complex", ";".join(filt), "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", str(total), "-movflags", "+faststart", tmp,
    ]
    run(args)
    os.replace(tmp, path)
    os.remove(cat)
    os.remove(lst)
    return path, total


def out_path(reel, var="a"):
    return os.path.join(ROOT, OUTD, f"{reel['id']} - {reel['slug']}.mp4")


def render_variant(reel, var, basep, total, force=False):
    caps = list((reel.get("variants") or {}).get(var, {}).get("captions", []))
    t0, starts = 0.0, []
    for s in reel["shots"]:
        starts.append(t0)
        t0 += s["dur"]
    for lab in reel.get("labels", []):
        i = lab["shot"]
        caps.append(dict(
            text=lab["text"], s=starts[i], e=starts[i] + reel["shots"][i]["dur"],
            y=lab.get("y", 0.48), style=lab.get("style", "label"),
        ))
    out = out_path(reel, var)
    stamp = h([os.path.basename(basep), caps, VER, "ovloop", CAPSTYLE])
    mark = out + ".hash"
    if not force and os.path.exists(out) and os.path.exists(mark) and open(mark).read() == stamp:
        return out, False
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".tmp.mp4"
    if not caps:
        run(["ffmpeg", "-y", "-v", "error", "-i", basep, "-c", "copy", "-movflags", "+faststart", tmp])
    else:
        args = ["ffmpeg", "-y", "-v", "error", "-i", basep]
        filt, last = [], "0:v"
        for k, cap in enumerate(caps):
            args += ["-loop", "1", "-i", caption_png(cap)]
            e = total if cap.get("e") in (None, "end") else min(float(cap["e"]), total)
            filt.append(f"[{last}][{k + 1}:v]overlay=0:0:shortest=1:enable='between(t,{cap.get('s', 0)},{e})'[o{k}]")
            last = f"o{k}"
        filt.append(f"[{last}]format=yuv420p[vout]")
        args += [
            "-filter_complex", ";".join(filt), "-map", "[vout]", "-map", "0:a",
            *vcodec_args("40M" if RK4K else "10M"), "-c:a", "copy", "-movflags", "+faststart", tmp,
        ]
        run(args)
    os.replace(tmp, out)
    open(mark, "w").write(stamp)
    return out, True


def reel_files():
    base_dir = os.environ.get("RK_REELS")
    if base_dir:
        return sorted(glob.glob(os.path.join(ROOT, base_dir, "*", "reel.json")))
    return sorted(glob.glob(os.path.join(ROOT, "reels", "*", "*", "reel.json")))


def load(rid):
    for f in reel_files():
        r = json.load(open(f))
        if r["id"] == rid:
            return r, f
    raise SystemExit(f"No reel with id '{rid}'")


def save(r, f):
    json.dump(r, open(f, "w"), indent=1)


def clean_stale():
    want = {out_path(json.load(open(f))) for f in reel_files()}
    for p in glob.glob(os.path.join(ROOT, OUTD, "**", "*.mp4"), recursive=True):
        if p not in want and not p.endswith(".tmp.mp4"):
            os.remove(p)
            if os.path.exists(p + ".hash"):
                os.remove(p + ".hash")


def render(rids=None, force=False):
    todo = [json.load(open(f)) for f in reel_files()]
    if rids:
        todo = [r for r in todo if r["id"] in rids]

    def one(r):
        try:
            bp, total = base(r)
            p, ch = render_variant(r, "a", bp, total, force)
            return f"{r['id']} {r['slug']}: {os.path.basename(p)}{'*' if ch else ''}"
        except Exception as e:
            return f"FAIL {r['id']} {r['slug']}: {e}"

    with ThreadPoolExecutor(3) as ex:
        for line in ex.map(one, todo):
            print(line, flush=True)
    if not rids:
        clean_stale()


def sheet(rid, var="a"):
    r, _ = load(rid)
    p = out_path(r, var)
    t0, ts = 0.0, []
    for s in r["shots"]:
        ts.append(t0 + s["dur"] * 0.5)
        t0 += s["dur"]
    o = os.path.join(ROOT, "sheets_review", f"{rid}{var}.jpg")
    frames = []
    for i, t in enumerate(ts):
        fp = os.path.join(ROOT, "tmp", f"rk_{rid}_{i}.jpg")
        run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", p, "-frames:v", "1", "-vf", "scale=216:384", fp])
        frames.append(Image.open(fp))
    cols = min(8, max(1, len(frames)))
    rows = (len(frames) + cols - 1) // cols
    img = Image.new("RGB", (cols * 220, rows * 410), "white")
    dr = ImageDraw.Draw(img)
    for i, fr in enumerate(frames):
        x, y = (i % cols) * 220, (i // cols) * 410
        img.paste(fr, (x + 2, y + 2))
        lbl = f"{i}:{r['shots'][i].get('clip', 'still')} {r['shots'][i]['dur']}s"
        dr.text((x + 4, y + 388), lbl, fill="black", font=font(16, "Medium"))
    img.save(o)
    return o


def main(argv):
    proj = os.environ.get("RK_PROJECT", ".")
    if len(argv) >= 2 and argv[0] == "--project":
        proj = argv[1]
        argv = argv[2:]
    init_project(proj)
    cmd = argv[0] if argv else "list"
    if cmd == "render":
        force = "--force" in argv
        render([x for x in argv[1:] if x != "--force"] or None, force)
    elif cmd == "swap":
        r, f = load(argv[1])
        s = r["shots"][int(argv[2])]
        s["clip"] = argv[3]
        s["in"] = float(argv[4]) if len(argv) > 4 else 0.0
        save(r, f)
        render([argv[1]])
    elif cmd == "trim":
        r, f = load(argv[1])
        s = r["shots"][int(argv[2])]
        s["in"] = float(argv[3])
        if len(argv) > 4:
            s["dur"] = float(argv[4])
        save(r, f)
        render([argv[1]])
    elif cmd == "caption":
        r, f = load(argv[1])
        v = r.setdefault("variants", {}).setdefault(argv[2], {"captions": [{"text": "", "s": 0, "e": 1.8, "y": 0.48}]})
        v["captions"][0]["text"] = argv[3]
        save(r, f)
        render([argv[1]])
    elif cmd == "sheet":
        print(sheet(argv[1], argv[2] if len(argv) > 2 else "a"))
    else:
        for f in reel_files():
            r = json.load(open(f))
            print(r["id"], r.get("type", ""), r["slug"], len(r["shots"]), "shots")


if __name__ == "__main__":
    main(sys.argv[1:])
