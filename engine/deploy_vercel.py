#!/usr/bin/env python3
"""Build a self-contained static swipe review bundle for a project and deploy it to the user's Vercel account.

Usage:
  python3 engine/deploy_vercel.py --project projects/<slug> [--name <vercel-project-name>] [--dry-run]
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys

KIT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INDEX_SRC = os.path.join(KIT_ROOT, "review-app", "public", "index.html")
PUBLIC_DIR = os.path.join(KIT_ROOT, "review-app", "public")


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


def build_bundle(proj, slug, handle):
    dist = os.path.join(proj, "vercel-dist")
    media_dir = os.path.join(dist, "media")
    if os.path.exists(dist):
        shutil.rmtree(dist)
    os.makedirs(media_dir, exist_ok=True)

    mp4s = sorted(
        p for p in glob.glob(os.path.join(proj, "out", "*.mp4"))
        if not p.endswith(".tmp.mp4")
    )
    if not mp4s:
        raise SystemExit(f"No rendered MP4s found in {proj}/out/. Render reels first.")

    manifest = []
    for mp4 in mp4s:
        base = os.path.basename(mp4)[:-4]
        num, _, rslug = base.partition(" - ")
        rslug = rslug or base
        rid = re.sub(r"[^a-z0-9_-]", "", f"{slug}-{num}".lower())
        dst_mp4 = os.path.join(media_dir, f"{rid}.mp4")
        dst_jpg = os.path.join(media_dir, f"{rid}.jpg")
        shutil.copy2(mp4, dst_mp4)
        make_poster(dst_mp4, dst_jpg)
        manifest.append(dict(
            id=rid,
            set=slug,
            num=num,
            file=os.path.basename(mp4),
            caption=rslug,
            user=handle,
            dur=ffprobe_dur(dst_mp4),
        ))

    json.dump(manifest, open(os.path.join(dist, "manifest.json"), "w"), indent=1)

    for asset in ("icon.svg", "favicon.png", "apple-touch-icon.png"):
        src_a = os.path.join(PUBLIC_DIR, asset)
        if os.path.exists(src_a):
            shutil.copy2(src_a, os.path.join(dist, asset))

    # Adapt index.html for static hosting: load /manifest.json and persist likes/comments in localStorage
    html = open(INDEX_SRC, encoding="utf-8").read()
    static_shim = """<script>
// Static Vercel shim: serves /manifest.json and stores likes/saves/comments locally in browser storage
(function(){
  const origFetch = window.fetch.bind(window);
  const KEY = 'reels_static_db_v1';
  const load = () => { try { return JSON.parse(localStorage.getItem(KEY)) || {likes:{},saves:{},dislikes:{},comments:[]}; } catch { return {likes:{},saves:{},dislikes:{},comments:[]}; } };
  const save = d => localStorage.setItem(KEY, JSON.stringify(d));
  const jres = (obj, status=200) => Promise.resolve(new Response(JSON.stringify(obj), {status, headers:{'Content-Type':'application/json'}}));
  window.fetch = function(url, opts) {
    const u = String(url);
    if (u.includes('/api/manifest')) return origFetch('/manifest.json');
    if (u.includes('/api/me')) return jres({username: localStorage.getItem('rf_n') || null});
    if (u.includes('/api/join')) {
      const b = opts && opts.body ? JSON.parse(opts.body) : {};
      const n = b.name || b.u || 'guest';
      localStorage.setItem('rf_n', n);
      return jres({u: n, username: n});
    }
    if (u.includes('/api/state')) {
      const d = load();
      const me = localStorage.getItem('rf_n') || 'guest';
      const counts = {};
      const add = (v, k) => { (counts[v] = counts[v] || {likes:0,comments:0,sends:0,saves:0,dislikes:0})[k]++; };
      Object.keys(d.likes).forEach(v => Object.keys(d.likes[v]).forEach(() => add(v, 'likes')));
      Object.keys(d.saves).forEach(v => Object.keys(d.saves[v]).forEach(() => add(v, 'saves')));
      Object.keys(d.dislikes).forEach(v => Object.keys(d.dislikes[v]).forEach(() => add(v, 'dislikes')));
      d.comments.forEach(c => add(c.vid, 'comments'));
      const mine = {
        likes: Object.keys(d.likes).filter(v => d.likes[v][me]),
        saves: Object.keys(d.saves).filter(v => d.saves[v][me]),
        dislikes: Object.keys(d.dislikes).filter(v => d.dislikes[v][me]),
      };
      return jres({counts, mine, unread: 0});
    }
    if (u.includes('/api/like') || u.includes('/api/save')) {
      const d = load(); const b = JSON.parse(opts.body); const k = u.includes('/api/like') ? 'likes' : 'saves';
      d[k][b.vid] = d[k][b.vid] || {};
      if (b.on) d[k][b.vid][b.u || 'guest'] = Date.now(); else delete d[k][b.vid][b.u || 'guest'];
      save(d); return jres({ok: 1});
    }
    if (u.includes('/api/dislike')) {
      const d = load(); const b = JSON.parse(opts.body);
      d.dislikes[b.vid] = d.dislikes[b.vid] || {};
      if (b.on === false) delete d.dislikes[b.vid][b.u || 'guest'];
      else d.dislikes[b.vid][b.u || 'guest'] = {reason: b.reason || '', tags: b.tags || [], t: b.t, ts: Date.now()};
      save(d); return jres({ok: 1});
    }
    if (u.includes('/api/comments')) {
      const d = load();
      if (opts && opts.method === 'POST') {
        const b = JSON.parse(opts.body);
        const c = {id: Math.random().toString(36).slice(2, 10), vid: b.vid, u: b.u || 'guest', text: b.text, t: b.t, ts: Date.now()};
        d.comments.push(c); save(d); return jres(c);
      }
      const vid = new URL(u, location.origin).searchParams.get('vid');
      return jres(d.comments.filter(c => c.vid === vid));
    }
    if (u.includes('/api/events')) return Promise.resolve(new Response('', {status: 204}));
    if (u.includes('/api/stats')) return jres({totals:{views:0,sessions:0,videos_seen:0,videos:0,avg_pct:0},videos:[]});
    return origFetch(url, opts);
  };
})();
</script>
</head>"""
    html = html.replace("</head>", static_shim, 1)
    open(os.path.join(dist, "index.html"), "w", encoding="utf-8").write(html)

    # Prevent Vercel edge from caching 2-byte Range 206 probes on MP4s
    vercel_cfg = {
        "headers": [
            {
                "source": "/media/(.*)",
                "headers": [
                    {"key": "Cache-Control", "value": "private, no-store"},
                    {"key": "Accept-Ranges", "value": "bytes"},
                ],
            }
        ]
    }
    json.dump(vercel_cfg, open(os.path.join(dist, "vercel.json"), "w"), indent=2)
    return dist, len(manifest)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--name", help="Optional Vercel project name")
    ap.add_argument("--handle", default="@creator")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    proj = os.path.abspath(args.project)
    slug = re.sub(r"[^a-z0-9-]", "-", os.path.basename(proj).lower()).strip("-") or "reels"
    dist, count = build_bundle(proj, slug, args.handle)
    print(f"Built static Vercel bundle ({count} reels) -> {dist}")
    if args.dry_run:
        return

    cmd = ["npx", "--yes", "vercel", "--prod", "--yes"]
    if args.name:
        cmd += ["--name", args.name]
    if os.environ.get("VERCEL_TOKEN"):
        cmd += ["--token", os.environ["VERCEL_TOKEN"]]
    r = subprocess.run(cmd, cwd=dist, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr or r.stdout)
        sys.exit(r.returncode)
    urls = re.findall(r"https://[a-zA-Z0-9._-]+\.vercel\.app", r.stdout + "\n" + r.stderr)
    live = urls[-1] if urls else r.stdout.strip().splitlines()[-1]
    print(f"DEPLOYED_URL={live}")


if __name__ == "__main__":
    main()
