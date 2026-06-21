#!/usr/bin/env python3
"""Static export of the (read-only) bodhi-web dashboard.

Launches a local read-only server (server.py, no --rw), crawls every GET
endpoint, bakes the responses + all referenced media + image thumbnails into a
static tree, builds a client-side search index, and patches app.js / index.html
so the result is a pure static, READ-ONLY site:

  * no edit affordances (forces rw=false → every select/编辑/换图/即梦生成/lock
    button is hidden),
  * query-string endpoints (runs/events/search) baked into static JSON,
  * Tailwind vendored locally (no external CDN),
  * only files referenced by the baked API are copied (allow-list) — so
    voices/<role>/voice.json (auth-bearing) and .env never get exported.

Usage:  python3 export_static.py [OUT_DIR]
Default OUT_DIR: <repo>/_export/dashboard
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else (ROOT / "_export" / "dashboard")
PORT = int(os.environ.get("EXPORT_PORT", "7799"))
BASE = f"http://127.0.0.1:{PORT}"

sys.path.insert(0, str(HERE))
import thumbs  # noqa: E402

IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
# never export these even if some field references them
EXCLUDE_RE = re.compile(r"(^|/)voice\.json$|\.env$|(^|/)\.git/|(^|/)\.ssh/")

BAKED: list = []  # every baked JSON object, scanned later for media paths


def log(*a):
    print("[export]", *a, flush=True)


# ---------------------------------------------------------------- server
def start_server():
    env = dict(os.environ, BODHI_WEB_QUIET="1")
    p = subprocess.Popen(
        [sys.executable, str(HERE / "server.py"), "--port", str(PORT), "--no-open"],
        cwd=str(HERE), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    for _ in range(60):
        try:
            urllib.request.urlopen(BASE + "/api/rw", timeout=2)
            log(f"server up on {PORT}")
            return p
        except Exception:
            time.sleep(0.25)
    p.kill()
    raise RuntimeError("read-only server did not come up")


# ---------------------------------------------------------------- fetch/save
def fetch(path: str) -> bytes:
    with urllib.request.urlopen(BASE + path, timeout=600) as r:
        return r.read()


def fetch_json(path: str):
    return json.loads(fetch(path).decode("utf-8"))


def enc(rel: str) -> str:
    return "/".join(urllib.parse.quote(s) for s in rel.split("/"))


def save_bytes(url_path: str, data: bytes):
    p = OUT / url_path.lstrip("/")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def save_json(url_path: str, obj):
    save_bytes(url_path, json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def bake(url_path: str, obj=None):
    """Fetch (if obj is None) and persist a GET endpoint at its URL path."""
    if obj is None:
        obj = fetch_json(url_path)
    save_json(url_path, obj)
    BAKED.append(obj)
    return obj


# ---------------------------------------------------------------- crawl
def crawl():
    for u in ("/api/dashboard", "/api/series", "/api/characters", "/api/scenes",
              "/api/props", "/api/packaging", "/api/budget"):
        bake(u)
        log("baked", u)

    save_json("/api/rw", {"rw": False})  # force read-only client-side

    series = fetch_json("/api/series")
    ep_ids = [e.get("id") for e in series.get("episodes", []) if e.get("id")]
    log("episodes:", ep_ids)
    for ep in ep_ids:
        for tmpl in ("/api/episode/%s", "/api/shots/%s", "/api/audio/%s",
                     "/api/lint/%s", "/api/continuity/%s"):
            u = tmpl % ep
            try:
                bake(u)
            except Exception as e:
                log("  skip", u, "->", e)

    chars = fetch_json("/api/characters").get("items", [])
    names = [c.get("name") for c in chars if c.get("name")]
    log(f"characters: {len(names)}")
    for nm in names:
        for tmpl in ("/api/character/%s", "/api/character-usage/%s"):
            u = tmpl % enc(nm)
            try:
                bake(u)
            except Exception as e:
                log("  skip", u, "->", e)

    runs = fetch_json("/api/runs?limit=1000000")
    save_json("/api/runs.json", runs)
    BAKED.append(runs)
    log("runs:", runs.get("total"))

    events = fetch_json("/api/events?limit=1000000")
    save_json("/api/events.json", events)
    BAKED.append(events)
    log("events:", len(events.get("items", [])))

    build_search_index(ep_ids)


def build_search_index(ep_ids):
    shots = []
    for ep in ep_ids:
        f = OUT / "api" / "shots" / ep
        if not f.exists():
            continue
        d = json.loads(f.read_text(encoding="utf-8"))
        for s in d.get("shots", []):
            shots.append({
                "ep": s.get("ep", ep), "id": s.get("id"),
                "scene": s.get("scene", ""), "dialogue": s.get("dialogue", "") or "",
                "_blob": json.dumps(s, ensure_ascii=False).lower(),
            })
    chars = []
    cf = OUT / "api" / "characters"
    if cf.exists():
        for c in json.loads(cf.read_text(encoding="utf-8")).get("items", []):
            nm, sm = c.get("name", ""), (c.get("summary") or "")
            chars.append({"name": nm, "summary": sm, "_blob": (nm + " " + sm).lower()})

    def asset_group(name):
        out = []
        af = OUT / "api" / name
        if af.exists():
            for it in json.loads(af.read_text(encoding="utf-8")).get("items", []):
                blob = " ".join(str(it.get(k, "") or "") for k in ("stem", "path", "lock_reason"))
                out.append({"stem": it.get("stem"), "path": it.get("path", ""),
                            "lock_reason": it.get("lock_reason"), "_blob": blob.lower()})
        return out

    idx = {"shots": shots, "characters": chars,
           "scenes": asset_group("scenes"), "props": asset_group("props")}
    save_json("/api/search-index.json", idx)
    log(f"search-index: {len(shots)} shots / {len(chars)} chars / "
        f"{len(idx['scenes'])} scenes / {len(idx['props'])} props")


# ---------------------------------------------------------------- media
def collect_paths() -> set:
    found = set()

    def walk(o):
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        elif isinstance(o, str):
            v = o.strip().lstrip("/")
            if not v or "\n" in v or len(v) > 400:
                return
            if EXCLUDE_RE.search(v):
                return
            try:
                if (ROOT / v).is_file():
                    found.add(v)
            except OSError:
                return

    for obj in BAKED:
        walk(obj)
    return found


def copy_media():
    paths = sorted(collect_paths())
    log(f"{len(paths)} referenced files to copy")
    n_img = 0
    total_bytes = 0
    for i, rel in enumerate(paths):
        src = ROOT / rel
        dst = OUT / "media" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists():
            shutil.copy2(src, dst)
        try:
            total_bytes += src.stat().st_size
        except OSError:
            pass
        if src.suffix.lower() in IMG_EXT:
            for size in ("sm", "md", "lg"):
                tp = thumbs.thumb(rel, size)
                if tp and tp.exists():
                    td = OUT / "thumb" / size / rel
                    td.parent.mkdir(parents=True, exist_ok=True)
                    if not td.exists():
                        shutil.copy2(tp, td)
            n_img += 1
        if i % 200 == 0:
            log(f"  …{i}/{len(paths)}")
    log(f"copied {len(paths)} files (~{total_bytes/1e9:.2f} GB), thumbed {n_img} images")


# ---------------------------------------------------------------- frontend
def _rep(s: str, old: str, new: str, label: str) -> str:
    if old not in s:
        raise SystemExit(f"PATCH MISS [{label}] — anchor not found, aborting")
    return s.replace(old, new, 1)


def patch_app(app: str) -> str:
    # 1) force read-only (hides every edit affordance — all are `if(rw)` gated)
    app = _rep(app, "let _rwCache = null;",
               "let _rwCache = false;  // static export: read-only", "rw")
    # 2) runs: bake full set, filter client-side (no query string on static host)
    app = _rep(
        app,
        "  const limit = 200;\n"
        "  let url = '/api/runs?limit=' + limit;\n"
        "  if (stage) url += '&stage=' + encodeURIComponent(stage);\n"
        "  if (ep) url += '&ep=' + encodeURIComponent(ep);\n"
        "  const d = await api(url);",
        "  const limit = 200;\n"
        "  let _r = (await api('/api/runs.json')).items || [];\n"
        "  if (ep) _r = _r.filter(x => x.ep === ep);\n"
        "  if (stage) _r = _r.filter(x => x.stage === stage);\n"
        "  const d = { items: _r, total: _r.length };",
        "runs")
    app = _rep(app, "'运行日志 ' + d.total + '/' + limit",
               "'运行日志 ' + d.total + ' 条'", "runs-heading")
    # 3) events: static
    app = _rep(app, "const d = await api('/api/events?limit=300');",
               "const d = await api('/api/events.json');", "events")
    # 4) search: client-side index
    app = _rep(
        app,
        "async function doSearch(q) {\n"
        "  const box = $('#search-results');\n"
        "  if (!q || q.length < 1) { box.classList.add('hidden'); box.innerHTML = ''; return; }\n"
        "  const r = await api('/api/search?q=' + encodeURIComponent(q));",
        "let _searchIndex = null;\n"
        "async function doSearch(q) {\n"
        "  const box = $('#search-results');\n"
        "  if (!q || q.length < 1) { box.classList.add('hidden'); box.innerHTML = ''; return; }\n"
        "  if (!_searchIndex) _searchIndex = await api('/api/search-index.json');\n"
        "  const _ql = q.toLowerCase();\n"
        "  const _f = (a) => (a || []).filter(it => (it._blob || '').includes(_ql)).slice(0, 50);\n"
        "  const r = { shots: _f(_searchIndex.shots), characters: _f(_searchIndex.characters),"
        " scenes: _f(_searchIndex.scenes), props: _f(_searchIndex.props) };",
        "search")
    # 5) no auto-refresh polling on a static site
    app = _rep(app, "if (localStorage.getItem('autoRefresh') === '1') setAutoRefresh(true);",
               "if (false) setAutoRefresh(true);", "autorefresh")
    return app


def vendor_tailwind(dst: Path):
    req = urllib.request.Request("https://cdn.tailwindcss.com",
                                 headers={"User-Agent": "Mozilla/5.0"})
    data = urllib.request.urlopen(req, timeout=60).read()
    dst.write_bytes(data)
    log(f"vendored tailwind ({len(data)//1024} KB)")


def patch_frontend():
    shutil.copy2(HERE / "style.css", OUT / "style.css")
    (OUT / "app.js").write_text(patch_app((HERE / "app.js").read_text(encoding="utf-8")),
                                encoding="utf-8")
    idx = (HERE / "index.html").read_text(encoding="utf-8")
    idx = _rep(idx, '<script src="https://cdn.tailwindcss.com"></script>',
               '<script src="/tailwind.js"></script>', "tailwind-src")
    (OUT / "index.html").write_text(idx, encoding="utf-8")
    try:
        vendor_tailwind(OUT / "tailwind.js")
    except Exception as e:
        log("WARN tailwind vendor failed:", e, "— keeping CDN reference")
        (OUT / "index.html").write_text(
            idx.replace('<script src="/tailwind.js"></script>',
                        '<script src="https://cdn.tailwindcss.com"></script>'),
            encoding="utf-8")


# ---------------------------------------------------------------- main
def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    log("OUT =", OUT)
    srv = start_server()
    try:
        crawl()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()
    copy_media()
    patch_frontend()
    log("DONE →", OUT)


if __name__ == "__main__":
    main()
