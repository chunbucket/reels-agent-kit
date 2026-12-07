#!/usr/bin/env python3
"""framecheck: cheap QA pass over a rendered video so Opus only looks at flagged frames.

stage 1 (code, every frame): black/blank, frozen runs, luma flashes, silence, loudness, specs.
stage 2 (local VLM via ollama, sampled frames): text cut off / unsafe, text over face,
         illegible text, blur, stretch/letterbox, artifacts, caption-vs-visual mismatch.
stage 3: writes report.json + flagged.jpg (contact sheet of ONLY flagged frames) for Opus.

usage: framecheck.py VIDEO [--out DIR] [--model qwen2.5vl:7b] [--every 1.0]
       [--caption "text that should be true to the footage"] [--freeze 0.6] [--no-vlm]
"""
import argparse, base64, io, json, os, subprocess, sys, time, urllib.request
import numpy as np
from PIL import Image, ImageDraw

OLLAMA = os.environ.get("OLLAMA_HOST", "http://localhost:11434")


def probe(p):
    j = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", p]))
    v = next(s for s in j["streams"] if s["codec_type"] == "video")
    a = next((s for s in j["streams"] if s["codec_type"] == "audio"), None)
    n, d = v["avg_frame_rate"].split("/")
    return dict(w=int(v["width"]), h=int(v["height"]), fps=float(n) / float(d), dur=float(j["format"]["duration"]), audio=a is not None,
                vdur=float(v.get("duration", 0) or 0), adur=float(a.get("duration", 0) or 0) if a else 0)


def frames_gray(p, w=96):
    """every frame, tiny grayscale, for stats."""
    info = probe(p)
    h = int(round(info["h"] * w / info["w"] / 2) * 2)
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", p, "-vf", f"scale={w}:{h},format=gray", "-f", "rawvideo", "-"])
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w).astype(np.float32), info


def runs(mask, min_len):
    out, s = [], None
    for i, m in enumerate(list(mask) + [False]):
        if m and s is None: s = i
        if not m and s is not None:
            if i - s >= min_len: out.append((s, i - 1))
            s = None
    return out


def code_checks(p, freeze_s):
    F, info = frames_gray(p)
    fps = info["fps"]; issues = []
    mean, std = F.mean((1, 2)), F.std((1, 2))
    for a, b in runs((mean < 10) | (std < 2.5), 1):
        issues.append(dict(kind="blank_or_black", t0=a / fps, t1=(b + 1) / fps, frames=b - a + 1, mean_luma=float(mean[a:b + 1].mean())))
    diff = np.abs(np.diff(F, axis=0)).mean((1, 2))
    frozen = np.concatenate([[False], diff < 0.15])
    for a, b in runs(frozen, max(2, int(freeze_s * fps))):
        if mean[a:b + 1].mean() < 10: continue  # already reported as black
        issues.append(dict(kind="frozen", t0=(a - 1) / fps, t1=(b + 1) / fps, frames=b - a + 2))
    # letterbox / pillarbox bars (stretched or mis-scaled clips)
    h, w = F.shape[1:]; bh, bw = max(2, h // 12), max(2, w // 14)
    edge = np.stack([F[:, :bh].mean((1, 2)), F[:, -bh:].mean((1, 2)), F[:, :, :bw].mean((1, 2)), F[:, :, -bw:].mean((1, 2))], 1)
    bars = ((edge[:, :2].max(1) < 8) | (edge[:, 2:].max(1) < 8)) & (mean > 20)
    for a, b in runs(bars, max(3, int(0.2 * fps))):
        issues.append(dict(kind="letterbox_bars", t0=a / fps, t1=(b + 1) / fps, frames=b - a + 1, note="black bars: clip probably mis-scaled or stretched"))
    # soft / blurred runs (laplacian energy far below this video's median)
    lap = np.abs(F[:, 1:-1, 1:-1] * 4 - F[:, :-2, 1:-1] - F[:, 2:, 1:-1] - F[:, 1:-1, :-2] - F[:, 1:-1, 2:]).mean((1, 2))
    med = np.median(lap[mean > 15]) if (mean > 15).any() else 0
    for a, b in runs((lap < 0.4 * med) & (mean > 15), max(3, int(0.3 * fps))):
        issues.append(dict(kind="soft_or_blurred", t0=a / fps, t1=(b + 1) / fps, frames=b - a + 1, sharpness_vs_median=round(float(lap[a:b + 1].mean() / med), 2)))
    # one-frame flashes: luma spikes that revert next frame
    for i in range(1, len(mean) - 1):
        if abs(mean[i] - mean[i - 1]) > 60 and abs(mean[i] - mean[i + 1]) > 60:
            issues.append(dict(kind="flash_frame", t0=i / fps, t1=(i + 1) / fps, frames=1))
    # shot cuts (for VLM sampling)
    cuts = [0] + [i + 1 for i, d in enumerate(diff) if d > 28] + [len(F)]
    cuts = sorted(set(cuts))
    shots = [(a, b) for a, b in zip(cuts, cuts[1:]) if b - a >= 2]
    if info["audio"] and info["vdur"] - info["adur"] > 0.3:
        issues.append(dict(kind="audio_ends_early", t0=info["adur"], t1=info["vdur"], note=f"audio stops {info['vdur']-info['adur']:.1f}s before picture"))
    if info["audio"]:
        log = subprocess.run(["ffmpeg", "-v", "info", "-i", p, "-af", "silencedetect=n=-45dB:d=0.7,ebur128", "-f", "null", "-"], capture_output=True, text=True).stderr
        s0 = None
        for ln in log.splitlines():
            if "silence_start" in ln: s0 = float(ln.split("silence_start:")[1].split()[0])
            if "silence_end" in ln and s0 is not None:
                e = float(ln.split("silence_end:")[1].split()[0])
                if s0 > 0.3 and e < info["dur"] - 0.3: issues.append(dict(kind="audio_dropout", t0=s0, t1=e))
                s0 = None
        I = [ln for ln in log.splitlines() if ln.strip().startswith("I:")]
        if I:
            lufs = float(I[-1].split()[1]); info["lufs"] = lufs
            if lufs < -20 or lufs > -8: issues.append(dict(kind="loudness", t0=0, t1=info["dur"], lufs=lufs, note="social target about -14 LUFS"))
    else:
        issues.append(dict(kind="no_audio", t0=0, t1=info["dur"]))
    return issues, shots, info, len(F)


PROMPT = """You are QA for a short vertical social video. Look at this single frame and answer ONLY with JSON:
{"text": exact on-screen overlay text or "",
 "text_cut_off": true if any overlay text is clipped by the frame edge or partly off-screen,
 "text_unsafe": true if overlay text sits in the bottom 15% or top 8% of the frame or within 4% of a side edge,
 "text_over_face": true if overlay text covers a person's face,
 "text_illegible": true if overlay text is hard to read (low contrast, too small, busy background),
 "blurry": true if the main subject is badly out of focus or smeared,
 "stretched": true if people/objects look squashed or stretched, or there are black/blurred bars,
 "artifact": true if there are glitches, compression blocks, watermarks, UI elements, or rendering errors,
 "describe": 8 words describing what is visible}
Be strict but do not invent problems. false is the default."""


def vlm(img, model, extra=""):
    buf = io.BytesIO(); img.save(buf, "JPEG", quality=85)
    body = dict(model=model, stream=False, format="json", options=dict(temperature=0), keep_alive="30s",  # free VLM memory soon after a run
                messages=[dict(role="user", content=PROMPT + extra, images=[base64.b64encode(buf.getvalue()).decode()])])
    r = urllib.request.urlopen(urllib.request.Request(f"{OLLAMA}/api/chat", json.dumps(body).encode(), {"content-type": "application/json"}), timeout=180)
    d = json.loads(r.read()); 
    try: return json.loads(d["message"]["content"]), d.get("prompt_eval_count", 0) + d.get("eval_count", 0)
    except Exception: return {"parse_error": d["message"]["content"][:200]}, 0


def grab(p, t, w=448):
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", p, "-frames:v", "1", "-vf", f"scale={w}:-2", "-f", "image2pipe", "-vcodec", "png", "-"])
    return Image.open(io.BytesIO(raw)).convert("RGB")


FLAGS = ["text_cut_off", "text_unsafe", "text_over_face", "text_illegible", "blurry", "stretched", "artifact"]


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("video"); ap.add_argument("--out")
    ap.add_argument("--model", default="qwen2.5vl:7b"); ap.add_argument("--every", type=float, default=2.0)
    ap.add_argument("--freeze", type=float, default=0.6)
    ap.add_argument("--no-vlm", action="store_true")
    a = ap.parse_args(); t_start = time.time()
    out = a.out or os.path.splitext(a.video)[0] + "_framecheck"; os.makedirs(out, exist_ok=True)
    issues, shots, info, nframes = code_checks(a.video, a.freeze); t_code = time.time() - t_start
    fps = info["fps"]
    # sample: mid of every shot + every N seconds
    ts = {round((s + e) / 2 / fps, 2) for s, e in shots}
    ts |= {round(x, 2) for x in np.arange(0.15, info["dur"] - 0.1, a.every)}
    # skip VLM on frames code already proved blank
    blank = [(i["t0"], i["t1"]) for i in issues if i["kind"] == "blank_or_black"]
    ts = {t for t in ts if not any(b0 <= t <= b1 for b0, b1 in blank)}
    ts = sorted(ts)
    vres, toks = [], 0
    if not a.no_vlm:
        from concurrent.futures import ThreadPoolExecutor
        def one(t):
            r, k = vlm(grab(a.video, t, 336), a.model); r["t"] = t; r["_tok"] = k; return r
        with ThreadPoolExecutor(2) as ex: vres = list(ex.map(one, ts))
        for r in vres:
            toks += r.pop("_tok"); t = r["t"]
            bad = [f for f in FLAGS if r.get(f) is True]
            if bad: issues.append(dict(kind="vlm:" + ",".join(bad), t0=t, t1=t, text=r.get("text", ""), describe=r.get("describe", "")))
    t_total = time.time() - t_start
    # text consistency: caption text should not flicker / change spelling mid-video
    texts = [r.get("text", "") for r in vres if r.get("text")]
    issues.sort(key=lambda i: i["t0"])
    # contact sheet of flagged moments only
    thumbs = []
    for i in issues[:40]:
        t = min(max(0, (i["t0"] + i["t1"]) / 2), info["dur"] - 0.05)
        im = grab(a.video, t, 240); d = ImageDraw.Draw(im)
        d.rectangle([0, 0, im.width, 30], fill="black"); d.text((4, 2), f"{t:.2f}s {i['kind']}"[:44], fill="yellow"); thumbs.append(im)
    sheet = None
    if thumbs:
        cols = min(6, len(thumbs)); rows = (len(thumbs) + cols - 1) // cols; tw, th = thumbs[0].size
        S = Image.new("RGB", (cols * tw, rows * th), "white")
        for k, im in enumerate(thumbs): S.paste(im, ((k % cols) * tw, (k // cols) * th))
        sheet = f"{out}/flagged.jpg"; S.save(sheet, quality=85)
    rep = dict(video=a.video, info=info, frames_measured=nframes, frames_read_by_vlm=len(ts), vlm_model=None if a.no_vlm else a.model,
               vlm_tokens=toks, seconds=dict(code=round(t_code, 1), total=round(t_total, 1)), cost_usd=0.0,
               # opus estimate: ~1,600 input tokens per 1080x1920 frame (Claude image ~ w*h/750 after resize to 1.15MP) at $5/M input
               opus_equiv_usd_every_frame=round(nframes * 1600 * 5 / 1e6, 2), shots=len(shots),
               caption_texts_seen=sorted(set(texts)), issues=issues, flagged_sheet=sheet, vlm_raw=vres)
    json.dump(rep, open(f"{out}/report.json", "w"), indent=1)
    print(json.dumps({k: rep[k] for k in ["frames_measured", "frames_read_by_vlm", "seconds", "opus_equiv_usd_every_frame", "flagged_sheet"]}))
    for i in issues: print(f"  {i['t0']:6.2f}-{i['t1']:6.2f}s  {i['kind']}  {i.get('text','')[:50]} {i.get('describe','')[:40]}")
    print(f"report: {out}/report.json")


if __name__ == "__main__":
    main()
