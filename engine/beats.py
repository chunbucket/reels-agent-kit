#!/usr/bin/env python3
"""Detect beats and strongest hook window (capped at 80% of track length) for all tracks in <project>/music/.

Usage:
  python3 engine/beats.py --project projects/<slug>
"""
import argparse
import glob
import json
import os
import numpy as np
import librosa

AUDIO_EXTS = (".m4a", ".mp3", ".wav", ".aac", ".flac", ".ogg")


def analyze_track(path):
    y, sr = librosa.load(path, sr=22050, mono=True)
    dur = float(len(y) / sr)
    tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr)
    beats = [round(float(t), 3) for t in librosa.frames_to_time(beat_frames, sr=sr)]
    if len(beats) < 20:
        beats = [round(t, 3) for t in np.arange(0.0, dur, 0.5)]

    # Loudest 16s window, capped at 80% of the song so it doesn't pick the outro
    win_s = min(16.0, max(4.0, dur * 0.4))
    hop_s = 1.0
    max_start = max(0.3, min(dur - win_s, dur * 0.8))
    best_t, best_score = 0.3, -1e9
    t = 0.3
    while t <= max_start:
        seg = y[int(t * sr):int((t + win_s) * sr)]
        if len(seg) > 0:
            rms = float(np.sqrt(np.mean(seg ** 2)) + 1e-9)
            score = 20 * np.log10(rms)
            if score > best_score:
                best_score, best_t = score, t
        t += hop_s

    bpm = float(tempo[0]) if hasattr(tempo, "__len__") else float(tempo)
    return dict(
        dur=round(dur, 2),
        bpm=round(bpm, 1),
        hook_t=round(best_t, 2),
        beats=beats,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    args = ap.parse_args()
    mdir = os.path.join(os.path.abspath(args.project), "music")
    tracks = sorted(f for f in os.listdir(mdir) if f.lower().endswith(AUDIO_EXTS))
    out = {}
    for tr in tracks:
        print(f"Analyzing {tr}...", flush=True)
        out[tr] = analyze_track(os.path.join(mdir, tr))
    dest = os.path.join(mdir, "beats.json")
    json.dump(out, open(dest, "w"), indent=1)
    print(f"Wrote {len(out)} tracks to {dest}")


if __name__ == "__main__":
    main()
