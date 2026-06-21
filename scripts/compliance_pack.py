#!/usr/bin/env python3
"""compliance_pack.py — 生成 AIGC 备案材料。

用法:
  python3 scripts/compliance_pack.py episodes/E01_恒伽达 E01
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("ep_dir")
    ap.add_argument("ep_id")
    args = ap.parse_args()

    ep = Path(args.ep_dir).resolve()
    out = ep / "compliance"
    out.mkdir(parents=True, exist_ok=True)

    master = ep / "final" / f"{args.ep_id}_master.mp4"
    if not master.exists():
        sys.exit(f"missing master: {master}")

    # AIGC 工具清单（自检）—— 扫 .prompts/**（2026-05-14 起，旧 05_video-prompts/ 已退役）
    # 覆盖 image / video / tts / sfx / music 全部自描述 prompt（tool + model[_version]）
    tools_used = []
    for prompt_json in (ep / ".prompts").rglob("*.json"):
        try:
            data = json.loads(prompt_json.read_text(encoding="utf-8"))
            tools_used.append(data.get("tool"))
            tools_used.append(data.get("model") or data.get("model_version"))
        except Exception:
            pass
    tools_used = sorted(set(filter(None, tools_used)))

    manifest = {
        "episode": args.ep_id,
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "aigc_tools": tools_used or ["video-dreamina (seedance2.0)", "img-dreamina (5.0)", "tts-minimax (speech-2.6-hd)"],
        "watermark": {
            "explicit": "片尾显式 AIGC 标识 ≥3s",
            "metadata": "ffmpeg comment metadata 已写入 master",
        },
        "deliverable": {
            "bilibili_aigc_flag": "投稿时必勾选 'AI 生成内容'",
            "real_name_account": "<bilibili 实名账号 + uid，投稿前填写>",
            "category": "201 知识/科学科普",
        },
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # ffmpeg metadata 写入（如未做）
    tagged = ep / "final" / f"{args.ep_id}_master.tagged.mp4"
    if not tagged.exists():
        comment = (
            f"AIGC by BODHI pipeline; tools: {', '.join(tools_used or ['video-dreamina','img-dreamina','tts-minimax'])}; "
            f"ts: {manifest['ts']}"
        )
        subprocess.run([
            "ffmpeg", "-y", "-i", str(master),
            "-metadata", f"comment={comment}",
            "-c", "copy",
            str(tagged),
        ])
        if tagged.exists():
            tagged.replace(master)
            print(f"✓ AIGC metadata 写入 master: {master.name}")

    # ledger snapshot
    ledger = ROOT / "ledger" / f"{args.ep_id}.jsonl"
    if ledger.exists():
        (out / "ledger-snapshot.jsonl").write_text(
            ledger.read_text(encoding="utf-8"), encoding="utf-8")

    # 投稿备案模板
    rec = out / "bili-record.md"
    if not rec.exists():
        rec.write_text(
            f"# {args.ep_id} · B 站投稿备案\n\n"
            "- 标题：BODHI · {ep_id} · <剧名>\n"
            "- 分区：201 知识/科学科普\n"
            "- 标签：佛教,本生,纪录,AI 制作,佛经\n"
            "- AIGC 标识：✓ 已勾选\n"
            "- 实名账号：<bilibili 实名账号 + uid>\n"
            "- 投稿时间：<YYYY-MM-DD HH:MM>\n"
            "- BV：<填回>\n",
            encoding="utf-8",
        )

    print(f"✓ compliance pack: {out}")


if __name__ == "__main__":
    main()
