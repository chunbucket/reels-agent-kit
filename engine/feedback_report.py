#!/usr/bin/env python3
"""Export all timecoded comments, dislikes, and hook scores from the local review app into FEEDBACK.md.

Usage:
  python3 engine/feedback_report.py [set_key]
"""
import json
import os
import sys
import urllib.request

KIT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(KIT_ROOT, "review-app", "data")
BASE = os.environ.get("REVIEW_APP_URL", "http://127.0.0.1:8792").rstrip("/")


def main(set_filter=None):
    stats = json.load(urllib.request.urlopen(f"{BASE}/api/stats", timeout=15))
    lines = ["# Review App Feedback", ""]
    tot = stats.get("totals", {})
    lines.append(f"Views: {tot.get('views', 0)} | Seen: {tot.get('videos_seen', 0)}/{tot.get('videos', 0)} | Avg watched: {tot.get('avg_pct', 0)}%")
    lines.append("")

    for v in stats.get("videos", []):
        if set_filter and v.get("set") != set_filter:
            continue
        comments = v.get("comments") or []
        dislikes = v.get("dislike_reasons") or []
        if not comments and not dislikes and not (v.get("n") and (v.get("skip3") or 0) >= 50):
            continue
        lines.append(f"## {v['id']} ({v.get('caption', '')[:50]}) — score {v.get('score')} | avg {v.get('avg_pct', 0)}% | likes {v.get('likes', 0)} | dislikes {v.get('dislikes', 0)}")
        for c in comments:
            ts = f"@{c['t']:.1f}s " if c.get("t") is not None else ""
            lines.append(f"- comment ({c['u']}): {ts}{c['text']}")
        for d in dislikes:
            tags = ", ".join(d.get("tags") or [])
            why = d.get("reason") or ""
            lines.append(f"- dislike ({d['u']}): [{tags}] {why}".strip())
        lines.append("")

    out_path = os.path.join(D, "FEEDBACK.md")
    open(out_path, "w").write("\n".join(lines))
    print("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
