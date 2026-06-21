"""libtv 通道适配器 — 把 .prompts/<scene>/<shot>.json 渲染成 libtv mixed2video draft 节点。

BODHI 多通道视频层的 libtv 适配器。三个动作（都不扣积分，--run 永远由用户手动）：

  build   解析 ref（@published→文件）→ 缺的自动 upload 并写回 ref_node_ids
          → 删旧同名 video 节点 → node create（一次性设全 -s + 逐 --left
          + mixedListOrder/imageListOrder 钉死）→ 校验三序 + online==local。
          永不 --run（draft = 0 积分；扣费动作归用户）。
  pull    用户手动跑完后：libtv download → mv 成 raw/<scene>/E01.<shot>.tNNN.mp4
          → 5 帧 strip → 写 runs.jsonl（带 cost），视频回版本树。
  verify  独立校验 online 节点 == 本地 JSON（三序 + prompt + 参数），0 积分。

设计原则：helper 是 JSON 声明的**忠实渲染器** + 机械步骤自动化，不擅自改生成行为。
ref token 在 libtv mixed2video 下存储为 `{{Mixed N}}`；本地可写 {{Image/Portrait/Mixed N}}，
校验时按 N 归一化比较（lenient on token name, strict on N + 文本 + 三序）。

依赖：libtv CLI（默认 ~/.libtv/libtv，需自行登录）；项目 UUID 取
episodes/<EP>/libtv/<scene_lc>_canvas/.libtv/project.json（或 JSON 里 libtv_project 覆盖）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bodhi_lib as B  # noqa: E402

LIBTV = os.path.expanduser("~/.libtv/libtv")
ROOT = B.ROOT

UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
# 任意 ref 占位符：CLI 大括号形式 {{Mixed/Portrait/Image/Video N}}
# 或画布 @提及形式 @Image N / @图片N。两组捕获 N。
TOKEN_RE = re.compile(
    r"\{\{\s*(?:Mixed|Portrait|Image|Video)\s*(\d+)\s*\}\}"
    r"|@\s*(?:Image|Portrait|Mixed|图片|图)\s*(\d+)"
)
# 检测占位符"形式名"（Mixed/Portrait/Image/Video/图片）——给 verify 报 INFO 用
_TOKFORM_RE = re.compile(
    r"\{\{\s*(Mixed|Portrait|Image|Video)\s*\d+\s*\}\}"
    r"|@\s*(Image|Portrait|Mixed|图片|图)\s*\d+"
)
# 镜头 prompt 路径：episodes/<EP>_*/.prompts/<scene>/<shot>.json
SHOT_PATH_RE = re.compile(
    r"^episodes/(?P<ep>E\d{2}[a-z]?)_[^/]*/\.prompts/"
    r"(?P<scene>S[\w]+)/(?P<shot>M[\w]+)\.json$"
)


# ── 工具 ─────────────────────────────────────────────────────────────

def _run(cmd: list[str], timeout: int = 300) -> tuple[int, str, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except FileNotFoundError as e:
        return 127, "", str(e)
    except subprocess.TimeoutExpired as e:
        return 124, e.stdout or "", f"timeout after {timeout}s"


def _norm_tokens(s: str | None) -> str:
    """把任意 ref 占位符按 N 归一化成 {{refN}}，供 local/online 文本比对（忽略形式名）。"""
    return TOKEN_RE.sub(lambda m: f"{{{{ref{m.group(1) or m.group(2)}}}}}", s or "").strip()


def _to_libtv_tokens(s: str | None) -> str:
    """发给 libtv 前把任意 ref 占位符统一改写成 {{Image N}}（CLI 绑定形式）。

    M28 实证 {{Image N}} 正确绑定；@Image N / @图片N（画布 @提及形式）经 CLI --prompt
    可能不绑 ref → 一律规整成 {{Image N}}，规避静默失败。
    """
    return TOKEN_RE.sub(lambda m: f"{{{{Image {m.group(1) or m.group(2)}}}}}", s or "")


def _tok_forms(s: str | None) -> set[str]:
    return {(m.group(1) or m.group(2)) for m in _TOKFORM_RE.finditer(s or "")}


def _uuid_of(val: str | None) -> str | None:
    m = UUID_RE.search(val or "")
    return m.group(0) if m else None


def _infer(prompt_ref) -> tuple[str, str, str]:
    rel = B.relpath(prompt_ref)
    m = SHOT_PATH_RE.match(rel)
    if not m:
        raise ValueError(f"不是镜头 prompt 路径（应为 episodes/<EP>_*/.prompts/<scene>/<shot>.json）：{rel}")
    return m["ep"], m["shot"], m["scene"]


def _load_shot(prompt_ref) -> dict:
    return json.loads(Path(prompt_ref).read_text(encoding="utf-8"))


def _save_shot(prompt_ref, shot: dict) -> None:
    Path(prompt_ref).write_text(
        json.dumps(shot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _project_uuid(ep: str, scene: str, shot: dict) -> str:
    if shot.get("libtv_project"):
        return shot["libtv_project"]
    pj = B.episode_dir(ep) / "libtv" / f"{scene.lower()}_canvas" / ".libtv" / "project.json"
    if pj.exists():
        return json.loads(pj.read_text(encoding="utf-8"))["projectUuid"]
    raise RuntimeError(
        f"无法解析 libtv 项目 UUID：{pj} 不存在，且 JSON 无 libtv_project 字段"
    )


def _resolve_ref_file(ref: str) -> Path:
    if ref.endswith("@published"):
        p, _v, _n, _e = B.resolve_published(ROOT / ref[: -len("@published")])
        return p
    p = ref if os.path.isabs(ref) else ROOT / ref
    p = Path(p)
    if not p.exists():
        raise FileNotFoundError(f"ref 文件不存在：{ref}")
    return p


def _model_key(shot: dict) -> str:
    mv = (shot.get("model_version") or "").lower()
    return "star-video2-fast" if "fast" in mv else "star-video2"


def _ordered_refs(shot: dict) -> list[dict]:
    """返回按 N 排序的 ref 列表：[{token, n, uuid, image}]。

    token 取自 ref_binding（其次 ref_node_ids）的键；image 按同序对应 ref_images[i]。
    uuid 从 ref_node_ids[token] 抽取（值形如 'UUID (label)'），缺则 None（build 时上传）。
    """
    binding = shot.get("ref_binding") or {}
    nodeids = shot.get("ref_node_ids") or {}
    imgs = shot.get("ref_images") or []
    keys = list(binding.keys()) or list(nodeids.keys())

    def n_of(t: str) -> int:
        m = re.search(r"(\d+)", t)
        return int(m.group(1)) if m else 0

    keys.sort(key=n_of)
    out = []
    for i, t in enumerate(keys):
        out.append({
            "token": t,
            "n": n_of(t),
            "uuid": _uuid_of(nodeids.get(t, "")),
            "image": imgs[i] if i < len(imgs) else None,
        })
    return out


def _node_list(project: str) -> list[dict]:
    rc, out, err = _run([LIBTV, "node", "list", "-p", project])
    if rc != 0:
        raise RuntimeError(f"libtv node list 失败：{err.strip() or out.strip()}")
    return json.loads(out).get("nodes", [])


def _find_node(project: str, name: str) -> dict | None:
    for n in _node_list(project):
        if n.get("name") == name:
            return n
    return None


def _node_get(project: str, node_ref: str) -> dict:
    rc, out, err = _run([LIBTV, "node", node_ref, "-p", project])
    if rc != 0:
        raise RuntimeError(f"libtv node 读取失败（{node_ref}）：{err.strip() or out.strip()}")
    return json.loads(out)


def _probe_dur(mp4: Path) -> float | None:
    rc, out, _ = _run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(mp4)], timeout=20)
    try:
        return round(float(out.strip()), 3)
    except (ValueError, AttributeError):
        return None


def _make_strip(mp4: Path) -> str | None:
    """5 帧横向 strip jpg（与 bodhi-run 一致）；失败返回 None。"""
    rc, out, _ = _run(
        ["ffprobe", "-v", "error", "-select_streams", "v",
         "-show_entries", "stream=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(mp4)], timeout=20)
    try:
        dur = float(out.strip())
        if dur < 0.5:
            return None
    except (ValueError, AttributeError):
        return None
    strip = mp4.with_name(mp4.stem + ".strip.jpg")
    rc, _o, _e = _run(
        ["ffmpeg", "-loglevel", "error", "-y", "-i", str(mp4),
         "-vf", f"fps=5/{dur:.3f},scale=320:-1,tile=5x1",
         "-frames:v", "1", str(strip)], timeout=90)
    return B.relpath(strip) if strip.exists() else None


# ── build ────────────────────────────────────────────────────────────

def build(prompt_ref, dry: bool = False) -> None:
    shot = _load_shot(prompt_ref)
    if (shot.get("tool") or "").lower() != "libtv":
        raise SystemExit(f"tool 不是 libtv（是 {shot.get('tool')!r}）；此适配器只管 libtv 通道")
    ep, shot_id, scene = _infer(prompt_ref)
    project = _project_uuid(ep, scene, shot)
    refs = _ordered_refs(shot)
    if not refs:
        raise SystemExit("ref_binding / ref_node_ids 为空，mixed2video 至少要 1 个 ref")

    # 1) 缺 uuid 的 ref 自动上传并写回 JSON
    nodeids = shot.setdefault("ref_node_ids", {})
    changed = False
    existing_names = {n["name"]: n["id"] for n in _node_list(project)}
    for r in refs:
        if r["uuid"]:
            continue
        if not r["image"]:
            raise SystemExit(f"{r['token']} 既无 ref_node_ids 也无 ref_images，无法上传")
        f = _resolve_ref_file(r["image"])
        upname = f"{shot_id}-ref{r['n']}"
        if upname in existing_names:
            r["uuid"] = existing_names[upname]
        else:
            if dry:
                print(f"  [dry] upload {upname} ← {r['image']}")
                r["uuid"] = "<new>"
            else:
                rc, out, err = _run([LIBTV, "upload", upname, "-t", "image",
                                     "--resource", str(f), "-p", project])
                if rc != 0:
                    raise RuntimeError(f"upload 失败（{upname}）：{err.strip() or out.strip()}")
                node = _find_node(project, upname)
                if not node:
                    raise RuntimeError(f"upload 后找不到节点 {upname}")
                r["uuid"] = node["id"]
                print(f"  upload {upname} ← {r['image']} → {r['uuid']}")
        nodeids[r["token"]] = f"{r['uuid']} (auto-upload {r['image']})"
        changed = True
    if changed and not dry:
        _save_shot(prompt_ref, shot)

    uuids = [r["uuid"] for r in refs]
    if len(set(uuids)) != len(uuids):
        print(f"  ⚠ ref uuid 有重复：{uuids}（多 token 指同一节点，三序仍按位置钉）", file=sys.stderr)

    # 2) 删旧同名 video 节点（不碰 image ref 节点）
    existing = _find_node(project, shot_id)
    if existing and existing.get("type") == "video":
        if dry:
            print(f"  [dry] node delete {shot_id} ({existing['id']})")
        else:
            rc, out, err = _run([LIBTV, "node", "delete", shot_id, "-p", project])
            if rc != 0:
                raise RuntimeError(f"删旧节点失败：{err.strip() or out.strip()}")
            print(f"  deleted old node {shot_id} ({existing['id']})")

    # 3) node create —— 一次性设全（避免 in-place 更新打乱 imageListOrder）
    model = _model_key(shot)
    mode = shot.get("mode", "mixed2video")
    sets = [
        f"model={model}",
        f"modeType={mode}",
        f"ratio={shot.get('ratio', '16:9')}",
        f"resolution={shot.get('resolution', '720p')}",
        f"duration={int(shot['duration_sec'])}",
        f"enableSound={shot.get('enableSound', 'on')}",
        f"mixedListOrder={json.dumps(uuids)}",
        f"imageListOrder={json.dumps(uuids)}",
    ]
    # 可选透传（autoCompliance/searchEnabled 等）——仅 JSON 显式声明才设
    for k, v in (shot.get("libtv_set") or {}).items():
        sets.append(f"{k}={v}")
    libtv_prompt = _to_libtv_tokens(shot["prompt"])
    if _tok_forms(shot["prompt"]) - {"Image"}:
        print(f"  ℹ ref 占位符规整 → {{{{Image N}}}}（本地写法 {_tok_forms(shot['prompt'])}）")
    cmd = [LIBTV, "node", "create", shot_id, "-t", "video", "--prompt", libtv_prompt]
    for s in sets:
        cmd += ["-s", s]
    for u in uuids:
        cmd += ["--left", u]
    cmd += ["-p", project]

    if shot.get("enableSound", "on") == "off":
        print("  ⚠ enableSound=off（你说默认要声音；要带声音改 JSON enableSound=on）", file=sys.stderr)

    if dry:
        print("  [dry] " + " ".join(
            (c if c.startswith(("-", "M", "star", "mixed", "image", "model", "ratio",
                                "resolution", "duration", "enableSound"))
             else f'"{c[:40]}…"' if len(c) > 40 else c) for c in cmd[2:]))
        print(f"  refs(N→uuid): " + ", ".join(f"{r['n']}={r['uuid']}" for r in refs))
        return

    rc, out, err = _run(cmd)
    if rc != 0:
        raise RuntimeError(f"node create 失败：{err.strip() or out.strip()}")
    node = _find_node(project, shot_id)
    nid = node["id"] if node else "?"
    print(f"✓ draft 节点已建：{shot_id} ({nid})  refs={len(uuids)}  model={model}  {shot['duration_sec']}s")

    # 4) 自动校验三序 + online==local
    _verify_against(shot, _node_get(project, shot_id), label="build 后自检")
    print("  ⚠ 未 --run（draft = 0 积分）。审完 prompt 后手动 `libtv node \""
          + shot_id + "\" --run -p " + project + "`，再 `bodhi libtv pull`。")


# ── verify ───────────────────────────────────────────────────────────

def _verify_against(shot: dict, node: dict, label: str = "verify") -> bool:
    params = (node.get("data") or {}).get("params") or {}
    refs = _ordered_refs(shot)
    exp_uuids = [r["uuid"] for r in refs]
    ok = True
    rows: list[tuple[str, bool, str]] = []

    def chk(name, cond, detail=""):
        nonlocal ok
        ok = ok and cond
        rows.append((name, cond, detail))

    chk("model", params.get("model") == _model_key(shot),
        f"{params.get('model')} vs {_model_key(shot)}")
    exp_mode = shot.get("mode", "mixed2video")
    chk("modeType", params.get("modeType") == exp_mode,
        f"{params.get('modeType')} vs {exp_mode}")
    chk("imageListOrder", params.get("imageListOrder") == exp_uuids,
        "online=" + str(params.get("imageListOrder")) if params.get("imageListOrder") != exp_uuids else "对齐")
    chk("mixedListOrder", params.get("mixedListOrder") == exp_uuids,
        "online=" + str(params.get("mixedListOrder")) if params.get("mixedListOrder") != exp_uuids else "对齐")
    img_ids = [n.get("nodeId") for n in (params.get("imageList") or [])]
    chk("imageList 成员", set(img_ids) == set(exp_uuids),
        "online=" + str(img_ids) if set(img_ids) != set(exp_uuids) else "一致")
    chk("prompt(按N归一化)", _norm_tokens(params.get("prompt")) == _norm_tokens(shot.get("prompt")),
        "文本不一致" if _norm_tokens(params.get("prompt")) != _norm_tokens(shot.get("prompt")) else "一致")
    st = params.get("settings") or {}
    chk("duration", str(st.get("duration")) == str(shot.get("duration_sec")),
        f"{st.get('duration')} vs {shot.get('duration_sec')}")

    # INFO（不计入 pass/fail）：token 名 + enableSound 可能与本地不同
    local_tok = _tok_forms(shot.get("prompt"))
    online_tok = _tok_forms(params.get("prompt"))
    infos = []
    if local_tok != online_tok:
        infos.append(f"token 名：local={local_tok or '∅'} → online={online_tok or '∅'}（libtv 规整，N 一致即可）")
    if str(st.get("enableSound")) != str(shot.get("enableSound", "on")):
        infos.append(f"enableSound：local={shot.get('enableSound', 'on')} / online={st.get('enableSound')}")
    if str(st.get("resolution")) != str(shot.get("resolution", "720p")):
        infos.append(f"resolution：local={shot.get('resolution')} / online={st.get('resolution')}")
    if str(st.get("ratio")) != str(shot.get("ratio", "16:9")):
        infos.append(f"ratio：local={shot.get('ratio')} / online={st.get('ratio')}")

    print(f"── {label} ──")
    for name, cond, detail in rows:
        print(f"  [{'✓' if cond else '✗'}] {name}" + (f"  {detail}" if detail and not cond else ""))
    for i in infos:
        print(f"  [i] {i}")
    print(f"  → {'PASS' if ok else 'FAIL'}")
    return ok


def verify(prompt_ref=None, node: str | None = None, project: str | None = None) -> None:
    if not prompt_ref:
        raise SystemExit("verify 需要 prompt_ref（.prompts/<scene>/<shot>.json）")
    shot = _load_shot(prompt_ref)
    ep, shot_id, scene = _infer(prompt_ref)
    project = project or _project_uuid(ep, scene, shot)
    node_ref = node or shot_id
    nd = _node_get(project, node_ref)
    ok = _verify_against(shot, nd, label=f"verify {shot_id}")
    sys.exit(0 if ok else 1)


# ── pull ─────────────────────────────────────────────────────────────

def pull(prompt_ref, take: int | None = None, project: str | None = None,
         by: str = "claude", dry: bool = False) -> None:
    shot = _load_shot(prompt_ref)
    ep, shot_id, scene = _infer(prompt_ref)
    project = project or _project_uuid(ep, scene, shot)
    rawd = B.raw_dir(ep, shot_id)
    rawd.mkdir(parents=True, exist_ok=True)
    tk = take or B.next_take(rawd, ep, shot_id, "mp4")
    dst = rawd / B.slate(ep, shot_id, "mp4", take=tk)
    if dry:
        print(f"  [dry] download node {shot_id} → {B.relpath(dst)}")
        return

    with tempfile.TemporaryDirectory() as td:
        rc, out, err = _run([LIBTV, "download", "-n", shot_id, "-p", project,
                             "-o", td, "--without-ai-watermark", "--vip"])
        if rc != 0:
            raise RuntimeError(f"download 失败：{err.strip() or out.strip()}")
        mp4s = sorted(Path(td).glob("*.mp4"), key=lambda p: p.stat().st_mtime)
        if not mp4s:
            allf = [p.name for p in Path(td).iterdir()]
            raise RuntimeError(f"未下到 mp4（目录里有：{allf}）。节点可能还没 --run 出片？")
        shutil.move(str(mp4s[-1]), dst)
    print(f"✓ 下载 → {B.relpath(dst)}")

    media_dur = _probe_dur(dst)
    strip_rel = _make_strip(dst)
    rate = 0.30 if "fast" in _model_key(shot) else 0.75
    dur_for_cost = float(shot.get("duration_sec") or media_dur or 6)
    cost = round(rate * dur_for_cost, 2)

    input_refs = []
    for r in _ordered_refs(shot):
        if not r["image"]:
            continue
        try:
            f = _resolve_ref_file(r["image"])
            input_refs.append({"path": r["image"], "sha256": B.sha256_file(f)})
        except Exception:
            input_refs.append({"path": r["image"], "sha256": None})

    out_sha = B.sha256_file(dst)
    prompt_sha = B.sha256_bytes((shot.get("prompt") or "").encode("utf-8"))
    run_id = B.new_run_id()
    record = {
        "run_id": run_id,
        "ts": B.utcnow_iso(),
        "ep": ep,
        "shot": shot_id,
        "stage": "video-gen",
        "tool": "libtv",
        "args": [f"model={_model_key(shot)}", "modeType=mixed2video",
                 f"duration={shot.get('duration_sec')}"],
        "prompt_ref": B.relpath(prompt_ref),
        "prompt_snapshot": None,
        "prompt_sha256": prompt_sha,
        "input_refs": input_refs,
        "out_path": B.relpath(dst),
        "out_sha256": out_sha,
        "cost_cny": cost,
        "duration_s": None,
        "media_duration_s": media_dur,
        "exit": 0,
        "operator": by,
        "stdout_log": None,
        "stderr_log": None,
        "note": shot.get("notes") or f"libtv pull take {tk}",
    }
    B.append_jsonl(B.runs_path(ep), record)
    print(f"✓ runs.jsonl +1  cost≈¥{cost}  take=t{tk:03d}  media={media_dur}s"
          + (f"  strip={strip_rel}" if strip_rel else ""))
    print(f"  选片：scripts/bodhi select {ep}.{shot_id} {tk} --reason \"…\"")
