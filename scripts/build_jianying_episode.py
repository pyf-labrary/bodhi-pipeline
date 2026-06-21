#!/usr/bin/env python3
"""导出 BODHI 单集剪映工程 (WSL → Windows)：project 进 C 盘剪映 Projects，素材进 D 盘。

子命令
------
  sync-assets E01   把 E01 全部资产镜像到 D 盘（选定 take + 全 take + VO/DX + 图像 + 附加资产），只增不删
  build       E01   全量装配：从 raw + 选片重建 master 草稿 → 装进 C 盘剪映 Projects
  append      E01   增量：把"新渲染但还没进工程"的镜头补进 master → 重装 C 盘（不动已有镜头的选片）

附加资产（非时间线，三命令都自动导出；走剪映「导入文件夹」带入媒体面板）
------------------------------------------------------------------
  <SXX>/audio/   全量旁白(NX)/对白(DX) + 情绪变体（含【未渲染镜】，时间线只放选定镜的那两条）
  _music/        配乐 MX：各 cue 按 published.json 取定版 wav，去版本号干净命名
  _promo/        宣传图：episodes/<EP>/promo/*（海报/字卡/群星图）
  _packaging/    系列包装：series/packaging/*（片头主图/bloom 底/开场混剪，剧集级共享）

剪映 10.7 草稿加密带来的硬约束（务必理解）
------------------------------------------------
  · 剪映打开并保存草稿后，C 盘 draft_content.json 被【加密】，无法再被 parse → 任何"结构变更"
    （加镜/删镜/改顺序）都只能"重生成 master 再装回"，这会丢掉你在剪映里做的手调（转场/调色/字幕…）。
  · 唯一不丢手调的更新 = D 盘【同名覆盖】(sync-assets)：素材路径不变，剪映重开即读到新内容。
  · D 盘素材按【场 SXX】分文件夹：D:/bodhi-assets/<EP>/<SXX>/{clips,takes,audio,images}/。
    时间线只放【选定 take】（未选 take 不上轨道）；选定镜在 draft_content.json 里，开箱即用。
  · 素材库分文件夹：剪映草稿格式【无法预存】素材库的"用户文件夹"（社区无可写 schema，盲注风险大）。
    真·分场文件夹的唯一可靠途径 = 剪映原生"导入文件夹"：打开草稿后，媒体面板「导入」→「导入文件夹」选
    D:\bodhi-assets\<EP>，剪映按目录还原 S01…S12 真文件夹（含全部视频/图片/音频）。故默认【不】预注册
    素材库（避免与导入文件夹重复）。
  · 兜底：加 --flat-panel 可把全资产平铺预注册进 draft_materials（打开即在面板、零导入，但无文件夹、几百条
    堆一起；素材名带 [SXX] 前缀勉强分组）。视频必须显式注册才进面板（音频剪映会自动入库）。

路径约定（可用环境变量覆盖）
  BODHI_JY_PROJECTS  剪映 Projects 目录   默认自动探测 /mnt/c/Users/*/.../com.lveditor.draft
  BODHI_JY_DROOT     D 盘素材根（WSL 路径） 默认 /mnt/d/bodhi-assets
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
import uuid
from pathlib import Path

import pyJianYingDraft as draft
from pyJianYingDraft import (
    AudioMaterial,
    AudioSegment,
    DraftFolder,
    Timerange,
    TrackType,
    VideoMaterial,
    VideoSegment,
)

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))
import bodhi_lib  # noqa: E402

SEC = 1_000_000  # 1s = 1e6 微秒
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".m4v"}
MEDIA_EXT = IMAGE_EXT | VIDEO_EXT  # 宣传图/包装可含图+视频
AUDIO_EXT = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg"}  # 包装目录里的配乐试听稿归 _music/


# ── 路径 helpers ──────────────────────────────────────────────────────
def jy_projects_dir() -> Path:
    env = os.environ.get("BODHI_JY_PROJECTS")
    if env:
        return Path(env)
    import glob
    cands = glob.glob(
        "/mnt/c/Users/*/AppData/Local/JianyingPro/User Data/Projects/com.lveditor.draft"
    )
    if not cands:
        sys.exit("找不到剪映 Projects 目录；用 BODHI_JY_PROJECTS 指定")
    return Path(cands[0])


def d_root() -> Path:
    return Path(os.environ.get("BODHI_JY_DROOT", "/mnt/d/bodhi-assets"))


def wsl_to_win(p: Path | str) -> str:
    """/mnt/d/bodhi-assets/x → D:/bodhi-assets/x（剪映吃正斜杠 Windows 路径）。"""
    s = str(p)
    m = re.match(r"^/mnt/([a-zA-Z])/(.*)$", s)
    if m:
        return f"{m.group(1).upper()}:/{m.group(2)}"
    return s


def is_plaintext_json(p: Path) -> bool:
    try:
        json.loads(p.read_text(encoding="utf-8"))
        return True
    except Exception:
        return False


def copy_if_changed(src: Path, dst: Path) -> bool:
    """只在 dst 不存在或 (大小/mtime) 变化时拷贝。返回是否拷了。只增不删。"""
    if dst.exists():
        ss, ds = src.stat(), dst.stat()
        if ss.st_size == ds.st_size and int(ss.st_mtime) <= int(ds.st_mtime):
            return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


# ── 1. 发现：扫 raw/audio/keyframes，归并每个 shot 的 take/选片/音轨/图像 ──
TAKE_RE = re.compile(r"^([A-Za-z0-9]+)\.([A-Za-z0-9]+)\.t(\d+)\.mp4$")


def discover(ep: str) -> list[dict]:
    epd = bodhi_lib.episode_dir(ep)
    raw, audio, kf = epd / "raw", epd / "audio", epd / "04b_keyframes"
    meta = json.loads((epd / "04_shot-list" / "_meta.json").read_text(encoding="utf-8"))
    sidx = {s: i for i, s in enumerate(meta.get("scene_order", []))}

    shots: dict[str, dict] = {}
    for f in sorted(raw.glob("*/*.mp4")):
        m = TAKE_RE.match(f.name)
        if not m or m.group(1) != ep:
            continue
        shot, tk = m.group(2), int(m.group(3))
        d = shots.setdefault(shot, {"shot": shot, "scene": f.parent.name, "takes": {}})
        d["takes"][tk] = f
    if not shots:
        sys.exit(f"{ep}: raw/ 下没找到任何 take")

    # 选片：EP.SHOT.selected.json → take；缺失则取最大 take（auto）
    for f in raw.glob("*/*.selected.json"):
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if j.get("shot") in shots:
            shots[j["shot"]]["selected"] = j.get("take")
    for d in shots.values():
        if d.get("selected") not in d["takes"]:
            d["selected"] = max(d["takes"])
            d["sel_auto"] = True
        else:
            d["sel_auto"] = False
        sc, sh = d["scene"], d["shot"]
        dx, vo = audio / sc / f"{ep}.{sh}.dx.mp3", audio / sc / f"{ep}.{sh}.vo.mp3"
        d["dx"] = dx if dx.exists() else None
        d["vo"] = vo if vo.exists() else None
        kfd = kf / sc
        d["images"] = (
            sorted(
                p for p in kfd.glob(f"{ep}.{sh}.*")
                if p.suffix.lower() in IMAGE_EXT and not p.name.endswith(".strip.jpg")
            )
            if kfd.exists() else []
        )

    def natkey(d: dict):
        m = re.match(r"M(\d+)([a-z]*)", d["shot"])
        return (sidx.get(d["scene"], 999), int(m.group(1)) if m else 999, m.group(2) if m else d["shot"])

    return sorted(shots.values(), key=natkey)


# ── 2. 物化到 D 盘（按 SXX 分文件夹，只增不删）─────────────────────────────
LEGACY_FLAT = ("clips", "takes", "audio", "images")  # 旧版平铺布局（迁移时清掉）


def scene_dir(ep: str, scene: str) -> Path:
    return d_root() / ep / scene


def _cleanup_legacy(ep: str) -> None:
    """删掉旧的平铺目录 E01/{clips,takes,audio,images}（已被按场布局取代）。"""
    base = d_root() / ep
    for n in LEGACY_FLAT:
        p = base / n
        if p.is_dir():
            shutil.rmtree(p)
            print(f"  [迁移] 删除旧平铺目录 {wsl_to_win(p)}")


def materialize(ep: str, infos: list[dict], sel_map: dict[str, int]) -> list[tuple[str, str, Path]]:
    """infos=discover 结果；sel_map=每镜最终选定 take。按场 SXX 镜像到 D 盘，只增不删。

    D:/bodhi-assets/<EP>/<SXX>/
        clips/<shot>.mp4         选定 take（稳定名；时间线引用，重选只覆盖此文件即零改 JSON 同步）
        takes/<shot>.tNNN.mp4    全 take（含未选，供剪映里换用）
        audio/<shot>.dx|vo.mp3   该镜对白/旁白
        images/<原名>            该镜关键帧 / 故事板 / 首尾帧

    返回 (scene, category, D盘路径) 清单，供注册素材库面板。
    """
    _cleanup_legacy(ep)
    n_new = 0
    cnt = {"clips": 0, "takes": 0, "audio": 0, "images": 0}
    assets: list[tuple[str, str, Path]] = []
    for d in infos:
        sh, sc = d["shot"], d["scene"]
        sd = scene_dir(ep, sc)
        sel = sel_map.get(sh, d["selected"])
        sel = sel if sel in d["takes"] else d["selected"]
        dst = sd / "clips" / f"{sh}.mp4"
        n_new += copy_if_changed(d["takes"][sel], dst); cnt["clips"] += 1; assets.append((sc, "clips", dst))
        for tk, src in sorted(d["takes"].items()):
            dst = sd / "takes" / f"{sh}.t{tk:03d}.mp4"
            n_new += copy_if_changed(src, dst); cnt["takes"] += 1; assets.append((sc, "takes", dst))
        for kind, src in (("dx", d["dx"]), ("vo", d["vo"])):
            if src:
                dst = sd / "audio" / f"{sh}.{kind}.mp3"
                n_new += copy_if_changed(src, dst); cnt["audio"] += 1; assets.append((sc, "audio", dst))
        for src in d["images"]:
            dst = sd / "images" / src.name
            n_new += copy_if_changed(src, dst); cnt["images"] += 1; assets.append((sc, "images", dst))
    nscene = len({d["scene"] for d in infos})
    print(f"  [D盘] {ep}: 按场分 {nscene} 个 SXX 文件夹 | clips={cnt['clips']} "
          f"takes={cnt['takes']} audio={cnt['audio']} images={cnt['images']}（本次新拷 {n_new}）")
    return assets


# ── 2b. EP 级附加资产：全量旁白/对白(含变体·未渲染镜) + 配乐 MX + 宣传图 + 系列包装 ──
def _strip_ep_prefix(ep: str, name: str) -> str:
    return name[len(ep) + 1:] if name.startswith(f"{ep}.") else name


def materialize_extras(ep: str) -> list[tuple[str, str, Path]]:
    """物化"非时间线"的成片资产到 D 盘（只增不删），供剪映「导入文件夹」带入媒体面板：

      <SXX>/audio/<name>     全部 dx/vo(NX 旁白) + 情绪变体，含【未渲染镜】与备选读
                             （时间线只放选定镜的 dx/vo，这里补齐其余，便于精修期补轨/换读）
      _music/<cue>.<ext>     配乐 MX：按各 cue 的 published.json 取【定版】，去版本号干净命名
      _promo/<name>          宣传图：episodes/<EP>/promo/*（海报/字卡/群星图…）
      _packaging/<name>      系列包装：series/packaging/*（片头主图/bloom 底/开场混剪…，剧集级共享）

    返回 (label, category, D盘路径) 清单（label 当作 [前缀] 进 --flat-panel 素材库）。
    """
    epd = bodhi_lib.episode_dir(ep)
    audio_root = epd / "audio"
    assets: list[tuple[str, str, Path]] = []
    n_new = 0
    cnt = {"audio": 0, "music": 0, "promo": 0, "packaging": 0, "voiceref": 0}

    # (a) 全量旁白/对白镜像（NX + DX + 情绪变体；含未渲染镜）→ 按场归 <SXX>/audio/
    if audio_root.is_dir():
        for f in sorted(audio_root.glob("*/*.mp3")):
            scene = f.parent.name
            if scene == "mx":
                continue
            dst = scene_dir(ep, scene) / "audio" / _strip_ep_prefix(ep, f.name)
            n_new += copy_if_changed(f, dst); cnt["audio"] += 1
            assets.append((scene, "audio", dst))

    # (b) 配乐 MX：published.json → 定版 wav（_music/，干净 cue 名）
    mxd = audio_root / "mx"
    if mxd.is_dir():
        for pj in sorted(mxd.glob("*.published.json")):
            try:
                meta = json.loads(pj.read_text(encoding="utf-8"))
            except Exception:
                continue
            cue = pj.name[: -len(".published.json")]
            ext = meta.get("ext", "wav")
            ver = meta.get("version")
            src = mxd / (f"{cue}.v{ver:03d}.{ext}" if ver else f"{cue}.{ext}")
            if not src.exists():
                print(f"  [warn] MX {cue}: 缺定版文件 {src.name}，跳过")
                continue
            dst = d_root() / ep / "_music" / f"{cue}.{ext}"
            n_new += copy_if_changed(src, dst); cnt["music"] += 1
            assets.append(("_music", "music", dst))

    # (c) 宣传图 episodes/<EP>/promo/  +  (d) 系列包装 series/packaging/（剧集级共享）
    #     包装目录里的【音频】（Suno/Lyria 配乐试听稿、片头主题等）归到 _music/ 而非 _packaging/，
    #     方便剪辑在「配乐」文件夹一处找到所有可用音乐（增量同名覆盖，只增不删）。
    for label, srcdir in (("_promo", epd / "promo"),
                          ("_packaging", bodhi_lib.ROOT / "series" / "packaging")):
        if not srcdir.is_dir():
            continue
        key = label.lstrip("_")
        for f in sorted(srcdir.iterdir()):
            if not f.is_file():
                continue
            sfx = f.suffix.lower()
            if sfx in AUDIO_EXT and label == "_packaging":
                dst = d_root() / ep / "_music" / f.name
                n_new += copy_if_changed(f, dst); cnt["music"] += 1
                assets.append(("_music", "music", dst))
            elif sfx in MEDIA_EXT:
                dst = d_root() / ep / label / f.name
                n_new += copy_if_changed(f, dst); cnt[key] += 1
                assets.append((label, key, dst))

    # (e) 声音参考 voiceref：voices/<角色>/voiceref.* → _voiceref/<角色>.<ext>（剧集级共享）
    #     即梦 Omni 成片自带配音的音色干声；剪辑可作对位/补配参考
    voicesd = bodhi_lib.ROOT / "voices"
    if voicesd.is_dir():
        for chd in sorted(p for p in voicesd.iterdir() if p.is_dir()):
            for f in sorted(chd.glob("voiceref.*")):
                if f.suffix.lower() in {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg"}:
                    dst = d_root() / ep / "_voiceref" / f"{chd.name}{f.suffix.lower()}"
                    n_new += copy_if_changed(f, dst); cnt["voiceref"] += 1
                    assets.append(("_voiceref", "voiceref", dst))

    print(f"  [附加] 旁白/对白(全)={cnt['audio']} 配乐MX={cnt['music']} 宣传图={cnt['promo']} "
          f"系列包装={cnt['packaging']} 声音参考={cnt['voiceref']}（本次新拷 {n_new}）")
    return assets


# ── 3. 生成 master 草稿（时间线 + 素材库面板）────────────────────────────
def master_root(ep: str) -> Path:
    return bodhi_lib.episode_dir(ep) / "deliverables" / "jianying"


def draft_name(ep: str) -> str:
    return bodhi_lib.episode_dir(ep).name  # e.g. E01_恒伽达


def manifest_path(ep: str) -> Path:
    return master_root(ep) / f"{ep}.manifest.json"


def build_master(ep: str, manifest: dict, infos: list[dict], fps: int,
                 assets: list[tuple[str, str, Path]], flat_panel: bool) -> int:
    """按 manifest.shots 顺序与选片装配时间线（只放选定 take）；返回总时长(us)。"""
    by_shot = {d["shot"]: d for d in infos}
    W, H = manifest["width"], manifest["height"]
    root = master_root(ep)
    root.mkdir(parents=True, exist_ok=True)
    df = DraftFolder(str(root))
    script = df.create_draft(draft_name(ep), W, H, fps, allow_replace=True)
    script.add_track(TrackType.video, "video")
    script.add_track(TrackType.audio, "VO")
    script.add_track(TrackType.audio, "DX")

    cursor = 0
    for s in manifest["shots"]:
        sh = s["shot"]
        d = by_shot.get(sh)
        if not d:
            print(f"  [skip] {sh}: 不在 discover 结果里")
            continue
        sd = scene_dir(ep, d["scene"])
        clip = sd / "clips" / f"{sh}.mp4"
        if not clip.exists():
            print(f"  [skip] {sh}: D盘缺 {d['scene']}/clips/{sh}.mp4")
            continue
        vmat = VideoMaterial(str(clip), material_name=sh)
        dur = vmat.duration
        script.add_segment(VideoSegment(vmat, Timerange(cursor, dur)), "video")
        s["dur_us"] = dur
        for trk, kind, src in (("DX", "dx", d.get("dx")), ("VO", "vo", d.get("vo"))):
            if not src:
                continue
            amat = AudioMaterial(str(sd / "audio" / f"{sh}.{kind}.mp3"))
            adur = min(amat.duration, dur)
            script.add_segment(
                AudioSegment(amat, Timerange(cursor, adur), source_timerange=Timerange(0, adur)), trk
            )
        cursor += dur
    script.save()

    _postprocess(ep, root / draft_name(ep), manifest, cursor, assets, flat_panel)
    return cursor


def _mat_item(scene: str, f: Path, now: int) -> dict | None:
    """构造 draft_meta_info.draft_materials 的单条素材库项（名字带 [SXX] 前缀按场分组）。"""
    ext = f.suffix.lower()
    item = {
        "create_time": now, "extra_info": f"[{scene}] {f.name}", "file_Path": wsl_to_win(f),
        "id": str(uuid.uuid4()).upper(), "import_time": now, "import_time_ms": now * 1000,
        "item_source": 1, "md5": "", "metetype": "video",
        "roughcut_time_range": {"duration": -1, "start": -1},
        "sub_time_range": {"duration": -1, "start": -1}, "type": 0, "width": 0, "height": 0,
    }
    try:
        if ext in {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg"}:
            item.update(metetype="music", duration=AudioMaterial(str(f)).duration)
        else:
            vm = VideoMaterial(str(f))
            if vm.material_type == "photo":
                item.update(metetype="photo", duration=-1, width=vm.width, height=vm.height)
            else:
                item.update(metetype="video", duration=vm.duration, width=vm.width, height=vm.height)
    except Exception as e:
        print(f"  [warn] 跳过素材库项 {f.name}: {e}")
        return None
    return item


def _postprocess(ep: str, ddir: Path, manifest: dict, total_us: int,
                 assets: list[tuple[str, str, Path]], flat_panel: bool) -> None:
    """修 local_material_id + 路径转 D:/ + 写 draft 元信息；--flat-panel 时平铺注册素材库。"""
    abs_d = str(d_root().resolve())

    cj = ddir / "draft_content.json"
    data = json.loads(cj.read_text(encoding="utf-8"))
    mats = data.get("materials", {})
    for v in mats.get("videos", []):
        if not v.get("local_material_id"):
            v["local_material_id"] = v["id"]
        if v.get("path", "").startswith(abs_d):
            v["path"] = wsl_to_win(v["path"])
    for a in mats.get("audios", []):
        if a.get("path", "").startswith(abs_d):
            a["path"] = wsl_to_win(a["path"])
    cj.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    mj = ddir / "draft_meta_info.json"
    meta = json.loads(mj.read_text(encoding="utf-8"))
    if flat_panel:
        now = int(time.time())
        items = [it for sc, _cat, f in assets if (it := _mat_item(sc, f, now))]
        for g in meta.get("draft_materials", []):
            if g.get("type") == 0:
                g["value"] = items
                break
        print(f"  [素材库] 平铺注册 {len(items)} 条到 draft_materials 面板（[SXX] 前缀分场）")
    else:
        print("  [素材库] 未预注册（真·分场文件夹请在剪映「导入文件夹」选 D:\\bodhi-assets\\"
              f"{ep}）")
    meta["draft_id"] = manifest["draft_id"]
    meta["draft_name"] = draft_name(ep)
    meta["tm_duration"] = total_us
    mj.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


# ── 4. 装进 C 盘剪映 Projects ──────────────────────────────────────────
def install(ep: str, force: bool) -> Path:
    src = master_root(ep) / draft_name(ep)
    dst = jy_projects_dir() / draft_name(ep)
    cj = dst / "draft_content.json"
    if dst.exists() and cj.exists() and not is_plaintext_json(cj) and not force:
        sys.exit(
            f"⛔ C 盘草稿 {dst.name} 已被剪映打开并加密（很可能含手调）。\n"
            f"   覆盖会丢手调。要么：① 新镜头从剪映素材库面板拖入（推荐，免覆盖）；\n"
            f"   ② 确实想用重生成版覆盖，加 --force。"
        )
    # 覆盖式叠加：只覆盖我们生成的文件，不删剪映自建的 Resources/ 等
    shutil.copytree(src, dst, dirs_exist_ok=True)
    print(f"  [C盘] 装入 {dst}")
    print("  [⚠ ] 若剪映此刻正开着本草稿：请先【完全退出剪映】再打开，否则它会把旧会话写回（媒体失效）")
    return dst


# ── 子命令 ─────────────────────────────────────────────────────────────
def cmd_sync(args):
    ep = args.ep
    infos = discover(ep)
    if args.shots:
        keep = set(args.shots.split(","))
        infos = [d for d in infos if d["shot"] in keep]
    materialize(ep, infos, {d["shot"]: d["selected"] for d in infos})
    materialize_extras(ep)
    print(f"✓ sync-assets {ep} 完成 → {wsl_to_win(d_root() / ep)}")


def _assemble(ep: str, manifest: dict, infos: list[dict], fps: int, force: bool, flat_panel: bool):
    sel_map = {s["shot"]: s["selected_take"] for s in manifest["shots"]}
    assets = materialize(ep, [d for d in infos if d["shot"] in sel_map], sel_map)
    assets += materialize_extras(ep)
    total = build_master(ep, manifest, infos, fps, assets, flat_panel)
    manifest["total_us"] = total
    manifest["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    manifest_path(ep).parent.mkdir(parents=True, exist_ok=True)
    manifest_path(ep).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    install(ep, force)
    mm, ss = divmod(total // SEC, 60)
    print(f"✓ {ep}：{len(manifest['shots'])} 镜，总时长 {mm}:{ss:02d}")


def cmd_build(args):
    ep = args.ep
    infos = discover(ep)
    if args.shots:
        keep = set(args.shots.split(","))
        infos = [d for d in infos if d["shot"] in keep]
    mp = manifest_path(ep)
    draft_id = (
        json.loads(mp.read_text(encoding="utf-8")).get("draft_id")
        if mp.exists() else None
    ) or str(uuid.uuid4()).upper()
    manifest = {
        "ep": ep, "draft_name": draft_name(ep), "draft_id": draft_id,
        "fps": args.fps, "width": args.width, "height": args.height,
        "shots": [
            {"shot": d["shot"], "scene": d["scene"], "selected_take": d["selected"],
             "sel_auto": d["sel_auto"]}
            for d in infos
        ],
    }
    auto = [d["shot"] for d in infos if d["sel_auto"]]
    if auto:
        print(f"  [注意] 这些镜无 selected.json，自动取最大 take：{','.join(auto)}")
    _assemble(ep, manifest, infos, args.fps, args.force, args.flat_panel)


def cmd_append(args):
    ep = args.ep
    mp = manifest_path(ep)
    if not mp.exists():
        sys.exit(f"还没有 master manifest（先跑 build {ep}）：{mp}")
    manifest = json.loads(mp.read_text(encoding="utf-8"))
    have = {s["shot"] for s in manifest["shots"]}
    infos = discover(ep)
    new = [d for d in infos if d["shot"] not in have]
    if not new:
        print(f"✓ append {ep}：没有新镜头，工程已是最新")
        return
    print(f"  [新增] {len(new)} 镜：{','.join(d['shot'] for d in new)}")
    for d in new:
        manifest["shots"].append(
            {"shot": d["shot"], "scene": d["scene"], "selected_take": d["selected"],
             "sel_auto": d["sel_auto"]}
        )
    # 按 discover 的自然顺序重排（场序 + 镜号），已有镜的选片不动
    order = {d["shot"]: i for i, d in enumerate(infos)}
    manifest["shots"].sort(key=lambda s: order.get(s["shot"], 9999))
    manifest.setdefault("fps", args.fps)
    manifest.setdefault("width", args.width)
    manifest.setdefault("height", args.height)
    print("  [提示] 若你已在剪映里手调过该工程：append 会重生成并(经 --force)覆盖，手调会丢；"
          "想保留手调请改从剪映素材库面板把新镜头拖进时间线。")
    _assemble(ep, manifest, infos, manifest["fps"], args.force, args.flat_panel)


def main():
    ap = argparse.ArgumentParser(description="导出 BODHI 单集剪映工程 (C 盘工程 + D 盘素材)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("sync-assets", "build", "append"):
        p = sub.add_parser(name)
        p.add_argument("ep")
        p.add_argument("--shots", help="只处理这些镜（逗号分隔），用于快速测试")
        p.add_argument("--fps", type=int, default=30)
        p.add_argument("--width", type=int, default=1280)
        p.add_argument("--height", type=int, default=720)
        p.add_argument("--force", action="store_true", help="即使 C 盘草稿已被剪映加密也覆盖")
        p.add_argument("--flat-panel", action="store_true",
                       help="把全资产平铺预注册进素材库面板（无文件夹、零导入）；默认不注册、走剪映「导入文件夹」")
    args = ap.parse_args()
    {"sync-assets": cmd_sync, "build": cmd_build, "append": cmd_append}[args.cmd](args)


if __name__ == "__main__":
    main()
