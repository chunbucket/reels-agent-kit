#!/usr/bin/env python3
"""Pre-render linter: checks reel.json files against style/rules.json before rendering.

Usage:
  python3 engine/lint.py projects/<slug>/reels/*/*/reel.json
"""
import glob
import json
import os
import re
import sys
from collections import Counter, defaultdict

KIT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RULES_PATH = os.path.join(KIT_ROOT, "style", "rules.json")
HOOKS_PATH = os.path.join(KIT_ROOT, "review-app", "data", "hooks.json")

RULES = [r for r in json.load(open(RULES_PATH))["rules"] if r.get("active", True)]
BANNED = {"pov", "nobody", "era", "roman", "empire", "therapy", "loml", "performative"}
BANNED_PHRASES = ["men will", "i think about", "all the time", "nobody:", "me:"]
TIME_RE = re.compile(r"\b\d{1,2}(:\d\d)?\s?(am|pm)\b", re.I)


def explicit_tracks():
    bad = set()
    for f in glob.glob(os.path.join(KIT_ROOT, "projects", "*", "music", "**", "POOL.tsv"), recursive=True):
        rows = [l.rstrip("\n").split("\t") for l in open(f)]
        if not rows or "explicit" not in rows[0]:
            continue
        i = rows[0].index("explicit")
        bad |= {r[0] for r in rows[1:] if len(r) > i and r[i].strip().lower() == "y"}
    return bad


def dead_openers():
    if not os.path.exists(HOOKS_PATH):
        return {}
    om = defaultdict(set)
    try:
        for h in json.load(open(HOOKS_PATH)):
            if h.get("verdict") in ("DEAD", "HOLDING") and "@" in h.get("shot1", ""):
                om[h["shot1"]].add(h["verdict"])
    except Exception:
        pass
    return om


def _near(a, b):
    ca, _, ia = a.partition("@")
    cb, _, ib = b.partition("@")
    try:
        return ca == cb and abs(float(ia) - float(ib)) <= 0.35
    except ValueError:
        return a == b


def captions(r):
    caps = []
    for v in (r.get("variants") or {}).values():
        caps += [c for c in v.get("captions", []) if c.get("text")]
        break
    caps += [l for l in (r.get("labels") or []) if isinstance(l, dict) and l.get("text")]
    return caps


def lint_one(path, om, xt):
    r = json.load(open(path))
    rid = r.get("id", os.path.basename(os.path.dirname(path)))
    shots = r.get("shots", [])
    out = []

    def add(rule, msg):
        lvl = next((x["level"] for x in RULES if x["id"] == rule), "warn")
        out.append((lvl, rule, msg))

    m = r.get("music")
    orig = float(r.get("orig_audio") or 0)
    loud = [i for i, s in enumerate(shots) if (s.get("audio_from") if s.get("still") else True) and float(s.get("a", 1.0)) > 0]
    if m and orig and loud:
        add("one-audio", f"music + clip audio (orig_audio={orig}, loud shots={loud})")
    if r.get("vo") and (m or orig):
        add("one-audio", "vo mixed with another audio source")

    if m and xt:
        slug = os.path.splitext(os.path.basename(m.get("track", "")))[0]
        if slug in xt:
            add("no-explicit-track", f"{slug} is flagged explicit=y")

    caps = captions(r)
    hook = min(caps, key=lambda c: c.get("s", 0)) if caps else None
    single_take = len(shots) <= 2 or (not m and orig > 0)

    if hook:
        txt = hook["text"]
        tl = txt.lower()
        words = re.findall(r"[a-z0-9']+", tl)
        if len(txt.replace("\n", " ").split()) > 6 and not r.get("vo"):
            add("hook-short", f'{len(words)} words: "{txt}"')
        hits = [w for w in words if w in BANNED] + [p for p in BANNED_PHRASES if p in tl]
        if TIME_RE.search(tl):
            hits.append("timestamp")
        if hits:
            add("hook-banned-words", f'{hits} in "{txt}"')
        d0 = shots[0]["dur"] if shots else 0
        if float(hook.get("s", 0)) > 0.05 or (hook.get("e") not in (None, "end") and float(hook.get("e", 0)) > d0 + 0.05 and len(shots) > 2):
            add("hook-on-shot1", f"hook {hook.get('s')}-{hook.get('e')}s extends past shot 1 ({d0:.2f}s)")

    for c in caps:
        if c.get("style") not in ("sub", "phrase", "word") and c.get("y") is not None:
            if not 0.28 <= float(c["y"]) <= 0.82:
                add("caption-middle-safe", f'y={c["y"]} "{c["text"][:30]}"')
                break

    if len([c for c in caps if c.get("style") not in ("sub", "phrase", "word")]) > 2 and not r.get("vo"):
        add("one-text-line", f"{len(caps)} text lines (max 1 hook + optional payoff)")

    if shots and om and shots[0].get("clip"):
        key = f"{shots[0]['clip']}@{shots[0].get('in', '')}"
        for k, vs in om.items():
            if _near(k, key) and "DEAD" in vs and "HOLDING" not in vs:
                add("dead-opener", f"shot 1 {key} is marked DEAD in hook tracker ({k})")
                break

    if len(shots) >= 4 and not single_take:
        body = sorted(s["dur"] for s in shots[1:-1]) or [0]
        med = body[len(body) // 2]
        if not 1.0 <= med <= 2.3:
            add("cut-pace", f"median cut {med:.2f}s")

    total = sum(float(s.get("dur", 0)) for s in shots)
    if total > 14.5 and not single_take and not r.get("vo"):
        add("length-cap", f"{total:.1f}s")

    fades = [k for k in ("fade", "fade_out", "fadeout", "end_fade", "xfade", "fade_to_black") if r.get(k)]
    fades += [f"shot{i}.{k}" for i, s in enumerate(shots) for k in ("fade", "fade_out", "fadeout", "xfade") if s.get(k)]
    if fades:
        add("no-fade", f"fade fields {fades[:3]}")

    if any((s.get("zoom", 1) or 1) != 1 for s in shots):
        add("no-zoom-stills", "non-1.0 zoom detected")

    return rid, out


def main(argv):
    if not argv:
        print("Usage: python3 engine/lint.py <reel.json ...>")
        return 2
    om = dead_openers()
    xt = explicit_tracks()
    errs = 0
    counts = Counter()
    for p in argv:
        rid, issues = lint_one(p, om, xt)
        for lvl, rule, msg in issues:
            counts[(lvl, rule)] += 1
            print(f"{lvl.upper():5} {rule:20} {rid}: {msg}")
            if lvl == "error":
                errs += 1
    print(f"\n{len(argv)} reels linted, {errs} errors")
    if counts:
        for (lvl, rule), n in counts.most_common():
            print(f"  {lvl:5} {rule:20} {n}")
    judgment = [r["text"] for r in RULES if not r.get("check")]
    if judgment:
        print("\nJudgment reminders:")
        for j in judgment:
            print(f"  - {j}")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
