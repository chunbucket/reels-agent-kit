// Local Reels Review App: Instagram-style vertical swipe feed + watch/scroll analytics + timecoded comments.
// Zero external npm dependencies — runs on Node 18+.
const http = require('http');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { execFile, spawn } = require('child_process');

const ROOT = __dirname;
const KIT_ROOT = path.dirname(ROOT);
const PROJECTS = path.join(KIT_ROOT, 'projects');
const TASTE_PATH = path.join(KIT_ROOT, 'style', 'TASTE.md');
const VENV_PY = fs.existsSync(path.join(KIT_ROOT, '.venv', 'bin', 'python'))
  ? path.join(KIT_ROOT, '.venv', 'bin', 'python')
  : 'python3';
const PORT = Number(process.env.PORT || 8792);
const HOST = process.env.HOST || '127.0.0.1';
const MEDIA = path.join(ROOT, 'media');
const DATA = path.join(ROOT, 'data');
const EVENTS = path.join(DATA, 'events.jsonl');
const DBF = path.join(DATA, 'db.json');

fs.mkdirSync(MEDIA, { recursive: true });
fs.mkdirSync(DATA, { recursive: true });

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.mp4': 'video/mp4',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.png': 'image/png',
  '.svg': 'image/svg+xml',
};

function manifest() {
  try {
    return JSON.parse(fs.readFileSync(path.join(DATA, 'manifest.json'), 'utf8'));
  } catch {
    return [];
  }
}

function sendFile(req, res, file) {
  fs.stat(file, (err, st) => {
    if (err || !st.isFile()) {
      res.writeHead(404);
      return res.end('not found');
    }
    const type = TYPES[path.extname(file).toLowerCase()] || 'application/octet-stream';
    const range = req.headers.range;
    const cache = file.endsWith('.html') ? 'no-cache' : (range ? 'private, no-store' : 'private, max-age=3600');
    if (range) {
      const m = /bytes=(\d*)-(\d*)/.exec(range);
      let s = m && m[1] ? +m[1] : 0;
      let e = m && m[2] ? +m[2] : st.size - 1;
      if (m && !m[1] && m[2]) {
        s = Math.max(0, st.size - +m[2]);
        e = st.size - 1;
      }
      e = Math.min(e, st.size - 1);
      res.writeHead(206, {
        'Content-Type': type,
        'Content-Range': `bytes ${s}-${e}/${st.size}`,
        'Accept-Ranges': 'bytes',
        'Content-Length': e - s + 1,
        'Cache-Control': cache,
      });
      return fs.createReadStream(file, { start: s, end: e }).pipe(res);
    }
    res.writeHead(200, {
      'Content-Type': type,
      'Content-Length': st.size,
      'Accept-Ranges': 'bytes',
      'Cache-Control': cache,
    });
    if (req.method === 'HEAD') return res.end();
    fs.createReadStream(file).pipe(res);
  });
}

function readEvents() {
  if (!fs.existsSync(EVENTS)) return [];
  return fs
    .readFileSync(EVENTS, 'utf8')
    .split('\n')
    .filter(Boolean)
    .map(l => {
      try { return JSON.parse(l); } catch { return null; }
    })
    .filter(Boolean);
}

let db = { users: {}, likes: {}, saves: {}, comments: [], dms: [], dislikes: {} };
try {
  db = { ...db, ...JSON.parse(fs.readFileSync(DBF, 'utf8')) };
} catch {}
db.dislikes = db.dislikes || {};

let dirty = false;
function flushDb() {
  if (!dirty) return;
  fs.writeFileSync(DBF + '.tmp', JSON.stringify(db, null, 1));
  fs.renameSync(DBF + '.tmp', DBF);
  dirty = false;
}
setInterval(flushDb, 1000);
process.on('SIGINT', () => { flushDb(); process.exit(0); });
process.on('SIGTERM', () => { flushDb(); process.exit(0); });

const clean = s => String(s || '').trim().toLowerCase().replace(/[^a-z0-9._]/g, '').slice(0, 24);
const J = (res, obj, code = 200, extraHeaders = {}) => {
  res.writeHead(code, { 'Content-Type': 'application/json', 'Cache-Control': 'no-cache', ...extraHeaders });
  res.end(JSON.stringify(obj));
};

function parseCookies(req) {
  const out = {};
  const raw = req.headers.cookie || '';
  for (const part of raw.split(';')) {
    const idx = part.indexOf('=');
    if (idx > 0) out[part.slice(0, idx).trim()] = decodeURIComponent(part.slice(idx + 1).trim());
  }
  return out;
}

function body(req) {
  return new Promise(resolve => {
    let b = '';
    req.on('data', c => { b += c; if (b.length > 2e5) req.destroy(); });
    req.on('end', () => {
      try { resolve(JSON.parse(b)); } catch { resolve(null); }
    });
  });
}

function counts() {
  const c = {};
  const add = (v, k) => {
    (c[v] = c[v] || { likes: 0, comments: 0, sends: 0, saves: 0, dislikes: 0 })[k]++;
  };
  for (const v in db.likes) for (const _ in db.likes[v]) add(v, 'likes');
  for (const v in db.saves) for (const _ in db.saves[v]) add(v, 'saves');
  for (const v in db.dislikes) for (const _ in db.dislikes[v]) add(v, 'dislikes');
  for (const m of db.comments) add(m.vid, 'comments');
  for (const m of db.dms) if (m.vid) add(m.vid, 'sends');
  return c;
}

function stats() {
  const items = manifest();
  const ev = readEvents().filter(e => !String(e.viewer || '').startsWith('qa_'));
  const views = ev.filter(e => e.type === 'view');
  const by = {};
  for (const it of items) by[it.id] = { ...it, views: [], likes: 0, shares: 0 };
  for (const v of views) if (by[v.vid]) by[v.vid].views.push(v);
  for (const e of ev) {
    if (!by[e.vid]) continue;
    if (e.type === 'like') by[e.vid].likes++;
    if (e.type === 'share') by[e.vid].shares++;
  }
  const out = [];
  for (const id in by) {
    const r = by[id];
    const n = r.views.length;
    const dur = r.dur || 15;
    if (!n) {
      out.push({ id, set: r.set, num: r.num, caption: r.caption, dur, n: 0 });
      continue;
    }
    const w = r.views.map(v => Math.max(0, v.watched || 0));
    const firstLoopExit = r.views.filter(v => (v.loops || 0) === 0).map(v => v.exit_t || 0);
    const avg = w.reduce((a, b) => a + b, 0) / n;
    const curve = [];
    for (let s = 0; s <= Math.ceil(dur); s++) {
      curve.push(+(w.filter(x => x >= Math.min(s, dur - 0.3)).length / n).toFixed(3));
    }
    const hist = {};
    for (const x of firstLoopExit) {
      const b = Math.floor(x);
      hist[b] = (hist[b] || 0) + 1;
    }
    const worst = Object.entries(hist).sort((a, b) => b[1] - a[1])[0];
    out.push({
      id,
      set: r.set,
      num: r.num,
      caption: r.caption,
      dur,
      n,
      viewers: new Set(r.views.map(v => v.sid)).size,
      avg_watch: +avg.toFixed(2),
      avg_pct: +(100 * avg / dur).toFixed(1),
      skip1: +(100 * w.filter(x => x < 1).length / n).toFixed(1),
      skip3: +(100 * w.filter(x => x < 3).length / n).toFixed(1),
      complete: +(100 * w.filter(x => x >= dur - 0.5).length / n).toFixed(1),
      rewatch: +(100 * r.views.filter(v => (v.loops || 0) > 0).length / n).toFixed(1),
      sound_on: +(100 * r.views.filter(v => !v.muted).length / n).toFixed(1),
      likes: r.likes,
      shares: r.shares,
      curve,
      exit_hist: hist,
      top_exit_s: worst ? +worst[0] : null,
    });
  }
  const sc = counts();
  for (const o of out) {
    const c = sc[o.id] || { likes: 0, comments: 0, sends: 0, saves: 0, dislikes: 0 };
    Object.assign(o, {
      likes: c.likes,
      sends: c.sends,
      saves: c.saves,
      dislikes: c.dislikes || 0,
      dislike_reasons: Object.entries(db.dislikes[o.id] || {})
        .filter(([u]) => !u.startsWith('qa_'))
        .map(([u, d]) => ({ u, reason: d.reason, tags: d.tags, t: d.t })),
      comments: db.comments
        .filter(x => x.vid === o.id && !x.u.startsWith('qa_'))
        .map(x => ({ u: x.u, text: x.text, t: x.t })),
    });
    o.score = o.n
      ? +(
          o.avg_pct * 0.6 +
          o.complete * 0.2 +
          o.rewatch * 0.2 -
          o.skip1 * 0.3 +
          ((c.likes * 4 + c.sends * 8 + c.saves * 6 + c.comments * 2 - (c.dislikes || 0) * 8) * 10) /
            Math.max(o.viewers || 1, 1)
        ).toFixed(1)
      : null;
  }
  const seen = out.filter(o => o.n);
  const tot = {
    views: views.length,
    sessions: new Set(views.map(v => v.sid)).size,
    videos_seen: seen.length,
    videos: items.length,
    avg_pct: seen.length ? +(seen.reduce((a, o) => a + o.avg_pct * o.n, 0) / views.length).toFixed(1) : 0,
  };
  return {
    generated: new Date().toISOString(),
    totals: tot,
    videos: out.sort((a, b) => (b.n ? b.score : -999) - (a.n ? a.score : -999)),
  };
}

async function social(p, u, req, res) {
  const cookies = parseCookies(req);
  const me = clean(u.searchParams.get('u') || cookies.rf_session);

  if (p === '/api/me') {
    if (!me) return J(res, { username: null }, 200);
    return J(res, { username: me });
  }
  if (p === '/api/join' && req.method === 'POST') {
    const b = await body(req);
    const n = clean(b && (b.name || b.u));
    if (!n) return J(res, { err: 'name' }, 400);
    db.users[n] = db.users[n] || { joined: Date.now() };
    db.users[n].seen = Date.now();
    dirty = true;
    return J(res, { u: n, username: n }, 200, {
      'Set-Cookie': `rf_session=${encodeURIComponent(n)}; Path=/; Max-Age=2592000; SameSite=Lax`,
    });
  }
  if (p === '/api/users') {
    return J(
      res,
      Object.keys(db.users)
        .map(n => ({ u: n, seen: db.users[n].seen }))
        .sort((a, b) => b.seen - a.seen)
    );
  }
  if (p === '/api/state') {
    const mine = { likes: [], saves: [], dislikes: [] };
    for (const v in db.dislikes) if (db.dislikes[v][me]) mine.dislikes.push(v);
    for (const v in db.likes) if (db.likes[v][me]) mine.likes.push(v);
    for (const v in db.saves) if (db.saves[v][me]) mine.saves.push(v);
    const unread = db.dms.filter(m => m.to === me && !m.read).length;
    if (me && db.users[me]) {
      db.users[me].seen = Date.now();
      dirty = true;
    }
    return J(res, { counts: counts(), mine, unread });
  }
  if ((p === '/api/like' || p === '/api/save') && req.method === 'POST') {
    const b = await body(req);
    const n = clean((b && b.u) || me);
    if (!n || !b || !b.vid) return J(res, {}, 400);
    const t = p === '/api/like' ? db.likes : db.saves;
    t[b.vid] = t[b.vid] || {};
    if (b.on) t[b.vid][n] = Date.now();
    else delete t[b.vid][n];
    if (b.on && p === '/api/like' && db.dislikes[b.vid]) delete db.dislikes[b.vid][n];
    dirty = true;
    return J(res, { ok: 1 });
  }
  if (p === '/api/dislike' && req.method === 'POST') {
    const b = await body(req);
    const n = clean((b && b.u) || me);
    if (!n || !b || !b.vid) return J(res, {}, 400);
    db.dislikes[b.vid] = db.dislikes[b.vid] || {};
    if (b.on === false) delete db.dislikes[b.vid][n];
    else {
      db.dislikes[b.vid][n] = {
        ts: Date.now(),
        reason: String(b.reason || '').trim().slice(0, 1000),
        tags: (Array.isArray(b.tags) ? b.tags : []).map(String).slice(0, 10),
        t: b.t != null ? +b.t : null,
      };
    }
    if (b.on !== false && db.likes[b.vid]) delete db.likes[b.vid][n];
    dirty = true;
    return J(res, { ok: 1 });
  }
  if (p === '/api/comments' && req.method === 'GET') {
    return J(res, db.comments.filter(c => c.vid === u.searchParams.get('vid')));
  }
  if (p === '/api/comments' && req.method === 'POST') {
    const b = await body(req);
    const n = clean((b && b.u) || me);
    const text = String((b && b.text) || '').trim().slice(0, 1000);
    if (!n || !b || !b.vid || !text) return J(res, {}, 400);
    const c = {
      id: crypto.randomBytes(5).toString('hex'),
      vid: b.vid,
      u: n,
      text,
      t: b.t != null ? +b.t : null,
      ts: Date.now(),
    };
    db.comments.push(c);
    dirty = true;
    return J(res, c);
  }
  if (p === '/api/dm' && req.method === 'POST') {
    const b = await body(req);
    const f = clean((b && b.u) || me);
    const to = clean(b && b.to);
    const text = String((b && b.text) || '').trim().slice(0, 2000);
    if (!f || !to || (!text && !b.vid)) return J(res, {}, 400);
    db.users[to] = db.users[to] || { joined: Date.now(), seen: 0 };
    const m = { id: crypto.randomBytes(5).toString('hex'), from: f, to, vid: b.vid || null, text, ts: Date.now(), read: false };
    db.dms.push(m);
    dirty = true;
    return J(res, m);
  }
  if (p === '/api/inbox') {
    const th = {};
    for (const m of db.dms) {
      if (m.from === me || m.to === me) {
        const o = m.from === me ? m.to : m.from;
        const t = (th[o] = th[o] || { with: o, last: null, unread: 0 });
        t.last = m;
        if (m.to === me && !m.read) t.unread++;
      }
    }
    return J(res, Object.values(th).sort((a, b) => b.last.ts - a.last.ts));
  }
  if (p === '/api/thread') {
    const w = clean(u.searchParams.get('with'));
    const msgs = db.dms.filter(m => (m.from === me && m.to === w) || (m.from === w && m.to === me));
    let ch = false;
    for (const m of msgs) if (m.to === me && !m.read) { m.read = true; ch = true; }
    if (ch) dirty = true;
    return J(res, msgs);
  }
  return false;
}

function runCmd(cmd, args, opts = {}) {
  return new Promise(resolve => {
    execFile(cmd, args, { timeout: opts.timeout || 600000, maxBuffer: 10 * 1024 * 1024, ...opts }, (err, stdout, stderr) => {
      resolve({ ok: !err, code: err ? err.code : 0, stdout: String(stdout || ''), stderr: String(stderr || '') });
    });
  });
}

async function studioApi(p, req, res) {
  if (p === '/api/pick-folder' && req.method === 'POST') {
    if (process.platform !== 'darwin') return J(res, { err: 'Native folder picker is macOS-only; paste a path directly.' }, 400);
    const r = await runCmd('osascript', ['-e', 'POSIX path of (choose folder with prompt "Select your footage folder")'], { timeout: 120000 });
    if (!r.ok || !r.stdout.trim()) return J(res, { err: 'Cancelled' });
    return J(res, { path: r.stdout.trim() });
  }
  if (p === '/api/projects' && req.method === 'GET') {
    fs.mkdirSync(PROJECTS, { recursive: true });
    const entries = fs.readdirSync(PROJECTS, { withFileTypes: true }).filter(d => d.isDirectory() && !d.name.startsWith('.'));
    const projects = entries.map(d => {
      const pd = path.join(PROJECTS, d.name);
      let clips = 0;
      try { clips = JSON.parse(fs.readFileSync(path.join(pd, 'clips.json'), 'utf8')).length; } catch {}
      let reels = 0;
      try { reels = fs.readdirSync(path.join(pd, 'out')).filter(f => f.endsWith('.mp4') && !f.endsWith('.tmp.mp4')).length; } catch {}
      return { slug: d.name, clips, reels };
    });
    return J(res, { projects });
  }
  if (p === '/api/import' && req.method === 'POST') {
    const b = await body(req);
    const slug = String((b && b.slug) || '').trim().toLowerCase().replace(/[^a-z0-9-_]/g, '-').replace(/^-+|-+$/g, '');
    const source = String((b && b.source) || '').trim();
    if (!slug || !source) return J(res, { ok: false, err: 'slug and source are required' }, 400);
    const projDir = path.join(PROJECTS, slug);
    fs.mkdirSync(projDir, { recursive: true });
    const brief = `# ${slug}\n\n- Handle: ${b.handle || '@creator'}\n- Target count: ${b.count || 20}\n- Source: ${source}\n- Vibe/notes: ${b.vibe || ''}\n`;
    fs.writeFileSync(path.join(projDir, 'BRIEF.md'), brief);
    const isDrive = /^https?:\/\//i.test(source);
    const args = [path.join(KIT_ROOT, 'engine', 'drive_pull.py'), '--project', projDir, isDrive ? '--drive' : '--local', source];
    const r = await runCmd(VENV_PY, args);
    return J(res, { ok: r.ok, slug, output: (r.stdout + '\n' + r.stderr).trim(), err: r.ok ? null : r.stderr.trim() });
  }
  if (p === '/api/taste' && req.method === 'GET') {
    const content = fs.existsSync(TASTE_PATH) ? fs.readFileSync(TASTE_PATH, 'utf8') : '';
    return J(res, { content });
  }
  if (p === '/api/taste' && req.method === 'POST') {
    const b = await body(req);
    if (!b || typeof b.content !== 'string') return J(res, { ok: false }, 400);
    fs.writeFileSync(TASTE_PATH, b.content, 'utf8');
    return J(res, { ok: true });
  }
  if (p === '/api/vercel/status' && req.method === 'GET') {
    const r = await runCmd('npx', ['--yes', 'vercel', 'whoami'], { timeout: 20000 });
    const lines = r.stdout.trim().split('\n').filter(Boolean);
    const user = r.ok && lines.length ? lines[lines.length - 1].trim() : null;
    return J(res, { loggedIn: Boolean(user), user });
  }
  if (p === '/api/vercel/login' && req.method === 'POST') {
    const r = await runCmd('npx', ['--yes', 'vercel', 'login'], { timeout: 120000 });
    return J(res, { ok: r.ok, output: (r.stdout + '\n' + r.stderr).trim() });
  }
  if (p === '/api/vercel/deploy' && req.method === 'POST') {
    const b = await body(req);
    const slug = String((b && b.slug) || '').trim().replace(/[^a-z0-9-_]/gi, '');
    if (!slug) return J(res, { ok: false, err: 'missing slug' }, 400);
    const projDir = path.join(PROJECTS, slug);
    const r = await runCmd(VENV_PY, [path.join(KIT_ROOT, 'engine', 'deploy_vercel.py'), '--project', projDir]);
    const out = (r.stdout + '\n' + r.stderr).trim();
    const m = out.match(/DEPLOYED_URL=(https:\/\/\S+)/);
    return J(res, { ok: r.ok, url: m ? m[1] : null, output: out, err: r.ok ? null : out });
  }
  return false;
}

http
  .createServer(async (req, res) => {
    const u = new URL(req.url, 'http://localhost');
    const p = decodeURIComponent(u.pathname) || '/';
    if (p.includes('..')) {
      res.writeHead(400);
      return res.end();
    }
    if (p === '/studio' || p === '/studio/') {
      return sendFile(req, res, path.join(ROOT, 'public', 'studio.html'));
    }
    if (p.startsWith('/api/')) {
      const sr = await studioApi(p, req, res);
      if (sr !== false) return;
    }
    if (p.startsWith('/api/') && p !== '/api/events' && p !== '/api/manifest' && p !== '/api/stats') {
      const r = await social(p, u, req, res);
      if (r !== false) return;
    }
    if (p === '/api/manifest') {
      res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-cache' });
      return res.end(
        JSON.stringify(
          manifest()
            .filter(i => !i.hidden)
            .map(({ source, reel_json, ...pub }) => pub)
        )
      );
    }
    if (p === '/api/events' && req.method === 'POST') {
      let raw = '';
      req.on('data', c => { raw += c; if (raw.length > 2e5) req.destroy(); });
      req.on('end', () => {
        let arr;
        try { arr = JSON.parse(raw); } catch { res.writeHead(400); return res.end(); }
        if (!Array.isArray(arr)) arr = [arr];
        const ts = Date.now();
        fs.appendFileSync(EVENTS, arr.slice(0, 200).map(e => JSON.stringify({ ...e, ts })).join('\n') + '\n');
        res.writeHead(204);
        res.end();
      });
      return;
    }
    if (p === '/api/stats') {
      return J(res, stats());
    }
    if (p.startsWith('/media/')) {
      return sendFile(req, res, path.join(MEDIA, path.basename(p)));
    }
    if (p === '/' || p === '/index.html') {
      return sendFile(req, res, path.join(ROOT, 'public', 'index.html'));
    }
    return sendFile(req, res, path.join(ROOT, 'public', path.basename(p)));
  })
  .listen(PORT, HOST, () => {
    console.log(`Reels Review App running at http://${HOST}:${PORT}`);
  });
