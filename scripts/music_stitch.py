#!/usr/bin/env python3
"""music_stitch — 配乐母带全长版：多段 Lyria（走 bodhi-run）+ ffmpeg acrossfade 拼 + adopt 入库。

单段 Lyria（lyria-002）上限 32.768s。>33s 的母带：生 N 段**不同 seed**（同 prompt 同风格、
内容各异），acrossfade 链拼到目标时长，再经 `bodhi-run --adopt-file` 登记为该 cue 的新
published 版本（asset 模式自动版本化；32.8s 审听版留作历史 vNNN）。

所有 Lyria 生成走 scripts/bodhi-run（红线：生成不直调底层）。段落落 /tmp（中间产物），
只有拼好的全长版入库 audio/mx/。

用法:
  scripts/music_stitch.py --cue shuofa-motif --target 45     # 单首
  scripts/music_stitch.py --all                              # PLAN 全跑（已全长的自动跳过）
  scripts/music_stitch.py --all --force                      # 强制重拼
"""
from __future__ import annotations
import argparse
import math
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEG = 32.768            # Lyria lyria-002 单段秒数
DEFAULT_CF = 2.0        # acrossfade 秒
EP_DEFAULT = "E01"

# cue → 目标全长秒（来自 06_audio-script.md §6）；单段够长的（主题30/无常30）不在内
PLAN = {
    "yegubushuang-motif": 90,
    "xinyuan-motif": 60,
    "shuofa-motif": 45,
    "lunhui-motif": 50,
    "guyindu-bed": 60,
}


def ep_full(ep: str) -> str:
    for d in sorted((ROOT / "episodes").glob(f"{ep}_*")):
        if d.is_dir():
            return d.name
    raise SystemExit(f"episode dir for {ep} not found")


def prompt_ref(ep: str, cue: str) -> Path:
    p = ROOT / "episodes" / ep_full(ep) / ".prompts" / "mx" / f"{cue}.music.json"
    if not p.exists():
        raise SystemExit(f"prompt-ref not found: {p}")
    return p.relative_to(ROOT)


def _ffdur(path: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def current_dur(ep: str, cue: str) -> float:
    mx = ROOT / "episodes" / ep_full(ep) / "audio" / "mx"
    wavs = sorted(mx.glob(f"{cue}.v*.wav"))
    return _ffdur(wavs[-1]) if wavs else 0.0


def gen_segment(pref: Path, seed: int, out: Path, attempts: int = 3) -> None:
    # Vertex socks 桥对无数据长连接 ~60s 静默掐断（memory: feedback-vertex-banana-proxy-60s-kill）；
    # Lyria 通常 ~34s 完成，偶尔撞慢连接被 kill → 同 seed 重试（瞬态）。
    print(f"  · seg seed={seed} → {out.name}", flush=True)
    r = None
    for k in range(1, attempts + 1):
        r = subprocess.run(
            ["scripts/bodhi-run", "--prompt-ref", str(pref),
             "--out", str(out), "--", "--seed", str(seed)],
            cwd=str(ROOT), capture_output=True, text=True)
        if r.returncode == 0 and out.exists():
            return
        print(f"    ↻ 第 {k}/{attempts} 次失败（Vertex 桥 ~60s 掐断常见），重试…", flush=True)
    if r is not None:
        sys.stdout.write(r.stdout)
        sys.stderr.write(r.stderr)
    raise SystemExit(f"segment gen failed (seed={seed}) after {attempts} attempts")


def stitch(segs: list[Path], target: float, cf: float, out: Path) -> None:
    n = len(segs)
    inputs: list[str] = []
    for s in segs:
        inputs += ["-i", str(s)]
    tail = (f"atrim=0:{target},afade=t=out:st={max(0.0, target - 2):.3f}:d=2,"
            f"aformat=sample_rates=48000:channel_layouts=stereo[out]")
    if n == 1:
        fc = f"[0:a]{tail}"
    else:
        parts = []
        prev = "[0:a]"
        for i in range(1, n):
            lab = f"[a{i}]"
            parts.append(f"{prev}[{i}:a]acrossfade=d={cf}:c1=tri:c2=tri{lab}")
            prev = lab
        parts.append(f"{prev}{tail}")
        fc = ";".join(parts)
    r = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", *inputs,
         "-filter_complex", fc, "-map", "[out]",
         "-c:a", "pcm_s16le", str(out)],
        capture_output=True, text=True)
    if r.returncode != 0 or not out.exists():
        sys.stderr.write(r.stderr)
        raise SystemExit("ffmpeg stitch failed")


def adopt(pref: Path, stitched: Path, target: float, n: int) -> None:
    r = subprocess.run(
        ["scripts/bodhi-run", "--prompt-ref", str(pref),
         "--adopt-file", str(stitched),
         "--lock-reason", f"全长 {int(target)}s：{n} 段 Lyria acrossfade 拼"],
        cwd=str(ROOT), capture_output=True, text=True)
    sys.stdout.write(r.stdout)
    if r.returncode != 0:
        sys.stderr.write(r.stderr)
        raise SystemExit("adopt failed")


def do_cue(ep: str, cue: str, target: float, cf: float, force: bool) -> None:
    cur = current_dur(ep, cue)
    if not force and cur >= target - 1.5:
        print(f"[{cue}] 已全长（{cur:.1f}s ≥ {target}s）→ 跳过", flush=True)
        return
    print(f"[{cue}] target={target}s（当前 {cur:.1f}s）", flush=True)
    pref = prompt_ref(ep, cue)
    n = max(1, math.ceil(target / (SEG - cf)))
    tmpdir = Path(tempfile.mkdtemp(prefix=f"mx-{cue}-"))
    segs = []
    for i in range(n):
        out = tmpdir / f"{cue}.seg{i + 1}.wav"
        gen_segment(pref, 101 + i, out)
        segs.append(out)
    stitched = tmpdir / f"{cue}.stitched.wav"
    stitch(segs, target, cf, stitched)
    print(f"  stitched {_ffdur(stitched):.2f}s（{n} 段）", flush=True)
    adopt(pref, stitched, target, n)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ep", default=EP_DEFAULT)
    ap.add_argument("--cue")
    ap.add_argument("--target", type=float)
    ap.add_argument("--crossfade", type=float, default=DEFAULT_CF)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--force", action="store_true")
    ns = ap.parse_args()
    if ns.all:
        for cue, tgt in PLAN.items():
            do_cue(ns.ep, cue, tgt, ns.crossfade, ns.force)
    elif ns.cue:
        tgt = ns.target or PLAN.get(ns.cue)
        if not tgt:
            raise SystemExit("need --target")
        do_cue(ns.ep, ns.cue, tgt, ns.crossfade, ns.force)
    else:
        ap.error("--cue 或 --all")


if __name__ == "__main__":
    main()
