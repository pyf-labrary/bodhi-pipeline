#!/usr/bin/env python3
"""music_window.py — 从长音频里挑「最宏伟/最有律动」的 N 秒窗口并裁出（带 afade）。

为什么有它：Suno/长曲生成出来是 3–4min 整曲，MX cue 只要其中一段做窗口版上 dashboard / 时间线。
反复手写 librosa 找峰段 + ffmpeg -ss/-t + afade 太烦，固化成 CLI。配 [[reference-bodhi-music-score]] §1。

挑窗逻辑：
  --metric rms   （默认）窗口内 RMS 均值最大 = 编曲最满 / 最响 / 最「宏伟」的段；恢宏主题/进行曲用。
  --metric onset 窗口内起音强度均值最大 = 节奏律动最密的段；鼓点/行进 cue 用。
  搜索时避开头尾 --margin 秒（默认 6s，躲 intro 渐起 / outro 渐弱）；可 --start 强制起点跳过自动挑。
裁切：从原始文件全质量裁，afade in/out（默认 1.0 / 1.5s）。短于窗口长度的输入直接整条输出。

输出格式按扩展名：.wav → pcm_s16le 48k 立体声（cue 用）；.mp3 → libmp3lame -q:a 2（packaging 试听用）。

用法：
  # 单曲 → 45s 窗口 wav
  music_window.py full.mp3 -l 45 -o cue.wav

  # 单曲 → 同时出 cue wav + 试听 mp3（--out-dir + 多格式）
  music_window.py full.mp3 -l 45 -d /tmp --formats wav,mp3

  # 批量（多输入必须 --out-dir）
  music_window.py A.mp3 B.mp3 -l 40 -d /tmp --formats wav

  # 只想知道挑哪段、先不裁
  music_window.py full.mp3 -l 45 --dry-run --json

house style：每出一个文件在 stderr 打一行 `OK <path> (start=.. len=.. metric=..)`，便于上层脚本 scrape。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def pick_window(path: Path, length: float, margin: float, metric: str) -> tuple[float, float, float]:
    """返回 (start_sec, dur_sec, score)。dur 是输入总时长。"""
    import librosa
    import numpy as np

    y, sr = librosa.load(str(path), sr=22050, mono=True)
    dur = len(y) / sr
    if dur <= length:
        return 0.0, round(dur, 2), 0.0

    hop = sr // 2  # 0.5s 分辨率
    if metric == "onset":
        env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    else:  # rms
        env = librosa.feature.rms(y=y, hop_length=hop)[0]
    t = np.arange(len(env)) * hop / sr
    win_bins = max(1, int(length / (hop / sr)))
    lo = int(margin / (hop / sr))
    hi = len(env) - win_bins - int(margin / (hop / sr))
    best, bi = -1.0, max(lo, 0)
    for i in range(max(lo, 0), max(hi, lo + 1)):
        m = float(env[i:i + win_bins].mean())
        if m > best:
            best, bi = m, i
    start = min(float(t[bi]), max(0.0, dur - length))
    return round(start, 2), round(dur, 2), round(best, 4)


def cut(src: Path, start: float, length: float, dst: Path, fade_in: float, fade_out: float) -> None:
    af = []
    if fade_in > 0:
        af.append(f"afade=t=in:st=0:d={fade_in}")
    if fade_out > 0 and length > fade_out:
        af.append(f"afade=t=out:st={length - fade_out}:d={fade_out}")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-ss", str(start), "-t", str(length), "-i", str(src)]
    if af:
        cmd += ["-af", ",".join(af)]
    if dst.suffix.lower() == ".wav":
        cmd += ["-acodec", "pcm_s16le", "-ar", "48000", "-ac", "2"]
    else:  # mp3 / m4a 等走 lame（默认按 mp3）
        cmd += ["-codec:a", "libmp3lame", "-q:a", "2"]
    cmd.append(str(dst))
    subprocess.run(cmd, check=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="挑长音频最宏伟/最律动的 N 秒窗口并裁出（afade）")
    ap.add_argument("inputs", nargs="+", help="输入音频文件（≥1）")
    ap.add_argument("-l", "--length", type=float, default=45.0, help="窗口秒数（默认 45）")
    ap.add_argument("-o", "--out", help="输出路径（仅单输入；扩展名定 wav/mp3）")
    ap.add_argument("-d", "--out-dir", help="输出目录（多输入必填；名=<stem>.win<L>s.<ext>）")
    ap.add_argument("--formats", default="wav", help="--out-dir 模式输出格式，逗号分隔（默认 wav，可 wav,mp3）")
    ap.add_argument("--margin", type=float, default=6.0, help="搜索时避开的头尾秒数（默认 6）")
    ap.add_argument("--fade-in", type=float, default=1.0, help="淡入秒（默认 1.0）")
    ap.add_argument("--fade-out", type=float, default=1.5, help="淡出秒（默认 1.5）")
    ap.add_argument("--metric", choices=["rms", "onset"], default="rms", help="挑窗指标（默认 rms=最满/最响）")
    ap.add_argument("--start", type=float, default=None, help="强制窗口起点秒（跳过自动挑）")
    ap.add_argument("--dry-run", action="store_true", help="只挑窗不裁切")
    ap.add_argument("--json", action="store_true", help="把挑窗结果以 JSON 打到 stdout")
    args = ap.parse_args()

    inputs = [Path(p).expanduser() for p in args.inputs]
    for p in inputs:
        if not p.exists():
            sys.exit(f"ERROR: 输入不存在: {p}")
    if len(inputs) > 1 and not args.out_dir:
        sys.exit("ERROR: 多输入必须用 --out-dir")
    if args.out and args.out_dir:
        sys.exit("ERROR: --out 与 --out-dir 二选一")
    fmts = [f.strip().lstrip(".") for f in args.formats.split(",") if f.strip()]

    results = []
    for p in inputs:
        if args.start is not None:
            start, dur, score = args.start, None, 0.0
        else:
            start, dur, score = pick_window(p, args.length, args.margin, args.metric)
        length = args.length if (dur is None or dur > args.length) else dur
        rec = {"input": str(p), "start": start, "length": round(length, 2),
               "duration": dur, "metric": args.metric, "score": score, "outputs": []}

        if not args.dry_run:
            if args.out:
                outs = [Path(args.out).expanduser()]
            else:
                d = Path(args.out_dir).expanduser()
                d.mkdir(parents=True, exist_ok=True)
                outs = [d / f"{p.stem}.win{int(round(length))}s.{ext}" for ext in fmts]
            for dst in outs:
                cut(p, start, length, dst, args.fade_in, args.fade_out)
                rec["outputs"].append(str(dst))
                print(f"OK {dst} (start={start}s len={round(length,2)}s metric={args.metric})", file=sys.stderr)
        else:
            print(f"DRY {p.name}: start={start}s len={round(length,2)}s "
                  f"metric={args.metric} score={score} (dur={dur}s)", file=sys.stderr)
        results.append(rec)

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
