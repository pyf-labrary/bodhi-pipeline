#!/usr/bin/env python3
"""chain_render.py — 逐镜跑 first-frame + video-gen，统一走 bodhi-run wrapper。

代替老的 chain_videos.sh。每个 shot 走两步：
  1) first-frame：img-dreamina-i2i + ref_images（来自 prompt JSON）
  2) video-gen：  video-dreamina + 上一步的 first-frame + 同一份 prompt

每步都通过 bodhi-run，自动写 runs.jsonl + 分配 take/version。

用法:
  scripts/chain_render.py --ep E01 --shots M07,M08
  scripts/chain_render.py --ep E01 --from M07 --to M73
  scripts/chain_render.py --ep E01 --shots M07 --skip-first-frame   # first-frame 已存在
  scripts/chain_render.py --ep E01 --shots M07 --dry-run             # 只打印命令
  scripts/chain_render.py --ep E01 --shots M07 --duration 8          # 覆盖 duration
"""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))
from bodhi_lib import (  # noqa: E402
    keyframe_dir,
    ROOT,
    prompts_dir,
    relpath,
    resolve_published,
)


def resolve_ref_image(ref: str) -> str:
    """Resolve a ref_images entry to an actual file path on disk.

    Handles: 'path/to/file.png' (with extension, versioned),
             'path/to/asset@published', plain 'path/to/asset',
             and 'path/to/video.mp4#last-frame' (extract last frame).
    """
    if "#last-frame" in ref:
        video_path = ROOT / ref.split("#")[0]
        if not video_path.exists():
            print(f"  [WARN] video not found for #last-frame: {video_path}")
            return ref
        frame_out = video_path.with_suffix(".last-frame.png")
        if not frame_out.exists():
            import subprocess as _sp
            _sp.run(["ffmpeg", "-sseof", "-0.1", "-i", str(video_path),
                     "-vframes", "1", "-update", "1", str(frame_out),
                     "-y", "-loglevel", "error"], check=True)
        return str(frame_out)
    if ref.endswith("@published"):
        asset_ref = ROOT / ref[: -len("@published")]
        resolved, *_ = resolve_published(asset_ref)
        return str(resolved)
    p = ROOT / ref
    if p.exists():
        return str(p)
    stem = p.with_suffix("")
    try:
        resolved, *_ = resolve_published(stem)
        return str(resolved)
    except Exception:
        pass
    return ref

WRAPPER = Path(__file__).resolve().parent / "bodhi-run"


def parse_shot_range(args) -> list[str]:
    if args.shots:
        return [s.strip() for s in args.shots.split(",") if s.strip()]
    if args.from_ and args.to:
        a = int(args.from_[1:])
        b = int(args.to[1:])
        return [f"M{i:02d}" for i in range(a, b + 1)]
    raise SystemExit("usage: --shots M07,M08 or --from M07 --to M73")


def video_prompt_path(ep: str, shot: str) -> Path:
    return prompts_dir(ep, shot) / f"{shot}.json"


def first_frame_prompt_path(ep: str, shot: str) -> Path:
    return prompts_dir(ep, shot) / f"{shot}.first-frame.json"


def load_prompt(ep: str, shot: str) -> dict:
    """video-gen prompt：episodes/<EP>/.prompts/<scene>/<shot>.json（2026-05-14 起，旧 05_video-prompts/ 已退役）。"""
    p = video_prompt_path(ep, shot)
    if not p.exists():
        raise FileNotFoundError(f"no prompt at {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def load_first_frame_prompt(ep: str, shot: str, video_prompt: dict) -> tuple[dict, str]:
    """first-frame prompt：<shot>.first-frame.json（独立一份）。
    无独立 first-frame.json 时回退复用 video prompt（legacy 单 prompt 行为）。
    返回 (prompt_dict, prompt_ref_relpath)。"""
    ffp = first_frame_prompt_path(ep, shot)
    if ffp.exists():
        return json.loads(ffp.read_text(encoding="utf-8")), relpath(ffp)
    return video_prompt, relpath(video_prompt_path(ep, shot))


def first_frame_exists(ep: str, shot: str) -> bool:
    """检查 04b_keyframes/<scene>/E01.M0X.first-frame.published.json 是否存在。"""
    pub = keyframe_dir(ep, shot) / f"{ep}.{shot}.first-frame.published.json"
    return pub.exists()


def first_frame_path(ep: str, shot: str) -> Path | None:
    """取 published 的 first-frame 路径。"""
    asset_ref = keyframe_dir(ep, shot) / f"{ep}.{shot}.first-frame"
    try:
        path, _v, _n, _e = resolve_published(asset_ref)
        return path
    except Exception:
        return None


def run_cmd(cmd: list[str], *, dry: bool) -> int:
    print("  $ " + " ".join(shlex.quote(c) for c in cmd))
    if dry:
        return 0
    try:
        return subprocess.run(cmd).returncode
    except FileNotFoundError as e:
        print(f"  ERROR: {e}")
        return 127


# first-frame i2i 默认成本（按 tool；2026-06-20 起默认 img-openai=gpt-image-2 ¥0.3）
_FF_TOOL_COST = {"img-openai-i2i": "0.30", "img-dreamina-i2i": "0.21"}


def gen_first_frame(ep: str, shot: str, ffp: dict, prompt_ref: str, *,
                    operator: str, dry: bool) -> int:
    """对一个 shot 跑 first-frame i2i 生成。tool / flags 从 first-frame prompt 自描述
    （默认 img-openai-i2i；旧 img-dreamina-i2i CN 已挂）。"""
    refs = ffp.get("ref_images") or []
    if not refs:
        print(f"  {shot}: no ref_images in first-frame prompt; cannot do i2i")
        return 2
    tool = ffp.get("tool") or "img-openai-i2i"
    if not tool.startswith("img-"):
        # 回退复用了 video prompt（tool=video-*）：first-frame 必是图像 i2i
        tool = "img-openai-i2i"
    # 底层 CLI flag 按 tool 区分（dreamina 用 --model/--resolution，openai 用 --size）
    underlying = ["--prompt", ffp.get("prompt", ""),
                  "--ratio", ffp.get("ratio", "16:9")]
    if tool.startswith("img-dreamina"):
        underlying += ["--model", str(ffp.get("model", "5.0")), "--resolution", "2k"]
    elif tool.startswith("img-openai"):
        underlying += ["--size", "2k"]
    for r in refs:
        underlying += ["--image", resolve_ref_image(r)]
    cmd = [
        str(WRAPPER),
        "--ep", ep, "--shot", shot, "--stage", "first-frame",
        "--tool", tool,
        "--prompt-ref", prompt_ref,
        "--out-version", "first-frame",
        "--out-version-ext", "png",
        "--operator", operator,
        "--cost-cny", _FF_TOOL_COST.get(tool, "0.30"),
    ]
    for r in refs:  # bodhi-run --ref（事件流）
        cmd += ["--ref", r]
    cmd += ["--", *underlying]  # -- 之后透传底层 CLI
    return run_cmd(cmd, dry=dry)


def gen_video(ep: str, shot: str, prompt: dict, *,
              first_frame: Path, duration: int | None,
              operator: str, dry: bool) -> int:
    """对一个 shot 跑 video 生成（video-dreamina i2v）。"""
    model = prompt.get("model_version", "seedance2.0_vip")
    secs = duration or prompt.get("duration_sec", 6)
    rate = 0.75 if "vip" in model else 0.43  # _vip 0.75/s，非 vip 0.43/s（与 bodhi-run 一致）
    cmd = [
        str(WRAPPER),
        "--ep", ep, "--shot", shot, "--stage", "video-gen",
        "--tool", prompt.get("tool", "video-dreamina"),
        "--prompt-ref", relpath(video_prompt_path(ep, shot)),
        "--ref", relpath(first_frame),
        "--out-take",
        "--out-take-ext", "mp4",
        "--operator", operator,
        "--cost-cny", str(round(rate * secs, 2)),
        "--",
        "--prompt", prompt.get("prompt", ""),
        "--image", str(first_frame),
        "--model", model,
        "--duration", str(secs),
        "--resolution", prompt.get("resolution", "720p"),
    ]
    return run_cmd(cmd, dry=dry)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ep", required=True)
    ap.add_argument("--shots", help="逗号分隔，如 M07,M08")
    ap.add_argument("--from", dest="from_", help="起始镜如 M07")
    ap.add_argument("--to", dest="to", help="结束镜如 M73（含）")
    ap.add_argument("--skip-first-frame", action="store_true",
                    help="不重生 first-frame；用现有 published")
    ap.add_argument("--only-first-frame", action="store_true",
                    help="只生 first-frame，不跑 video")
    ap.add_argument("--duration", type=int, help="覆盖 prompt 里的 duration_sec")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--operator", default="cinematographer-agent")
    ap.add_argument("--continue-on-error", action="store_true",
                    help="单镜失败继续下一镜（默认中断）")
    args = ap.parse_args()

    shots = parse_shot_range(args)
    print(f"# chain_render: ep={args.ep} shots={','.join(shots)} "
          f"dry={args.dry_run}")

    fail = []
    for shot in shots:
        print(f"\n## {shot}")
        try:
            prompt = load_prompt(args.ep, shot)
        except FileNotFoundError as e:
            print(f"  skip: {e}")
            fail.append(shot)
            if not args.continue_on_error:
                break
            continue

        if args.skip_first_frame:
            ff = first_frame_path(args.ep, shot)
            if not ff:
                print(f"  --skip-first-frame 但找不到 published first-frame")
                fail.append(shot)
                if not args.continue_on_error: break
                continue
        else:
            ffp, ff_ref = load_first_frame_prompt(args.ep, shot, prompt)
            rc = gen_first_frame(args.ep, shot, ffp, ff_ref,
                                 operator=args.operator, dry=args.dry_run)
            if rc != 0:
                print(f"  first-frame failed rc={rc}")
                fail.append(shot)
                if not args.continue_on_error: break
                continue
            ff = first_frame_path(args.ep, shot) if not args.dry_run else (
                keyframe_dir(args.ep, shot)
                / f"{args.ep}.{shot}.first-frame.v001.png"
            )

        if args.only_first_frame:
            continue

        if not ff:
            print(f"  first-frame missing after gen, abort {shot}")
            fail.append(shot)
            if not args.continue_on_error: break
            continue

        rc = gen_video(args.ep, shot, prompt, first_frame=ff,
                       duration=args.duration, operator=args.operator,
                       dry=args.dry_run)
        if rc != 0:
            print(f"  video-gen failed rc={rc}")
            fail.append(shot)
            if not args.continue_on_error: break

    print(f"\n# done. {len(shots) - len(fail)}/{len(shots)} ok"
          f"{', failed: '+','.join(fail) if fail else ''}")
    sys.exit(0 if not fail else 1)


if __name__ == "__main__":
    main()
