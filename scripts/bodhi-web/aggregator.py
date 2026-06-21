"""数据聚合层：读 BODHI 真相源 → API 响应字典。

不引入新存储；mtime 缓存避免每次都重读。
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

# ── 简单 mtime 缓存 ─────────────────────────────────────────────
_CACHE: dict[str, tuple[float, Any]] = {}


def _cached(key: str, paths: list[Path], compute) -> Any:
    """key 缓存；任何 path mtime > 缓存时刻就重算。"""
    sig = max((p.stat().st_mtime for p in paths if p.exists()), default=0.0)
    if key in _CACHE and _CACHE[key][0] >= sig:
        return _CACHE[key][1]
    val = compute()
    _CACHE[key] = (sig, val)
    return val


# ── shots 短 TTL 缓存 ───────────────────────────────────────────
# list_episode_shots 每次全盘 glob raw/keyframes/prompts + 读 runs.jsonl，
# 而它被 /api/shots、/api/episode、dashboard、search 反复调（一次页面渲染 + 每开 modal）。
# 深层文件写入不会 bump 顶层目录 mtime，正确 mtime 签名代价高，故用短 TTL +
# 写入后显式 invalidate（select/regen/published 走 server.py）兼顾性能与即时刷新。
_SHOTS_CACHE: dict[str, tuple[float, dict]] = {}
_SHOTS_TTL = 3.0
# character_scene_usage_all 全集出镜聚合：底层 list_episode_shots 已 TTL+invalidate，
# 这里再缓存聚合结果，省掉「打开角色详情 / dashboard / search」反复全集遍历构建。
# done 依赖深层 take/selected（mtime 不冒泡）→ 同 shots 用 TTL 兜底 + 写后 invalidate，语义一致。
_USAGE_CACHE: tuple[float, dict] | None = None


def invalidate_shots(ep: str | None = None) -> None:
    """写操作后调用：清掉某集（或全部）的 shots 缓存，保证下一次请求读到最新。"""
    global _USAGE_CACHE
    _USAGE_CACHE = None  # 全集聚合，任一集变更即失效
    if ep is None:
        _SHOTS_CACHE.clear()
    else:
        _SHOTS_CACHE.pop(ep, None)


def read_jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return out


def read_json(p: Path) -> Any:
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def relpath(p: Path) -> str:
    try:
        return str(p.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(p)


def resolve_ref_token(token: str) -> str | None:
    """ref_images token → ROOT 相对图片路径（供 /media、/thumb 用），解析不出返回 None。

    token 文法（均相对 ROOT）：
      characters/X/base/01.png            普通文件路径
      characters/X/base/01@published      读 01.published.json → 01.v<NNN>.<ext>
      episodes/.../raw/E01.M01.t001.mp4#last-frame   视频帧 ref（# 后缀仅作标注，按视频取帧）
    """
    if not token or not isinstance(token, str):
        return None
    token = token.strip()
    if "#" in token:  # 帧标注（#last-frame 等）—— 落到底层文件，由 thumb 抽帧
        token = token.split("#", 1)[0]

    ext = None
    if token.endswith("@published"):
        base = token[: -len("@published")]  # characters/X/base/01
    else:
        p = ROOT / token
        if p.exists():
            return token  # 普通路径直接命中
        # 旧约定：写成 <stem>.png 但实际只有 <stem>.v001.png + published.json，
        # 退回当作发布资产解析（去掉扩展名后走 published / 版本号兜底）
        base, _, ext = token.rpartition(".")
        if not base:
            return None

    # 1) published.json → 锁定版本文件
    info = read_json(ROOT / (base + ".published.json"))
    if info:
        ver = info.get("version", 1)
        e = info.get("ext", ext or "png")
        cand = ROOT / f"{base}.v{int(ver):03d}.{e}"
        if cand.exists():
            return relpath(cand)
        cand = ROOT / f"{base}.{e}"
        if cand.exists():
            return relpath(cand)
    # 2) 无 published.json：取最高版本 <stem>.v*.<ext>
    bp = ROOT / base
    e = ext or "png"
    if bp.parent.exists():
        cands = sorted(bp.parent.glob(f"{bp.name}.v*.{e}"))
        if cands:
            return relpath(cands[-1])
    return None


def shot_refs_from_prompt(prompt_rel: str | None, data: dict | None = None) -> list[dict]:
    """读 .prompts/<scene>/<shot>.json，把 ref_images/refs + ref_binding 解析成可显示的 ref 列表。
    data 可传入已读 JSON（list_episode_shots 批量时复用，省一次 read_json）。"""
    if not prompt_rel:
        return []
    if data is None:
        data = read_json(ROOT / prompt_rel)
    if not isinstance(data, dict):
        return []
    # 旧 schema 用 ref_images，v1 schema（M18a 起）用 refs —— 两者都认
    tokens = data.get("ref_images") or data.get("refs") or []
    binding = data.get("ref_binding") or {}
    refs = []
    for i, tok in enumerate(tokens):
        path = resolve_ref_token(tok)
        label = binding.get(f"图片{i+1}") or binding.get(f"Image {i+1}") or ""
        refs.append({
            "slot": i + 1,
            "token": tok,
            "path": path,                       # None = 解析不到文件（断链）
            "label": label,
            "published": isinstance(tok, str) and tok.endswith("@published"),
        })
    return refs


def shot_voice_ref_from_prompt(prompt_rel: str | None, data: dict | None = None) -> dict | None:
    """读 .prompts/<scene>/<shot>.json 的 voice_ref（即梦 Omni 声音参考音频），
    解析成可在 dashboard 试听/下载的条目。无则返回 None。
    data 可传入已读 JSON（与 shot_refs_from_prompt 共用一次 read_json）。"""
    if not prompt_rel:
        return None
    if data is None:
        data = read_json(ROOT / prompt_rel)
    if not isinstance(data, dict):
        return None
    vr = data.get("voice_ref")
    if not vr or not isinstance(vr, str):
        return None
    path = resolve_ref_token(vr)          # voices/<角色>/voiceref.wav 等直链 → 原样返回
    if not path:
        return None
    sd = data.get("speech_design") or {}
    return {"path": path, "token": vr, "label": sd.get("voice_mode") or "即梦 Omni 声音参考"}


def episode_dir(ep: str) -> Path:
    """E01 → episodes/E01_恒伽达/."""
    for p in (ROOT / "episodes").iterdir() if (ROOT / "episodes").exists() else []:
        if p.name.startswith(ep + "_"):
            return p
    return ROOT / "episodes" / ep


def list_audio(ep: str) -> dict:
    """该集声音资产：MX 配乐母带（audio/mx/<cue>.published.json）+ 逐镜配音（DX/VO）。"""
    edir = episode_dir(ep)
    # ── MX 母带：asset 模式产出，<cue>.published.json → 当前 vNNN.<ext> ──
    mx = []
    mx_dir = edir / "audio" / "mx"
    if mx_dir.exists():
        for pubf in sorted(mx_dir.glob("*.published.json")):
            cue = pubf.name[: -len(".published.json")]
            info = read_json(pubf) or {}
            ver = int(info.get("version", 1) or 1)
            ext = info.get("ext", "wav")
            cand = mx_dir / f"{cue}.v{ver:03d}.{ext}"
            if not cand.exists():
                cand = mx_dir / f"{cue}.{ext}"
            man = read_jsonl(mx_dir / f"{cue}.manifest.jsonl")
            last = man[-1] if man else {}
            # 类别 + 简介 来自 .prompts/mx/<cue>.music.json（缺失/解析失败 → 默认 theme）
            category = "theme"
            pjson = {}
            try:
                pjson = read_json(edir / ".prompts" / "mx" / f"{cue}.music.json") or {}
            except Exception:
                pjson = {}
            if pjson.get("category") in ("theme", "scene"):
                category = pjson["category"]
            # 全部历史版本（含 legacy Lyria）：manifest 每行一版，标 published / 工具 / 文件是否在
            versions = []
            for e in man:
                evp = e.get("path")
                exists = bool(evp) and (ROOT / evp).exists()
                note = e.get("note")
                # 全片：note 里登记的 packaging 整曲（Suno cue 落盘是窗口版，全曲在 packaging）
                full = None
                if note:
                    fm = re.search(r"(series/packaging/\S+?\.(?:mp3|wav|m4a))", note)
                    if fm and (ROOT / fm.group(1)).exists():
                        full = fm.group(1)
                versions.append({
                    "version": e.get("version"),
                    "path": evp if exists else None,
                    "full_path": full,
                    "tool": e.get("tool") or e.get("src"),
                    "cost_cny": e.get("cost_cny"),
                    "ts": e.get("ts"),
                    "note": note,
                    "published": int(e.get("version") or 0) == ver,
                })
            versions.sort(key=lambda x: (x["version"] or 0), reverse=True)
            mx.append({
                "cue": cue,
                "label": _music_cn_label(cue, versions),   # 中文显示名（slug 拼音不好读）
                "path": relpath(cand) if cand.exists() else None,
                "version": ver,
                "ext": ext,
                "note": last.get("note"),
                "cost_cny": last.get("cost_cny"),
                "ts": last.get("ts"),
                "manifest_versions": len(man),
                "category": category,
                "desc": pjson.get("prompt"),       # 简介：可读风格描述
                "spec_note": pjson.get("note"),    # 工艺说明：这条 cue 是干嘛的
                "style": pjson.get("style"),       # Suno style tags（若有）
                "versions": versions,              # 全部版本含 legacy
            })
    # ── 逐镜配音：audio/<scene>/<ep>.<shot>.<kind>.{mp3,wav,m4a,opus}（排除 mx/）──
    voice = []
    audio_root = edir / "audio"
    if audio_root.exists():
        aud_re = re.compile(rf"^{ep}\.(M\d+[a-z]?)\.([\w\-]+)\.(mp3|wav|m4a|opus)$")
        for f in sorted(audio_root.glob("**/*")):
            if not f.is_file():
                continue
            rel_parent = f.parent.relative_to(audio_root)
            if rel_parent.parts and rel_parent.parts[0] in ("mx", "fx"):
                continue
            m = aud_re.match(f.name)
            if m:
                scene = rel_parent.parts[0] if rel_parent.parts else None
                voice.append({
                    "scene": scene, "shot": m.group(1),
                    "kind": m.group(2), "path": relpath(f),
                })
    # ── FX/AX 音效：asset 模式产出 audio/fx/<id>.published.json（ElevenLabs SFX 等）──
    fx = []
    fx_dir = edir / "audio" / "fx"
    if fx_dir.exists():
        for pubf in sorted(fx_dir.glob("*.published.json")):
            fid = pubf.name[: -len(".published.json")]
            info = read_json(pubf) or {}
            ver = int(info.get("version", 1) or 1)
            ext = info.get("ext", "mp3")
            cand = fx_dir / f"{fid}.v{ver:03d}.{ext}"
            if not cand.exists():
                cand = fx_dir / f"{fid}.{ext}"
            man = read_jsonl(fx_dir / f"{fid}.manifest.jsonl")
            last = man[-1] if man else {}
            # 简介/类别来自 .prompts/fx/<id>.sfx.json
            pjson = {}
            try:
                pjson = read_json(edir / ".prompts" / "fx" / f"{fid}.sfx.json") or {}
            except Exception:
                pjson = {}
            versions = []
            for e in man:
                evp = e.get("path")
                exists = bool(evp) and (ROOT / evp).exists()
                versions.append({
                    "version": e.get("version"),
                    "path": evp if exists else None,
                    "tool": e.get("tool") or e.get("src"),
                    "cost_cny": e.get("cost_cny"),
                    "ts": e.get("ts"),
                    "note": e.get("note"),
                    "published": int(e.get("version") or 0) == ver,
                })
            versions.sort(key=lambda x: (x["version"] or 0), reverse=True)
            fx.append({
                "id": fid,
                "path": relpath(cand) if cand.exists() else None,
                "version": ver,
                "ext": ext,
                "kind": pjson.get("kind"),       # ambient / spot
                "note": last.get("note"),
                "cost_cny": last.get("cost_cny"),
                "ts": last.get("ts"),
                "manifest_versions": len(man),
                "desc": pjson.get("prompt"),     # 中文可读简介
                "text": pjson.get("text"),       # 生成用 EN prompt
                "spec_note": pjson.get("note"),
                "versions": versions,
            })
    # ── 试听 audition：情绪→乐器 配方教学样本，asset 模式 audio/audition/<id>.published.json ──
    #    非 production cue，纯学习/找感觉用；元数据(情绪/乐器配方/用途) 读 .prompts/audition/<id>.music.json
    audition = []
    aud_dir = edir / "audio" / "audition"
    if aud_dir.exists():
        for pubf in sorted(aud_dir.glob("*.published.json")):
            aid = pubf.name[: -len(".published.json")]
            info = read_json(pubf) or {}
            ver = int(info.get("version", 1) or 1)
            ext = info.get("ext", "mp3")
            man = read_jsonl(aud_dir / f"{aid}.manifest.jsonl")
            last = man[-1] if man else {}
            pjson = {}
            try:
                pjson = read_json(edir / ".prompts" / "audition" / f"{aid}.music.json") or {}
            except Exception:
                pjson = {}
            # 这次 gen 的全部结果：CLI 一次出两首 A/B，各留 全曲 + librosa 抽的 30s 高潮段。
            # A 全曲 = published 资产(v001)；其余三个是同目录约定命名 sibling。
            a_full = aud_dir / f"{aid}.v{ver:03d}.{ext}"
            if not a_full.exists():
                a_full = aud_dir / f"{aid}.{ext}"
            slots = [
                ("A", "full", "A · 全曲",     a_full),
                ("A", "clip", "A · 30s 高潮", aud_dir / f"{aid}.A.clip.{ext}"),
                ("B", "full", "B · 全曲",     aud_dir / f"{aid}.B.full.{ext}"),
                ("B", "clip", "B · 30s 高潮", aud_dir / f"{aid}.B.clip.{ext}"),
            ]
            variants = [
                {"variant": v, "kind": k, "label": lbl, "path": relpath(fp)}
                for (v, k, lbl, fp) in slots if fp.exists()
            ]
            # 卡片代表条：优先 A 的 30s 高潮（最快听到），无则首个变体
            rep = next((x for x in variants if x["kind"] == "clip"), None) \
                or (variants[0] if variants else None)
            audition.append({
                "id": aid,
                "mood": pjson.get("mood") or aid,        # 中文情绪名（卡片标题）
                "instruments": pjson.get("instruments"),  # 乐器配方（学习重点）
                "use_for": pjson.get("use_for"),          # 这类音乐用在哪种场景
                "rep_path": rep["path"] if rep else None,  # 卡片快听条（A 30s 高潮）
                "variants": variants,                      # 这次 gen 的全部结果（A/B × 全曲/30s）
                "ext": ext,
                "desc": pjson.get("prompt"),              # 中文可读说明
                "style": pjson.get("style"),              # Suno EN style tags（配方原文）
                "note": pjson.get("note") or last.get("note"),  # 教学 note 来自 prompt JSON
                "ts": last.get("ts"),
            })
    return {"ep": ep, "mx": mx, "fx": fx, "voice": voice, "audition": audition}


# ── Series / Episodes ─────────────────────────────────────────────
def get_series() -> dict:
    bible = read_json(ROOT / "series/series-bible.json") or {}
    episodes = read_json(ROOT / "series/episodes.json") or []
    return {
        "title": bible.get("title", "BODHI"),
        "logline": bible.get("logline"),
        "tone": bible.get("tone", []),
        "world": bible.get("world", {}),
        "visual_anchor": bible.get("visual_anchor"),
        "audio_anchor": bible.get("audio_anchor"),
        "naming_rules": bible.get("naming_rules", {}),
        "episodes": episodes,
    }


# ── Characters ────────────────────────────────────────────────────
def _scan_kind_dir(char_dir: Path, kind: str) -> list[dict]:
    """扫 base/expressions/costumes 目录，按 stem 聚合所有版本 + lock 标记。"""
    kind_dir = char_dir / kind
    if not kind_dir.is_dir():
        return []
    # 按 stem 分组（去 .vNNN / .published / .manifest）
    by_stem: dict[str, dict] = {}
    for f in kind_dir.iterdir():
        if not f.is_file():
            continue
        name = f.name
        # published.json
        m = re.match(r"^(.+)\.published\.json$", name)
        if m:
            stem = m.group(1)
            by_stem.setdefault(stem, {"stem": stem, "versions": [], "published": None})
            by_stem[stem]["published"] = read_json(f)
            continue
        # manifest.jsonl
        m = re.match(r"^(.+)\.manifest\.jsonl$", name)
        if m:
            stem = m.group(1)
            by_stem.setdefault(stem, {"stem": stem, "versions": [], "published": None})
            by_stem[stem]["manifest"] = read_jsonl(f)
            continue
        # 版本图：<stem>.vNNN.<ext> 或 <stem>.<ext>
        m = re.match(r"^(.+?)(?:\.v(\d{3}))?\.(png|jpg|jpeg|webp)$", name, re.I)
        if m:
            stem, vn, ext = m.group(1), m.group(2), m.group(3)
            by_stem.setdefault(stem, {"stem": stem, "versions": [], "published": None})
            by_stem[stem]["versions"].append({
                "version": int(vn) if vn else 0,
                "path": relpath(f),
                "ext": ext,
            })
    # 排序
    out = []
    for stem in sorted(by_stem):
        info = by_stem[stem]
        info["versions"].sort(key=lambda v: v["version"])
        info["kind"] = kind
        # lock 版本是 published.json.version；若版本 0 = 单版本 flat asset
        pub = info.get("published") or {}
        info["locked_version"] = pub.get("version")
        info["lock_reason"] = pub.get("lock_reason")
        info["lock_ts"] = pub.get("ts")
        # published.json 路径，供前端编辑
        pub_path = char_dir / kind / f"{stem}.published.json"
        if pub_path.exists():
            info["published_path"] = relpath(pub_path)
        out.append(info)
    return out


_ROLE_CLASSES = [("protagonist", "主角"), ("antagonist", "反派"),
                 ("shared", "跨集"), ("supporting", "配角"), ("extra", "群像")]
_ANCHOR_KEYS = ["multiview_facepass", "portrait_3q_left", "full_body_front"]


def _classify_role(role_raw: str) -> str:
    r = (role_raw or "").lower()
    for key, label in _ROLE_CLASSES:
        if key in r:
            return label
    return "其他"


def _char_md_meta(d: Path) -> dict:
    """CHARACTER.md → 角色定位行 + 配色身份行。"""
    out = {"role_raw": "", "color_identity": ""}
    md_path = d / "CHARACTER.md"
    if not md_path.exists():
        return out
    text = md_path.read_text(encoding="utf-8")
    m = re.search(r"\*\*角色\*\*：(.+)", text)
    if m:
        out["role_raw"] = m.group(1).strip()
    m = re.search(r"##\s*配色身份[^\n]*\n+([^\n#]+)", text)
    if m:
        out["color_identity"] = m.group(1).strip()
    return out


def _char_anchors(d: Path) -> dict:
    """face-pass / 配套锚就绪度：published 版本号或 None。"""
    return {k: (read_json(d / "base" / f"{k}.published.json") or {}).get("version")
            for k in _ANCHOR_KEYS}


def _norm_char_name(c: str) -> str:
    return re.sub(r"[（(].*$", "", c or "").strip()


def _episode_ids() -> list[str]:
    eps = []
    base = ROOT / "episodes"
    if base.exists():
        for edir in sorted(base.iterdir()):
            if edir.is_dir() and re.match(r"^E\d+", edir.name):
                eps.append(edir.name.split("_")[0])
    return eps


def character_scene_usage_all() -> dict[str, list[dict]]:
    """shot-list 计划层出镜索引：角色名 → [{ep, scene_id, scene_name, total, done, shots}]。"""
    global _USAGE_CACHE
    now = time.monotonic()
    if _USAGE_CACHE and _USAGE_CACHE[0] > now:
        return _USAGE_CACHE[1]
    usage: dict[str, dict] = defaultdict(dict)
    for ep in _episode_ids():
        data = list_episode_shots(ep)
        scene_names = {sc["id"]: sc.get("name") for sc in data.get("scenes", [])}
        for s in data.get("shots", []):
            for c in s.get("characters") or []:
                name = _norm_char_name(c)
                if not name:
                    continue
                k = (ep, s.get("scene_id"))
                rec = usage[name].get(k)
                if not rec:
                    rec = usage[name][k] = {
                        "ep": ep, "scene_id": s.get("scene_id"),
                        "scene_name": scene_names.get(s.get("scene_id")),
                        "total": 0, "done": 0, "shots": [],
                    }
                rec["total"] += 1
                if s.get("state") in ("selected", "cut"):
                    rec["done"] += 1
                rec["shots"].append({"id": s["id"], "state": s.get("state")})
    result = {n: sorted(m.values(), key=lambda r: (r["ep"], r["scene_id"] or ""))
              for n, m in usage.items()}
    _USAGE_CACHE = (now + _SHOTS_TTL, result)
    return result


def character_forms(name: str) -> list[dict]:
    """character-lock.jsonl 实际引用层：资产形态 → 用于哪些 ep·场·镜。"""
    by_asset: dict[str, dict] = {}
    for ep in _episode_ids():
        edirs = [p for p in (ROOT / "episodes").iterdir() if p.name.startswith(ep)]
        if not edirs:
            continue
        shot_scene = {s["id"]: s.get("scene_id") for s in list_episode_shots(ep).get("shots", [])}
        for r in read_jsonl(edirs[0] / "character-lock.jsonl"):
            if r.get("character") != name:
                continue
            key = f"{r.get('asset_kind')}/{r.get('asset')}"
            rec = by_asset.setdefault(key, {"asset": key, "versions": set(), "shots": set(), "scenes": set()})
            if r.get("version") is not None:
                rec["versions"].add(r["version"])
            sh = r.get("shot")
            if sh:
                rec["shots"].add(f"{ep}.{sh}")
                sc = shot_scene.get(sh)
                if sc:
                    rec["scenes"].add(f"{ep}·{sc}")
    return [{"asset": rec["asset"], "versions": sorted(rec["versions"]),
             "shots": sorted(rec["shots"]), "scenes": sorted(rec["scenes"])}
            for rec in sorted(by_asset.values(), key=lambda x: x["asset"])]


def character_recent_selected(name: str, limit: int = 8) -> list[dict]:
    """身份核对：该角色出镜且已 selected 的镜 → 选定 take strip。"""
    out = []
    for ep in _episode_ids():
        for s in list_episode_shots(ep).get("shots", []):
            if name not in [_norm_char_name(c) for c in (s.get("characters") or [])]:
                continue
            sel = s.get("selected")
            if not sel:
                continue
            take = next((t for t in s.get("takes") or [] if t.get("take") == sel.get("take")), None)
            if not take or not take.get("strip"):
                continue
            out.append({"ep": ep, "shot": s["id"], "scene_id": s.get("scene_id"),
                        "take": sel.get("take"), "strip": take["strip"], "ts": sel.get("ts")})
    out.sort(key=lambda x: x.get("ts") or "", reverse=True)
    return out[:limit]


def get_character(name: str) -> dict:
    char_dir = ROOT / "characters" / name
    if not char_dir.exists():
        return {"error": f"character not found: {name}"}
    md = ""
    md_path = char_dir / "CHARACTER.md"
    if md_path.exists():
        md = md_path.read_text(encoding="utf-8")
    meta = _char_md_meta(char_dir)
    return {
        "name": name,
        "character_md": md,
        "base": _scan_kind_dir(char_dir, "base"),
        "expressions": _scan_kind_dir(char_dir, "expressions"),
        "costumes": _scan_kind_dir(char_dir, "costumes"),
        "role_raw": meta["role_raw"],
        "role_class": _classify_role(meta["role_raw"]),
        "color_identity": meta["color_identity"],
        "anchors": _char_anchors(char_dir),
        "usage_scenes": character_scene_usage_all().get(name, []),
        "forms": character_forms(name),
        "recent_selected": character_recent_selected(name),
    }


def list_characters() -> list[dict]:
    chars_dir = ROOT / "characters"
    if not chars_dir.exists():
        return []
    usage_all = character_scene_usage_all()
    out = []
    for d in sorted(chars_dir.iterdir()):
        if not d.is_dir() or d.name.startswith("_"):
            continue
        # 主像：找 base/01* published 或第一个 base item
        base_items = _scan_kind_dir(d, "base")
        cover = None
        for it in base_items:
            if it["stem"].startswith("01"):
                lock_v = it.get("locked_version")
                # 找对应 version 的 path
                for v in it["versions"]:
                    if (lock_v is None and v["version"] == 0) or v["version"] == lock_v:
                        cover = v["path"]
                        break
                if not cover and it["versions"]:
                    cover = it["versions"][0]["path"]
                break
        if not cover and base_items and base_items[0]["versions"]:
            cover = base_items[0]["versions"][0]["path"]
        # 读 CHARACTER.md 第一段为简介
        md_path = d / "CHARACTER.md"
        summary = ""
        role = ""
        if md_path.exists():
            text = md_path.read_text(encoding="utf-8")
            m = re.search(r"\*\*角色\*\*：(.+)", text)
            if m:
                role = m.group(1).strip()
            m = re.search(r"\*\*首次出场\*\*：(.+)", text)
            first_ep = m.group(1).strip() if m else ""
            summary = role + (f" / {first_ep}" if first_ep else "")
        meta = _char_md_meta(d)
        out.append({
            "name": d.name,
            "cover": cover,
            "summary": summary,
            "asset_counts": {
                "base": len(base_items),
                "expressions": len(_scan_kind_dir(d, "expressions")),
                "costumes": len(_scan_kind_dir(d, "costumes")),
            },
            "role_raw": meta["role_raw"],
            "role_class": _classify_role(meta["role_raw"]),
            "color_identity": meta["color_identity"],
            "anchors": _char_anchors(d),
            "usage": [{k: v for k, v in r.items() if k != "shots"}
                      for r in usage_all.get(d.name, [])],
        })
    return out


# ── Scenes / Props ────────────────────────────────────────────────
def list_assets(kind_dir_name: str) -> list[dict]:
    """通用：扫 scenes/ 或 props/ 下 *.published.json + 目录内 published。"""
    base = ROOT / kind_dir_name
    if not base.exists():
        return []
    items: dict[str, dict] = {}
    # flat published：<name>.published.json
    for f in base.rglob("*.published.json"):
        if any(part.startswith("_") for part in f.parts):
            continue
        rel = relpath(f.parent if f.parent != base else base)
        stem = f.name.removesuffix(".published.json")
        if stem.endswith(".mesh"):
            continue  # 3D mesh（glb）不是图，跳过；其 2D 版同 stem 已单独成项
        key = f"{rel}/{stem}" if rel != kind_dir_name else stem
        pub = read_json(f) or {}
        # 找对应资产文件
        ext = pub.get("ext", "png")
        ver = pub.get("version", 1)
        # 候选路径
        candidates = []
        if f.parent == base:
            candidates = [
                base / f"{stem}.v{ver:03d}.{ext}",
                base / f"{stem}.{ext}",
            ]
        else:
            candidates = [
                f.parent / f"{stem}.v{ver:03d}.{ext}",
                f.parent / f"{stem}.{ext}",
            ]
        path = None
        for c in candidates:
            if c.exists():
                path = relpath(c)
                break
        items[key] = {
            "key": key,
            "stem": stem,
            "dir": rel,
            "lock_reason": pub.get("lock_reason"),
            "locked_version": pub.get("version"),
            "path": path,
            "published_json": relpath(f),
        }
    # 顶层散装未版本化单图（dataset.manifest.jsonl 一族）：legacy 资产也要可见
    img_exts = {".png", ".jpg", ".jpeg", ".webp"}
    ver_re = re.compile(r"\.v\d{3}$")
    for f in sorted(base.iterdir()):
        if not f.is_file() or f.suffix.lower() not in img_exts:
            continue
        stem = f.name[: -len(f.suffix)]
        if ver_re.search(stem) or ".strip" in stem or stem.startswith("_"):
            continue  # vNNN 版本文件归上面 published 项；strip 是派生缩略
        if stem in items:
            continue
        items[stem] = {
            "key": stem,
            "stem": stem,
            "dir": kind_dir_name,
            "lock_reason": None,
            "locked_version": None,
            "path": relpath(f),
            "published_json": None,
            "legacy": True,
        }
    # 场景资产挂 S0X 使用方（镜次面板互跳）
    if kind_dir_name == "scenes":
        usage = scene_asset_usage()
        for it in items.values():
            tok = it["key"].removeprefix("scenes/")
            it["used_by"] = usage.get(tok, [])
    return sorted(items.values(), key=lambda x: x["key"])


# ── 可换参考图资产目录（ref 选择器用）────────────────────────────
def list_ref_assets() -> list[dict]:
    """枚举所有可作 ref_images 的资产 → [{token, path, category, group, kind, stem, label, published}]。

    category: character / scene / prop。token 优先 `<base>@published`（铁律），无 published.json
    时退回可解析的裸路径。path 是缩略图可显示的 ROOT 相对图片路径。
    """
    out: list[dict] = []
    # 角色：base / expressions / costumes / poses
    chars_dir = ROOT / "characters"
    if chars_dir.is_dir():
        for cd in sorted(chars_dir.iterdir()):
            if not cd.is_dir() or cd.name.startswith("_"):
                continue
            for kind in ("base", "expressions", "costumes", "poses"):
                for it in _scan_kind_dir(cd, kind):
                    stem = it["stem"]
                    locked = it.get("locked_version")
                    path = None
                    for v in it["versions"]:
                        if v["version"] == locked:
                            path = v["path"]
                            break
                    if not path and it["versions"]:
                        path = it["versions"][-1]["path"]
                    has_pub = bool(it.get("published_path"))
                    if has_pub:
                        token = f"characters/{cd.name}/{kind}/{stem}@published"
                    elif path:
                        token = path
                    else:
                        continue
                    out.append({
                        "token": token, "path": path, "category": "character",
                        "group": cd.name, "kind": kind, "stem": stem,
                        "label": f"{cd.name} · {kind}/{stem}", "published": has_pub,
                    })
    # 场景 / 道具
    for category, kind_dir in (("scene", "scenes"), ("prop", "props")):
        for it in list_assets(kind_dir):
            pub_json = it.get("published_json")
            if pub_json:
                token = pub_json[: -len(".published.json")] + "@published"
            elif it.get("path"):
                token = it["path"]
            else:
                continue
            entry = {
                "token": token, "path": it.get("path"), "category": category,
                "group": it.get("dir") or kind_dir, "kind": kind_dir, "stem": it["stem"],
                "label": it["stem"], "published": bool(pub_json),
            }
            # 场景资产挂它被哪些 S0X 引用（供选择器的场景下拉过滤）
            if category == "scene":
                entry["scenes"] = sorted({u.get("scene_id") for u in (it.get("used_by") or [])
                                          if u.get("scene_id")})
            out.append(entry)
    # 分镜板（storyboard）：episodes/<EP>/04b_keyframes/<scene>/E01.MXX.storyboard*.published.json
    eps_root = ROOT / "episodes"
    if eps_root.is_dir():
        for pubf in sorted(eps_root.glob("*/04b_keyframes/**/*.storyboard*.published.json")):
            rp = pubf.relative_to(ROOT).parts  # episodes, <EP_dir>, 04b_keyframes, <S0X>, <file>
            if len(rp) < 5:
                continue
            ep_id = rp[1].split("_")[0]
            scene_id = rp[3]
            stem = pubf.name[: -len(".published.json")]
            token = relpath(pubf)[: -len(".published.json")] + "@published"
            out.append({
                "token": token, "path": resolve_ref_token(token), "category": "storyboard",
                "group": scene_id, "ep": ep_id, "scene": scene_id, "kind": "storyboard",
                "stem": stem, "label": f"{ep_id}·{scene_id} {stem}", "published": True,
            })
    return out


# ── 场景板 ↔ S0X 双向关联 ────────────────────────────────────────
_SCENE_TOKEN_RE = re.compile(
    r"scenes/([^\s()（）+,，;；、]+?)(?:\.v\d{3})?\.(?:png|jpg|jpeg|webp)"
)


def _resolve_scene_image(token: str) -> str | None:
    """scenes/<stem>（可能带不存在的裸 .png 或 .vNNN）→ 实际可显示文件相对路径。"""
    p = ROOT / "scenes" / token
    for cand in (p.with_suffix(".png"), p.with_suffix(".jpg"), p.with_suffix(".webp")):
        if cand.exists():
            return relpath(cand)
    pub = read_json(ROOT / "scenes" / f"{token}.published.json")
    if pub:
        c = ROOT / "scenes" / f"{token}.v{pub.get('version', 1):03d}.{pub.get('ext', 'png')}"
        if c.exists():
            return relpath(c)
    vers = sorted((ROOT / "scenes").glob(f"{token}.v[0-9][0-9][0-9].png"))
    return relpath(vers[-1]) if vers else None


def _scene_tokens(*texts) -> list[str]:
    """从 location_lock / scene_ref 等自由文本里抽 scenes/<stem> token（保序去重）。"""
    seen, out = set(), []
    for t in texts:
        if not isinstance(t, str):
            continue
        for m in _SCENE_TOKEN_RE.finditer(t):
            tok = m.group(1)
            if tok not in seen:
                seen.add(tok)
                out.append(tok)
    return out


def scene_asset_usage() -> dict[str, list[dict]]:
    """反向索引：场景资产 stem → [{ep, scene_id, scene_name, shot_count}]。"""
    def compute():
        usage: dict[str, list[dict]] = defaultdict(list)
        for sl in sorted(ROOT.glob("episodes/*/04_shot-list/S*.json")):
            ep_id = sl.parts[-3].split("_")[0]
            sd = read_json(sl) or {}
            sid = sd.get("scene_id") or sl.stem
            toks: dict[str, int] = {}
            for tok in _scene_tokens(sd.get("location_lock")):
                toks.setdefault(tok, 0)
            for s in sd.get("shots", []):
                for tok in _scene_tokens(s.get("scene_ref")):
                    toks[tok] = toks.get(tok, 0) + 1
            for tok, n in toks.items():
                usage[tok].append({
                    "ep": ep_id, "scene_id": sid,
                    "scene_name": sd.get("scene_name"), "shot_count": n,
                })
        return dict(usage)

    paths = list(ROOT.glob("episodes/*/04_shot-list/S*.json"))
    return _cached("scene_asset_usage", paths, compute)


# ── 场景大类 realm 聚合（dashboard『场景』视图：卡片→modal 全素材）────────
_SCENE_IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_SCENE_VER_RE = re.compile(r"\.v(\d{3})$")


def _scene_units() -> set[str]:
    """scenes/ 顶层的『场景单元』：子目录名 或 扁平 stem(去 .vNNN)。"""
    base = ROOT / "scenes"
    units: set[str] = set()
    if not base.exists():
        return units
    for f in base.iterdir():
        if f.name.startswith(".") or f.name.startswith("_"):
            continue
        if f.is_dir():
            units.add(f.name)
        elif f.suffix.lower() in _SCENE_IMG_EXTS:
            stem = _SCENE_VER_RE.sub("", f.stem)  # 02b_….v002 → 02b_…
            if stem.endswith(".strip"):
                continue
            units.add(stem)
    return units


def _scene_member_materials(member: str) -> dict | None:
    """单元 member(扁平 stem 或子目录名) → 该单元全部图素材。
       {key,label,cover,locked_version,materials:[{path,label,sub,version,published}]}。"""
    base = ROOT / "scenes"
    target = base / member
    materials: list[dict] = []
    locked_version = None

    if target.is_dir():
        # 子目录单元（如 27_王宫外阶）：rglob 全部图，排除 strip / _archive
        for f in sorted(target.rglob("*")):
            if not f.is_file() or f.suffix.lower() not in _SCENE_IMG_EXTS:
                continue
            rel = f.relative_to(target)
            relstr = str(rel).replace("\\", "/")
            if ".strip." in f.name.lower() or "_archive" in relstr.lower():
                continue
            sub = str(rel.parent).replace("\\", "/")
            mv = _SCENE_VER_RE.search(f.stem)
            materials.append({
                "path": relpath(f),
                "label": relstr,
                "sub": None if sub == "." else sub,
                "version": int(mv.group(1)) if mv else None,
                "published": False,
            })
        if not materials:
            return None
        cover = next((m["path"] for m in materials
                      if "establish" in m["label"].lower() or "wide" in m["label"].lower()),
                     materials[0]["path"])
    else:
        # 扁平单元：<member>.png / <member>.vNNN.<ext>（+ published.json 锁定版本）
        pub = read_json(base / f"{member}.published.json") or {}
        locked_version = pub.get("version")
        for f in sorted(base.glob(f"{member}.v[0-9][0-9][0-9].*")):
            if f.suffix.lower() not in _SCENE_IMG_EXTS:
                continue
            mv = _SCENE_VER_RE.search(f.stem)
            ver = int(mv.group(1)) if mv else None
            materials.append({
                "path": relpath(f),
                "label": f"v{ver:03d}" if ver else f.name,
                "sub": None, "version": ver,
                "published": ver is not None and ver == locked_version,
            })
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            c = base / f"{member}{ext}"
            if c.exists():
                materials.append({
                    "path": relpath(c), "label": member, "sub": None,
                    "version": None, "published": locked_version is None,
                })
                break
        if not materials:
            return None
        cover = next((m["path"] for m in materials if m["published"]), materials[-1]["path"])

    return {
        "key": member, "label": member, "cover": cover,
        "locked_version": locked_version, "materials": materials,
    }


def list_scene_realms() -> list[dict]:
    """场景资产按 scenes/realms.json 的 realm 大类聚合。未配置单元 → 『未归类』。"""
    base = ROOT / "scenes"
    if not base.exists():
        return []
    cfg = read_json(base / "realms.json") or {}
    usage = scene_asset_usage()

    def member_usage(member: str) -> list[dict]:
        out, seen = [], set()
        for tok, lst in usage.items():
            if tok == member or tok.startswith(member + "/"):
                for u in lst:
                    k = (u.get("ep"), u.get("scene_id"))
                    if k not in seen:
                        seen.add(k)
                        out.append(u)
        return out

    def build(members_in: list[str]) -> list[dict]:
        members = []
        for mname in members_in:
            mm = _scene_member_materials(mname)
            if not mm:
                continue
            mm["used_by"] = member_usage(mname)
            members.append(mm)
        return members

    all_units = _scene_units()
    claimed: set[str] = set()
    realms_out = []
    for rd in cfg.get("realms", []):
        members_in = list(rd.get("members", []))
        d = rd.get("dir")
        # 规定目录已落地的子目录单元自动并入（不必登 members）
        if d and d not in members_in and (base / d).is_dir():
            members_in.append(d)
        claimed.update(members_in)
        members = build(members_in)
        if not members:
            continue
        realms_out.append({
            "slug": rd.get("slug") or rd.get("name"),
            "name": rd.get("name") or rd.get("slug"),
            "order": rd.get("order", 999),
            "dir": d,
            "cover": members[0]["cover"],
            "member_count": len(members),
            "material_count": sum(len(m["materials"]) for m in members),
            "members": members,
        })

    leftover = sorted(u for u in all_units if u not in claimed)
    members = build(leftover)
    if members:
        realms_out.append({
            "slug": "__unsorted", "name": "未归类", "order": 9999, "dir": None,
            "cover": members[0]["cover"],
            "member_count": len(members),
            "material_count": sum(len(m["materials"]) for m in members),
            "members": members,
        })

    realms_out.sort(key=lambda r: (r["order"], r["name"]))
    return realms_out


# ── Shots / Takes / First-frames ─────────────────────────────────
def list_episode_shots(ep: str) -> dict:
    now = time.monotonic()
    hit = _SHOTS_CACHE.get(ep)
    if hit and hit[0] > now:
        return hit[1]
    edir = episode_dir(ep)
    sl_dir = edir / "04_shot-list"
    shot_list = read_json(sl_dir / "_meta.json") or {}
    shots = []
    scenes = []  # 有序场景清单（chip 导航用）
    # 场景级分镜总板：04b_keyframes/<scene>/grid-*.png（多格 grid，含 S01 旧无版本号文件）
    # + 单镜分镜板（E01.MXX.storyboard*.vNNN.png，每 slug 取最新版）也并进场景板，dashboard 场景视图直接可审
    ff_root = edir / "04b_keyframes"
    grids_by_scene: dict[str, list[dict]] = defaultdict(list)
    if ff_root.exists():
        sb_scene_re = re.compile(rf"^{ep}\.(M\d+[a-z]?)\.storyboard(-[\w\-]+)?\.v(\d{{3}})\.png$")
        for d in sorted(ff_root.iterdir()):
            if d.is_dir():
                for f in sorted(d.glob("grid-*.png")):
                    grids_by_scene[d.name].append(
                        {"stem": f"{d.name} 分镜板 · {f.stem}", "path": relpath(f)})
                sb_latest_scene: dict[tuple, tuple] = {}
                for f in d.glob(f"{ep}.*.storyboard*.png"):
                    m = sb_scene_re.match(f.name)
                    if not m:
                        continue
                    key = (m.group(1), m.group(2) or "")
                    ver = int(m.group(3))
                    if key not in sb_latest_scene or ver > sb_latest_scene[key][0]:
                        sb_latest_scene[key] = (ver, f)
                for (sid, slug), (ver, f) in sorted(sb_latest_scene.items()):
                    grids_by_scene[d.name].append(
                        {"stem": f"{sid}{slug} 分镜板 v{ver:03d}", "path": relpath(f)})
    for sid in shot_list.get("scene_order", []):
        sd = read_json(sl_dir / f"{sid}.json") or {}
        scene_shots = sd.get("shots", [])
        board_toks = _scene_tokens(
            sd.get("location_lock"), *[s.get("scene_ref") for s in scene_shots]
        )
        boards = []
        for tok in board_toks:
            p = _resolve_scene_image(tok)
            if p:
                boards.append({"stem": tok, "path": p})
        boards.extend(grids_by_scene.get(sid, []))
        scenes.append({
            "id": sid,
            "name": sd.get("scene_name"),
            "time_of_day": sd.get("time_of_day"),
            "count": len(scene_shots),
            "boards": boards,
        })
        for s in scene_shots:
            s.setdefault("_scene_id", sid)
            shots.append(s)
    raw_root = edir / "raw"
    ff_root = edir / "04b_keyframes"
    prompts_root = edir / ".prompts"

    # 索引 raw/ takes 和 strip（递归扫 raw/<scene>/）
    takes_by_shot: dict[str, list[dict]] = defaultdict(list)
    selected_by_shot: dict[str, dict] = {}
    if raw_root.exists():
        take_re = re.compile(rf"^{ep}\.(M\d+[a-z]?)\.t(\d{{3}})\.mp4$")
        for f in raw_root.glob("**/*.mp4"):
            m = take_re.match(f.name)
            if m:
                sid, tn = m.group(1), int(m.group(2))
                strip = f.parent / f"{ep}.{sid}.t{tn:03d}.strip.jpg"
                takes_by_shot[sid].append({
                    "shot_id": sid,
                    "take": tn,
                    "video": relpath(f),
                    "strip": relpath(strip) if strip.exists() else None,
                })
        for f in raw_root.glob(f"**/{ep}.*.selected.json"):
            m = re.match(rf"^{ep}\.(M\d+[a-z]?)\.selected\.json$", f.name)
            if m:
                selected_by_shot[m.group(1)] = read_json(f) or {}

    # first-frame published (扫 04b_keyframes/<scene>/ 递归)
    ff_by_shot: dict[str, dict] = {}
    if ff_root.exists():
        for f in ff_root.glob(f"**/{ep}.*.first-frame.published.json"):
            m = re.match(rf"^{ep}\.(M\d+[a-z]?)\.first-frame\.published\.json$", f.name)
            if not m:
                continue
            sid = m.group(1)
            pub = read_json(f) or {}
            ver = pub.get("version", 1)
            img = f.parent / f"{ep}.{sid}.first-frame.v{ver:03d}.png"
            ff_by_shot[sid] = {
                "version": ver,
                "path": relpath(img) if img.exists() else None,
                "lock_reason": pub.get("lock_reason"),
            }

    # 单镜分镜板：04b_keyframes/<scene>/E01.MXX.storyboard[-slug].vNNN.png（每 slug 取最新版）
    sb_by_shot: dict[str, list[dict]] = defaultdict(list)
    if ff_root.exists():
        sb_re = re.compile(rf"^{ep}\.(M\d+[a-z]?)\.storyboard(-[\w\-]+)?\.v(\d{{3}})\.png$")
        sb_latest: dict[tuple, tuple] = {}
        for f in ff_root.glob(f"**/{ep}.*.storyboard*.png"):
            m = sb_re.match(f.name)
            if not m:
                continue
            key = (m.group(1), m.group(2) or "")
            ver = int(m.group(3))
            if key not in sb_latest or ver > sb_latest[key][0]:
                sb_latest[key] = (ver, f)
        for (sid, _slug), (ver, f) in sorted(sb_latest.items()):
            sb_by_shot[sid].append({"name": f.name, "version": ver, "path": relpath(f)})

    # prompts（递归扫 .prompts/<scene>/）
    prompts_by_shot: dict[str, str] = {}
    if prompts_root.exists():
        for f in prompts_root.glob("**/M*.json"):
            m = re.match(r"^(M\d+[a-z]?)\.json$", f.name)
            if m:
                prompts_by_shot[m.group(1)] = relpath(f)

    # 配音 / DX 音频：audio/<scene>/<ep>.<shot>.<kind>.{mp3,wav,m4a,opus}
    audio_root = edir / "audio"
    audio_by_shot: dict[str, list[dict]] = defaultdict(list)
    if audio_root.exists():
        aud_re = re.compile(rf"^{ep}\.(M\d+[a-z]?)\.([\w\-]+)\.(mp3|wav|m4a|opus)$")
        for f in sorted(audio_root.glob("**/*")):
            if f.is_file():
                m = aud_re.match(f.name)
                if m:
                    audio_by_shot[m.group(1)].append({
                        "kind": m.group(2), "path": relpath(f),
                    })

    # runs.jsonl
    runs = read_jsonl(edir / "runs.jsonl")
    cost_by_shot: dict[str, float] = defaultdict(float)
    for r in runs:
        sid = r.get("shot")
        c = r.get("cost_cny")
        if sid and isinstance(c, (int, float)):
            cost_by_shot[sid] += c

    # 合并
    out_shots = []
    for s in shots:
        if not isinstance(s, dict):
            continue
        sid = s.get("id")
        if not sid:
            continue
        takes = sorted(takes_by_shot.get(sid, []), key=lambda t: t["take"])
        sel = selected_by_shot.get(sid)
        ff = ff_by_shot.get(sid)
        prompt_rel = prompts_by_shot.get(sid)
        pdata = read_json(ROOT / prompt_rel) if prompt_rel else None  # 每镜 prompt JSON 只读一次
        out_shots.append({
            "id": sid,
            "scene_id": s.get("_scene_id"),
            "scene": s.get("scene"),
            "time_of_day": s.get("time_of_day"),
            "duration_sec": s.get("duration_sec"),
            "raw_take_duration_sec": s.get("raw_take_duration_sec"),
            "shot_size": s.get("shot_size"),
            "movement": s.get("movement"),
            "characters": s.get("characters", []),
            "props": s.get("props", []),
            "dialogue": s.get("dialogue", ""),
            "vo": s.get("vo", ""),
            "action": s.get("action", ""),
            "composition": s.get("composition", ""),
            "notes_to_dp": s.get("notes_to_dp", ""),
            "prompt": prompt_rel,
            "refs": shot_refs_from_prompt(prompt_rel, pdata),
            "voice_ref": shot_voice_ref_from_prompt(prompt_rel, pdata),
            "storyboards": sb_by_shot.get(sid, []),
            "first_frame": ff,
            "takes": takes,
            "audio": audio_by_shot.get(sid, []),
            "selected": sel,
            "cost_cny": round(cost_by_shot.get(sid, 0), 2),
            "state": _shot_state(takes, sel, ff, prompts_by_shot.get(sid)),
        })
    result = {
        "ep": ep,
        "title": shot_list.get("title"),
        "version": shot_list.get("version"),
        "target_duration_sec": shot_list.get("target_duration_sec"),
        "total_duration_sec": shot_list.get("total_duration_sec"),
        "scenes": scenes,
        "shots": out_shots,
    }
    _SHOTS_CACHE[ep] = (now + _SHOTS_TTL, result)
    return result


def _shot_state(takes: list, sel: dict | None, ff: dict | None, prompt: str | None) -> str:
    """简化状态：missing-prompt / has-prompt / has-firstframe / has-take / selected / cut."""
    # cut 状态需读 cuts/ 留待后续；先按 select 判
    if sel:
        return "selected"
    if takes:
        return "has-take"
    if ff:
        return "has-firstframe"
    if prompt:
        return "has-prompt"
    return "missing-prompt"


def get_episode(ep: str) -> dict:
    edir = episode_dir(ep)
    data = dict(list_episode_shots(ep))  # 浅拷贝：下面要加文档字段，别污染共享的 shots 缓存
    # 加文档
    for key, fname in [
        ("script", "03_完整剧本.md"),
        ("outline", "03c_分场大纲.md"),
        ("beat_sheet", "02_beat-sheet.md"),
        ("audio_script", "06_audio-script.md"),
        ("shotlist_md", "04a_分镜头脚本.md"),
        ("characters_md", "03a_角色画像.md"),
    ]:
        f = edir / fname
        if f.exists():
            data[key] = f.read_text(encoding="utf-8")
    # 宣传物料：episodes/<EP>/promo/ 下的海报 / 群星图 / 字卡等
    data["promo"] = list_promo(edir)
    return data


def list_promo(edir: Path) -> list[dict]:
    """扫 episodes/<EP>/promo/ 下的图片，返回 [{name, path}]（path 相对 ROOT，供 /media 用）。"""
    pdir = edir / "promo"
    if not pdir.is_dir():
        return []
    exts = {".png", ".jpg", ".jpeg", ".webp"}
    items = [
        {"name": f.stem, "path": relpath(f)}
        for f in sorted(pdir.iterdir())
        if f.is_file() and f.suffix.lower() in exts
    ]
    return items


_PKG_IMG = {".png", ".jpg", ".jpeg", ".webp"}
_PKG_VID = {".mp4", ".webm", ".mov"}
_PKG_AUD = {".mp3", ".wav", ".m4a", ".ogg"}


def _packaging_category(rel_parts: tuple, stem: str, kind: str) -> tuple[str, str]:
    """按路径/文件名归类，返回 (category, subcategory)。"""
    subdir = rel_parts[0] if len(rel_parts) > 1 else None  # 顶层文件 subdir=None
    low = stem.lower()
    if subdir == "logos":                                  # logos/<style>/<file>
        style = rel_parts[1] if len(rel_parts) > 2 else ""
        return "地标Logo", style.replace("_", " ")
    if subdir == "字卡":                                    # 字卡/原图网格/* 或 字卡/<变体>/<切片>
        sub = rel_parts[1] if len(rel_parts) > 2 else ""
        return "字卡", sub.replace("_", " ")
    if stem.startswith("片头_"):                            # 片头主创字幕条（即便落在 片尾/ 目录）
        return "片头·开场", ""
    if subdir == "片尾":
        return "片尾", ""
    if kind == "audio":
        # 配乐子类（series/packaging 母带平铺太多）：主题动机 motif / 场景氛围床 /
        # 片头·片尾·主题曲 / 音效素材。按文件名前缀归组，前端 subBar 二级筛选。
        if low.startswith(("sfx_", "ax_")):
            return "配乐", "音效素材"
        if "motif" in low:
            return "配乐", "主题动机"
        if stem.startswith(("MX_片头", "MX_片尾", "MX_开场",
                            "SUNO_片头", "主题曲", "开场主题曲")):
            return "配乐", "片头·片尾·主题"
        return "配乐", "场景氛围床"
    if low.startswith("title-main"):
        return "片名", ""
    if stem.startswith("开场混剪") or stem.startswith("片头") or stem.startswith("主题曲") or "字卡" in stem:
        return "片头·开场", ""
    return "其他", ""


_MUSIC_PREFIXES = ("MX", "SUNO", "SFX", "AX")


def _music_cue_variant(stem: str) -> tuple[str, str]:
    """把配乐母带文件名拆成 (cue, variant)。同一 cue 的 A/B / 窗口Ns / 全曲 /
    西游风·EXTEND续写 等变体共用一张卡，variant 是卡内每条的人读标签。
      MX_四天王天_西游风_A_45s → (四天王天, 西游风 · A · 45s)
      SUNO_片头候选A_全曲_4m21s → (片头候选, A · 全曲 · 4m21s)
      开场主题曲_古印度梵唱      → (开场主题曲, 古印度梵唱)"""
    parts = stem.split("_")
    if parts and parts[0] in _MUSIC_PREFIXES:          # 去通道前缀
        parts = parts[1:]
    if not parts:
        return stem, "母带"
    cue, rest = parts[0], parts[1:]
    m = re.match(r"^(.{2,}?)([A-Z])$", cue)            # 剥粘在 cue 尾的 take 字母（候选A/候选B）
    if m:
        cue, rest = m.group(1), [m.group(2), *rest]
    return cue, " · ".join(rest) if rest else "母带"


# 跨集复用的配乐 cue（中文名，对齐 series/packaging 母带命名）——只有这些进「系列包装→配乐」；
# E01 专属场景床/源乐 cue 只在声音 tab 显示（用户 2026-06-17：系列包装=跨集复用，动机 motif 算系列）。
_SERIES_MUSIC_CUES = {
    "片头主题", "片尾曲", "片头候选", "主题曲", "开场主题曲", "开场混剪主题",
    "业果motif", "信愿motif", "无常motif", "说法motif", "轮回motif",
}


# cue slug（拼音/英文）→ 中文显示名（对齐 packaging 母带名；E01 cue 全集，新增 cue 落这）。
_MX_CUE_CN = {
    "bodhi-theme-intro": "片头主题", "bodhi-theme-outro": "片尾曲",
    "kaichang-montage": "开场混剪主题", "kaichang-guyindu": "开场古印度",
    "kaichang-guyindu-fanchang": "开场古印度梵唱",
    "guyindu-bed": "古印度床", "tension-bed": "紧张床",
    "tianjie-realm": "天界通用", "tianjie-arrival": "四天王天", "tianjie-xiyou": "四天王天·西游风",
    "daolitian-realm": "忉利天", "yechadian-bed": "夜叉殿", "gongnv-pool-play": "宫女嬉戏",
    "yegubushuang-motif": "业果motif", "xinyuan-motif": "信愿motif", "wuchang-motif": "无常motif",
    "shuofa-motif": "说法motif", "lunhui-motif": "轮回motif",
}


def _music_cn_label(slug: str, versions: list[dict]) -> str:
    """声音 tab 卡片中文名：slug 是拼音/英文不好读。优先查映射表，未知 cue 再从该 cue 登记的
    packaging 母带路径反推（manifest note 里的 series/packaging/MX_<中文>_…），最后兜底 slug。"""
    if slug in _MX_CUE_CN:
        return _MX_CUE_CN[slug]
    for v in versions:                                # versions 已按版本降序，优先取最新带全片的
        fp = v.get("full_path")
        if fp:
            return _music_cue_variant(Path(fp).stem)[0]
    return slug


def list_packaging() -> list[dict]:
    """递归扫 series/packaging/（片名 / 片头 / 片尾 / 配乐 / 地标Logo 等跨集复用母版）。
    图片/视频每文件一项；配乐按 cue 合并——同一 cue 的全部 A/B·窗口·全曲 变体收进
    一项的 variants[]，前端出一张卡 + modal（参照声音 tab）。跳过任意以 . 或 _ 开头的
    目录/文件（.grids / .prompts / _archive / _suno / _透明 / _contact_sheet 都不进）。"""
    pdir = ROOT / "series" / "packaging"
    if not pdir.is_dir():
        return []
    media: list[dict] = []
    music: dict[str, dict] = {}                        # cue -> 合并项
    for f in sorted(pdir.rglob("*")):
        if not f.is_file():
            continue
        rel_parts = f.relative_to(pdir).parts
        if any(p.startswith((".", "_", "原图")) for p in rel_parts):  # 隐藏/派生/黑底原图目录
            continue
        ext = f.suffix.lower()
        kind = ("image" if ext in _PKG_IMG else "video" if ext in _PKG_VID
                else "audio" if ext in _PKG_AUD else None)
        if not kind:
            continue
        cat, sub = _packaging_category(rel_parts, f.stem, kind)
        if kind == "audio":
            cue, variant = _music_cue_variant(f.stem)
            if cue not in _SERIES_MUSIC_CUES:          # E01 专属场景 cue 不进系列包装，只在声音 tab
                continue
            grp = music.get(cue)
            if grp is None:
                grp = music[cue] = {"name": cue, "kind": "audio", "category": cat,
                                    "subcategory": sub, "cue": cue, "variants": []}
            grp["variants"].append({"name": f.stem, "path": relpath(f),
                                    "variant": variant, "full": "全曲" in f.stem})
        else:
            media.append({"name": f.stem, "path": relpath(f), "kind": kind,
                          "category": cat, "subcategory": sub})
    # 配乐卡：变体排序（窗口在前/全曲在后）+ 代表条（卡上快听）
    for it in music.values():
        it["variants"].sort(key=lambda v: (v["full"], v["name"]))
        rep = next((v for v in it["variants"] if not v["full"]), it["variants"][0])
        it["path"], it["variant"] = rep["path"], rep["variant"]
        it["variant_count"] = len(it["variants"])
    out = media + list(music.values())
    # 按分类固定序 + 名字排，前端再筛
    order = {c: i for i, c in enumerate(
        ["片名", "片头·开场", "片尾", "配乐", "地标Logo", "字卡", "其他"])}
    out.sort(key=lambda it: (order.get(it["category"], 99), it["subcategory"], it["name"]))
    return out


# ── Budget ────────────────────────────────────────────────────────
def get_budget(ep: str | None = None) -> dict:
    """聚合 runs.jsonl + manual.jsonl（按文件 mtime 缓存，写后自动失效——
    这些都是顶层文件，mtime 可靠冒泡，无脏读风险）。"""
    eps_root = ROOT / "episodes"
    paths = (list(eps_root.glob("*/runs.jsonl")) + list(eps_root.glob("*/manual.jsonl"))
             + [ROOT / "series/episodes.json"])
    return _cached(f"budget:{ep or '*'}", paths, lambda: _compute_budget(ep))


def _compute_budget(ep: str | None = None) -> dict:
    by_stage: dict[str, float] = defaultdict(float)
    by_episode: dict[str, float] = defaultdict(float)
    by_day: dict[str, float] = defaultdict(float)
    top_shots: dict[str, float] = defaultdict(float)
    total = 0.0
    # 扫所有 episode runs
    for edir in (ROOT / "episodes").iterdir() if (ROOT / "episodes").exists() else []:
        if not edir.is_dir():
            continue
        ep_id = edir.name.split("_", 1)[0]
        if ep and ep_id != ep:
            continue
        for r in read_jsonl(edir / "runs.jsonl"):
            c = r.get("cost_cny")
            if not isinstance(c, (int, float)):
                continue
            stage = r.get("stage") or "unknown"
            ts = r.get("ts") or ""
            day = ts[:10] if len(ts) >= 10 else "unknown"
            by_stage[stage] += c
            by_episode[ep_id] += c
            by_day[day] += c
            total += c
            sid = r.get("shot")
            if sid:
                top_shots[f"{ep_id}.{sid}"] += c
        for r in read_jsonl(edir / "manual.jsonl"):
            c = r.get("cost_cny")
            if not isinstance(c, (int, float)):
                continue
            stage = r.get("stage") or "manual"
            ts = r.get("ts") or ""
            day = ts[:10] if len(ts) >= 10 else "unknown"
            by_stage[stage] += c
            by_episode[ep_id] += c
            by_day[day] += c
            total += c
    # series-level budgets
    episodes = read_json(ROOT / "series/episodes.json") or []
    ep_budgets = {e["id"]: e.get("budget_cap_cny") for e in episodes}
    return {
        "total_cny": round(total, 2),
        "by_stage": [{"stage": k, "cost": round(v, 2)} for k, v in sorted(by_stage.items(), key=lambda x: -x[1])],
        "by_episode": [{"ep": k, "cost": round(v, 2), "cap": ep_budgets.get(k)} for k, v in sorted(by_episode.items())],
        "by_day": [{"day": k, "cost": round(v, 2)} for k, v in sorted(by_day.items())],
        "top_shots": [{"shot": k, "cost": round(v, 2)} for k, v in sorted(top_shots.items(), key=lambda x: -x[1])[:15]],
    }


# ── Runs ──────────────────────────────────────────────────────────
def list_runs(ep: str | None = None, stage: str | None = None, shot: str | None = None,
              limit: int = 100, offset: int = 0) -> dict:
    all_runs = []
    for edir in (ROOT / "episodes").iterdir() if (ROOT / "episodes").exists() else []:
        if not edir.is_dir():
            continue
        ep_id = edir.name.split("_", 1)[0]
        if ep and ep_id != ep:
            continue
        for r in read_jsonl(edir / "runs.jsonl"):
            if stage and r.get("stage") != stage:
                continue
            if shot and r.get("shot") != shot:
                continue
            all_runs.append(r)
    # 倒序时间
    all_runs.sort(key=lambda r: r.get("ts") or "", reverse=True)
    total = len(all_runs)
    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "items": all_runs[offset:offset + limit],
    }


# ── Lint ──────────────────────────────────────────────────────────
def get_lint(ep: str) -> dict:
    """调 bodhi lint 输出文本解析（无 --json 选项就 grep WARN/ERROR/OK）。"""
    try:
        result = subprocess.run(
            ["python3", str(ROOT / "scripts/bodhi"), "lint", ep],
            capture_output=True, text=True, timeout=30, cwd=str(ROOT),
        )
        text = result.stdout + result.stderr
        return {
            "exit": result.returncode,
            "raw": text,
            "ok": "OK" in text and "WARN" not in text and "ERROR" not in text,
            "warnings": [l for l in text.splitlines() if l.startswith("WARN")],
            "errors": [l for l in text.splitlines() if l.startswith("ERROR")],
        }
    except Exception as e:
        return {"exit": -1, "error": str(e), "raw": "", "warnings": [], "errors": []}


# ── Dashboard summary ────────────────────────────────────────────
# ── Continuity（按 scene 一致性 lock） ────────────────────────
def get_continuity(ep: str) -> dict:
    edir = episode_dir(ep)
    raw = read_json(edir / "continuity.json") or {}
    return raw


# ── State events 活动时间线 ───────────────────────────────────
def list_events(ep: str | None = None, limit: int = 200) -> dict:
    events: list[dict] = []
    # series-level events
    for r in read_jsonl(ROOT / "series/state-events.jsonl"):
        events.append({**r, "_source": "series"})
    # episode-level events
    for edir in (ROOT / "episodes").iterdir() if (ROOT / "episodes").exists() else []:
        if not edir.is_dir():
            continue
        ep_id = edir.name.split("_", 1)[0]
        if ep and ep_id != ep:
            continue
        for r in read_jsonl(edir / "state-events.jsonl"):
            events.append({**r, "_source": ep_id})
    events.sort(key=lambda e: e.get("ts") or "", reverse=True)
    return {"total": len(events), "items": events[:limit]}


# ── Character cross-shot usage ────────────────────────────────
def character_usage(name: str) -> dict:
    """扫所有 episode runs.jsonl，找 input_refs 包含 characters/<name>/* 的 run。

    返回 {asset_path: [{ep, shot, ts}...]}。
    """
    prefix = f"characters/{name}/"
    by_asset: dict[str, list[dict]] = defaultdict(list)
    by_shot_total: dict[str, set] = defaultdict(set)  # shot → set(asset_paths)
    for edir in (ROOT / "episodes").iterdir() if (ROOT / "episodes").exists() else []:
        if not edir.is_dir():
            continue
        ep_id = edir.name.split("_", 1)[0]
        for r in read_jsonl(edir / "runs.jsonl"):
            refs = r.get("input_refs") or []
            for ref in refs:
                p = ref.get("path") if isinstance(ref, dict) else (ref if isinstance(ref, str) else None)
                if not p or not p.startswith(prefix):
                    continue
                shot = r.get("shot")
                ts = r.get("ts")
                stage = r.get("stage")
                tool = r.get("tool")
                by_asset[p].append({
                    "ep": ep_id, "shot": shot, "ts": ts,
                    "stage": stage, "tool": tool,
                })
                if shot:
                    by_shot_total[f"{ep_id}.{shot}"].add(p)
    # 排序：每 asset 内 ts 升序
    by_asset_sorted = {}
    for k in sorted(by_asset):
        by_asset_sorted[k] = sorted(by_asset[k], key=lambda x: x.get("ts") or "")
    return {
        "character": name,
        "by_asset": by_asset_sorted,
        "shots_using_character": sorted(by_shot_total.keys()),
    }


# ── Global search ────────────────────────────────────────────
def search(q: str, limit: int = 50) -> dict:
    """跨 shots/characters/scenes/props 模糊搜索。"""
    if not q or len(q) < 1:
        return {"shots": [], "characters": [], "scenes": [], "props": []}
    qlow = q.lower()
    results = {"shots": [], "characters": [], "scenes": [], "props": []}
    # Shots：扫各集 shot-list
    for edir in (ROOT / "episodes").iterdir() if (ROOT / "episodes").exists() else []:
        if not edir.is_dir():
            continue
        ep_id = edir.name.split("_", 1)[0]
        sl_dir = edir / "04_shot-list"
        meta = read_json(sl_dir / "_meta.json") or {}
        for sid_scene in meta.get("scene_order", []):
            sd = read_json(sl_dir / f"{sid_scene}.json") or {}
            for s in sd.get("shots", []):
                if not isinstance(s, dict):
                    continue
                blob = json.dumps(s, ensure_ascii=False).lower()
                if qlow in blob:
                    results["shots"].append({
                        "ep": ep_id,
                        "id": s.get("id"),
                        "scene": s.get("scene"),
                        "dialogue": s.get("dialogue") or "",
                        "action": (s.get("action") or "")[:80],
                    })
                if len(results["shots"]) >= limit:
                    break
    # Characters
    for c in list_characters():
        if qlow in (c.get("name") or "").lower() or qlow in (c.get("summary") or "").lower():
            results["characters"].append({"name": c["name"], "cover": c.get("cover"), "summary": c.get("summary")})
    # Scenes
    for it in list_assets("scenes"):
        if qlow in (it.get("stem") or "").lower() or qlow in (it.get("lock_reason") or "").lower():
            results["scenes"].append({"stem": it["stem"], "path": it.get("path"), "lock_reason": it.get("lock_reason")})
    # Props
    for it in list_assets("props"):
        if qlow in (it.get("stem") or "").lower() or qlow in (it.get("lock_reason") or "").lower():
            results["props"].append({"stem": it["stem"], "path": it.get("path"), "lock_reason": it.get("lock_reason")})
    return results


def get_dashboard() -> dict:
    series = get_series()
    eps = series["episodes"]
    # 当前活跃 ep = 第一个非 plan/published
    active = None
    for e in eps:
        if e.get("status") not in ("plan", "published"):
            active = e
            break
    active_id = active["id"] if active else (eps[0]["id"] if eps else None)
    # 进度统计
    progress = {}
    if active_id:
        shots = list_episode_shots(active_id)["shots"]
        progress = {
            "total": len(shots),
            "missing_prompt": sum(1 for s in shots if s["state"] == "missing-prompt"),
            "has_prompt": sum(1 for s in shots if s["state"] == "has-prompt"),
            "has_firstframe": sum(1 for s in shots if s["state"] == "has-firstframe"),
            "has_take": sum(1 for s in shots if s["state"] == "has-take"),
            "selected": sum(1 for s in shots if s["state"] == "selected"),
        }
    budget = get_budget()
    # 最近 events（series + active ep）
    recent_events = list_events(ep=active_id, limit=8)
    # 最近 14 天 cost sparkline
    recent_14 = budget["by_day"][-14:] if budget["by_day"] else []
    return {
        "series": {
            "title": series["title"],
            "logline": series["logline"],
        },
        "episodes": eps,
        "active_episode": active_id,
        "active_progress": progress,
        "budget_total": budget["total_cny"],
        "by_stage": budget["by_stage"],
        "recent_days": budget["by_day"][-7:],
        "sparkline_14d": recent_14,
        "recent_events": recent_events["items"],
    }
