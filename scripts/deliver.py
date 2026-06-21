#!/usr/bin/env python3
"""deliver.py — 从 master 派发到 B 站 / 短视频 / Marginalia 三个版本。

用法:
  python3 scripts/deliver.py episodes/E01_恒伽达 E01
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


def run(cmd: list[str]) -> None:
    print("→", " ".join(cmd[:8]) + (" ..." if len(cmd) > 8 else ""))
    r = subprocess.run(cmd)
    if r.returncode != 0:
        sys.exit(f"failed: {' '.join(cmd[:3])}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("ep_dir")
    ap.add_argument("ep_id")
    ap.add_argument("--short-start", default="00:00:30",
                    help="短视频版裁剪起点（默认 30s 后）")
    ap.add_argument("--short-len", default="60", help="短视频长度秒")
    args = ap.parse_args()

    ep = Path(args.ep_dir).resolve()
    master = ep / "final" / f"{args.ep_id}_master.mp4"
    if not master.exists():
        sys.exit(f"missing {master}")

    srt = ep / "final" / f"{args.ep_id}_subs.srt"

    # B 站版
    bili = ep / "deliverables" / "bilibili" / f"{args.ep_id}_bili.mp4"
    bili.parent.mkdir(parents=True, exist_ok=True)
    run([
        "ffmpeg", "-y", "-i", str(master),
        "-c:v", "libx264", "-profile:v", "high", "-level", "4.0",
        "-preset", "slow", "-b:v", "8M", "-maxrate", "10M", "-bufsize", "16M",
        "-c:a", "aac", "-b:a", "320k",
        "-movflags", "+faststart",
        str(bili),
    ])

    # 短视频版（9:16 + 字幕烧录）
    short = ep / "deliverables" / "short" / f"{args.ep_id}_short_v.mp4"
    short.parent.mkdir(parents=True, exist_ok=True)
    vf_chain = "crop=ih*9/16:ih,scale=1080:1920"
    if srt.exists():
        vf_chain += (
            f",subtitles={srt}:force_style="
            "'FontName=Source Han Serif CN,FontSize=48,"
            "PrimaryColour=&HFFFFFF&,Outline=2,Shadow=1'"
        )
    run([
        "ffmpeg", "-y", "-i", str(master),
        "-ss", args.short_start, "-t", args.short_len,
        "-vf", vf_chain,
        "-c:v", "libx264", "-crf", "19", "-preset", "slow",
        "-c:a", "aac", "-b:a", "192k",
        str(short),
    ])

    # Marginalia 草稿（需要 BV 后填）
    marg = ep / "deliverables" / "marginalia" / f"{args.ep_id}_post.md"
    marg.parent.mkdir(parents=True, exist_ok=True)
    marg.write_text(
        "---\n"
        "layout: video\n"
        f"title: \"BODHI · {args.ep_id} · <剧名>\"\n"
        "date: <YYYY-MM-DD>\n"
        "bvid: <BV...>\n"
        "source: <经名>\n"
        "duration: \"10:00\"\n"
        "tags: [bodhi, 佛经, 本生]\n"
        "---\n"
        "<本集梗概 80 字>\n",
        encoding="utf-8",
    )

    # 拷贝封面（如已有）
    thumb = ep / "final" / f"{args.ep_id}_thumbnail.jpg"
    if thumb.exists():
        shutil.copy(thumb, ep / "deliverables" / "bilibili" / f"{args.ep_id}_bili.cover.jpg")

    print(f"\n✓ deliverables ready: {ep / 'deliverables'}")


if __name__ == "__main__":
    main()
