"""bodhi pipeline 共享库 — slate 命名 / sha256 / mtime 排版本 / jsonl append."""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # ~/claw/bodhi


# ── slate 命名解析 ────────────────────────────────────────────────────

SLATE_RE = re.compile(
    r"^(?P<ep>E\d{2}[a-z]?)\.(?P<shot>M\d{2,3}[a-z]?)"
    r"(?:\.(?P<kind>[a-z][a-z\-]*))?"
    r"(?:\.(?P<vt>[tv]\d{3}))?"
    r"\.(?P<ext>[a-z0-9]+)$"
)


def parse_slate(name: str) -> dict | None:
    """`E01.M07.t002.mp4` → {ep, shot, kind, vt, ext} 或 None."""
    m = SLATE_RE.match(name)
    return m.groupdict() if m else None


def slate(ep: str, shot: str, ext: str, *, kind: str | None = None,
          take: int | None = None, version: int | None = None) -> str:
    parts = [ep, shot]
    if kind:
        parts.append(kind)
    if take is not None:
        parts.append(f"t{take:03d}")
    elif version is not None:
        parts.append(f"v{version:03d}")
    return ".".join(parts) + "." + ext.lstrip(".")


# ── 哈希 ──────────────────────────────────────────────────────────────


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ── 时间戳 ────────────────────────────────────────────────────────────


def utcnow_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def mtime_iso(p: Path) -> str:
    ts = p.stat().st_mtime
    return _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── ID 生成 ───────────────────────────────────────────────────────────


def new_run_id() -> str:
    now = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"r_{now}_{secrets.token_hex(2)}"


def new_task_id() -> str:
    return "t_" + secrets.token_hex(3)


# ── jsonl append（atomic-ish）────────────────────────────────────────


def append_jsonl(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
    with path.open("a", encoding="utf-8") as f:
        f.write(line)


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("//"):
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


# ── 资产 published 解析 ──────────────────────────────────────────────


def resolve_published(asset_ref) -> tuple[Path, int, str, str]:
    """解析 asset 引用 → (当前 published 文件路径, version, name, ext).

    asset_ref 形式：
      1. 目录路径 + 目录内有 published.json（单资产目录）
      2. 路径形如 <dir>/<name>，解析为 <dir>/<name>.published.json（flat 多资产）

    published.json 形如 {"version": 3, "name": "...", "ext": "png", ...}
    """
    p = Path(asset_ref)
    if p.is_dir() and (p / "published.json").exists():
        pub = p / "published.json"
        asset_dir = p
    else:
        asset_dir = p.parent
        name_hint = p.name
        pub = asset_dir / f"{name_hint}.published.json"
        if not pub.exists():
            raise FileNotFoundError(f"no published file: {pub}")
    info = json.loads(pub.read_text(encoding="utf-8"))
    name = info.get("name") or asset_dir.name
    ext = info.get("ext", "png")
    v = int(info["version"])
    fname = f"{name}.v{v:03d}.{ext}"
    fpath = asset_dir / fname
    if not fpath.exists():
        raise FileNotFoundError(
            f"published.json points at v{v:03d} but {fpath} missing"
        )
    return fpath, v, name, ext


def write_published(asset_dir: Path, *, name: str, ext: str, version: int,
                    by: str = "system", reason: str = "",
                    flat: bool = True) -> Path:
    """写 published 文件。flat=True 时写 `<dir>/<name>.published.json`。"""
    pub = asset_dir / (f"{name}.published.json" if flat else "published.json")
    prev = None
    if pub.exists():
        try:
            prev = int(json.loads(pub.read_text(encoding="utf-8"))["version"])
        except Exception:
            prev = None
    info = {
        "name": name,
        "ext": ext,
        "version": version,
        "ts": utcnow_iso(),
        "by": by,
        "supersedes": prev,
        "lock_reason": reason,
    }
    pub.write_text(
        json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return pub


# ── 版本 / take 号分配 ──────────────────────────────────────────────


VERSION_RE = re.compile(r"\.v(\d{3})\.[^.]+$")
TAKE_RE = re.compile(r"\.t(\d{3})\.[^.]+$")


def next_version(asset_dir: Path, name: str, ext: str) -> int:
    """扫描 `<name>.vNNN.<ext>`，返回下一个可用版本号。"""
    if not asset_dir.exists():
        return 1
    used = []
    for p in asset_dir.iterdir():
        if not p.is_file():
            continue
        if not p.name.startswith(name + "."):
            continue
        if not p.name.endswith("." + ext):
            continue
        m = VERSION_RE.search(p.name)
        if m:
            used.append(int(m.group(1)))
    return max(used, default=0) + 1


def next_take(raw_dir: Path, ep: str, shot: str, ext: str) -> int:
    """扫描 `EP.SHOT.tNNN.<ext>`，返回下一个 take 号。"""
    if not raw_dir.exists():
        return 1
    prefix = f"{ep}.{shot}."
    used = []
    for p in raw_dir.iterdir():
        if not p.is_file() or not p.name.startswith(prefix):
            continue
        if not p.name.endswith("." + ext):
            continue
        m = TAKE_RE.search(p.name)
        if m:
            used.append(int(m.group(1)))
    return max(used, default=0) + 1


# ── 路径 helpers ──────────────────────────────────────────────────────


def episode_dir(ep: str) -> Path:
    """E01 → episodes/E01_*. 如果没找到匹配返回 episodes/E01_."""
    base = ROOT / "episodes"
    if not base.exists():
        return base / ep
    for d in base.iterdir():
        if d.is_dir() and d.name.startswith(ep + "_"):
            return d
    return base / ep


def runs_path(ep: str | None) -> Path:
    if ep:
        return episode_dir(ep) / "runs.jsonl"
    return ROOT / "series" / "runs.jsonl"


def state_events_path(ep: str | None) -> Path:
    if ep:
        return episode_dir(ep) / "state-events.jsonl"
    return ROOT / "series" / "state-events.jsonl"


def runs_log_dir() -> Path:
    return ROOT / "_logs" / "runs"


# ── 04_shot-list / 04b_keyframes scene 路径解析 ──────────────────────────
_SHOT_SCENE_CACHE: dict[tuple[str, str], str] = {}


def scene_for_shot(ep: str, shot: str) -> str | None:
    """查 04_shot-list/<scene>.json 哪个 scene 含此 shot；返回 scene_id 或 None。

    缓存：进程级 (ep, shot) → scene_id。首次调用按 _meta.scene_order 扫所有 S*.json
    建索引；后续 O(1)。
    """
    import json
    key = (ep, shot)
    if key in _SHOT_SCENE_CACHE:
        return _SHOT_SCENE_CACHE[key]
    sl_dir = episode_dir(ep) / "04_shot-list"
    meta_path = sl_dir / "_meta.json"
    if not meta_path.exists():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    for sid in meta.get("scene_order", []):
        sp = sl_dir / f"{sid}.json"
        if not sp.exists():
            continue
        try:
            sd = json.loads(sp.read_text(encoding="utf-8"))
        except Exception:
            continue
        for s in sd.get("shots", []):
            sid_m = s.get("id")
            if sid_m:
                _SHOT_SCENE_CACHE[(ep, sid_m)] = sid
    return _SHOT_SCENE_CACHE.get(key)


def _per_scene_dir(ep: str, sub: str, shot: str | None) -> Path:
    base = episode_dir(ep) / sub
    if shot is None:
        return base
    scene = scene_for_shot(ep, shot)
    if scene:
        return base / scene
    return base


def keyframe_dir(ep: str, shot: str | None = None) -> Path:
    """04b_keyframes/<scene>/；shot 给定时按所在场返回子目录，否则返回根。"""
    return _per_scene_dir(ep, "04b_keyframes", shot)


def raw_dir(ep: str, shot: str | None = None) -> Path:
    """raw/<scene>/；shot 给定时按所在场返回子目录，否则返回根。"""
    return _per_scene_dir(ep, "raw", shot)


def prompts_dir(ep: str, shot: str | None = None) -> Path:
    """episode-level .prompts/<scene>/；shot 给定时按所在场返回子目录，否则返回根。

    注意：本 helper 仅覆盖 episode-level 镜头 prompts（episodes/<EP>/.prompts/）；
    asset-level prompts（scenes/.prompts/, characters/<X>/<kind>/.prompts/）按
    asset-dir 邻接约定，调用方直接拼路径。
    """
    return _per_scene_dir(ep, ".prompts", shot)


def relpath(p: Path) -> str:
    """绝对/相对路径都规整成相对 ROOT 的 posix 字符串。"""
    p = Path(p)
    if not p.is_absolute():
        p = (Path.cwd() / p).resolve()
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return p.as_posix()
