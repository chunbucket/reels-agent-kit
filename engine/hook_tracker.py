#!/usr/bin/env python3
"""Hook tracker: reads live /api/stats from the local review app and classifies each reel's first 2 seconds.

Verdicts:
  DEAD     n >= 2 and >=50% exit before 2s -> recut hook now
  WEAK     n >= 2 and >=30% exit before 2s -> tighten opener
  HOLDING  n >= 2 and <30% exit before 2s  -> opener works
  PENDING  n < 2

Usage:
  python3 engine/hook_tracker.py [set_key ...]
"""
import json
import os
import sys
import urllib.request

KIT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(KIT_ROOT, "review-app", "data")
BASE = os.environ.get("REVIEW_APP_URL", "http://127.0.0.1:8792").rstrip("/")


def first_shot(m):
    rj = m.get("reel_json")
    if not rj or not os.path.exists(rj):
        return "?", ""
    try:
        r = json.load(open(rj))
        s = r["shots"][0]
        src = s.get("clip") or s.get("still") or "?"
        cap = ""
        for v in (r.get("variants") or {}).values():
            cs = v.get("captions") or []
            if cs:
                cap = cs[0].get("text", "")
            break
        return f"{src}@{s.get('in', '')}", cap
    except Exception:
        return "?", ""


def main(prefixes):
    man_path = os.path.join(D, "manifest.json")
    if not os.path.exists(man_path):
        print("No manifest.json yet. Publish a batch with engine/publish_local.py first.")
        return
    man = {m["id"]: m for m in json.load(open(man_path))}
    stats = json.load(urllib.request.urlopen(f"{BASE}/api/stats", timeout=15))
    rows = []
    for v in stats.get("videos", []):
        vid = v["id"]
        if prefixes and v.get("set") not in prefixes:
            continue
        n = v.get("n") or 0
        if not n:
            continue
        cur = v.get("curve") or []
        fast = (v.get("skip1") or 0) / 100.0
        early = (1 - cur[2]) if len(cur) > 2 else (1 - cur[-1] if cur else fast)
        verdict = "PENDING" if n < 2 else "DEAD" if early >= 0.5 else "WEAK" if early >= 0.3 else "HOLDING"
        m = man.get(vid, {})
        shot1, cap1 = first_shot(m)
        rows.append(dict(
            vid=vid, n=n, viewers=v.get("viewers"), fast=round(fast, 2), early=round(early, 2),
            median_exit=v.get("top_exit_s"), avg_pct=v.get("avg_pct"), verdict=verdict,
            caption=v.get("caption", ""), shot1=shot1, line1=cap1, hidden=m.get("hidden", False),
        ))
    order = {"DEAD": 0, "WEAK": 1, "HOLDING": 2, "PENDING": 3}
    rows.sort(key=lambda r: (order[r["verdict"]], -r["early"], r["vid"]))
    json.dump(rows, open(os.path.join(D, "hooks.json"), "w"), indent=1)
    out = ["# Hook Tracker", "Exit <2s = weak/dead hook. DEAD (>=50% early, n>=2) = recut shot 1 + hook line.", ""]
    for v in ("DEAD", "WEAK", "HOLDING", "PENDING"):
        rs = [r for r in rows if r["verdict"] == v and not r["hidden"]]
        if not rs:
            continue
        out.append(f"## {v} ({len(rs)})")
        for r in rs:
            out.append(f"- {r['vid']} n={r['n']} early={int(r['early']*100)}% avg={r['avg_pct']}% | shot1 {r['shot1']} | \"{r['caption'][:60]}\"")
        out.append("")
    open(os.path.join(D, "hooks.md"), "w").write("\n".join(out))
    print("\n".join(out))


if __name__ == "__main__":
    main(sys.argv[1:])
