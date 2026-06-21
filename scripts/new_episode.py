#!/usr/bin/env python3
"""new_episode.py — 创建一集骨架。

用法:
  python3 scripts/new_episode.py E07 鹿王 --tier Standard --duration 12
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EPISODES_JSON = ROOT / "series" / "episodes.json"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("id", help="集号，如 E07 / E07a")
    ap.add_argument("slug", help="剧名汉字 slug，如 鹿王")
    ap.add_argument("--tier", default="Standard",
                    choices=["Lean", "Standard", "Premium", "Special"])
    ap.add_argument("--duration", type=int, default=10, help="目标分钟")
    ap.add_argument("--source", default="", help="原典出处")
    ap.add_argument("--logline", default="", help="一句话剧情")
    args = ap.parse_args()

    ep_dir = ROOT / "episodes" / f"{args.id}_{args.slug}"
    if ep_dir.exists():
        raise SystemExit(f"已存在: {ep_dir}")

    # 注：镜头 prompt 目录 .prompts/<scene>/ 由 bodhi-run 按场自动创建，不在此预建
    #（旧 05_video-prompts/ 已于 2026-05-14 退役）。
    for sub in [
        "", "raw", "cuts",
        "audio/dx", "audio/nx", "audio/fx", "audio/ax", "audio/mx",
        "final", "deliverables/bilibili", "deliverables/short", "deliverables/marginalia",
        "compliance",
    ]:
        (ep_dir / sub).mkdir(parents=True, exist_ok=True)

    # 文档骨架（新分工，2026-05-07；v4.3 起 shot list 拆成 per-scene 目录）
    # 编剧产出 8 件：00 / 01 / 02 / 03a / 03b / 03c / 03d / 03（完整剧本，不分镜）
    # 导演产出 2 件：04a_分镜头脚本.md + 04_shot-list/（_meta.json + S0X.json 每场一个）
    # 声音指导产出：06_audio-script.md
    (ep_dir / "00_原典.md").write_text(
        f"# {args.id} · {args.slug} · 原典\n\n"
        f"出处：{args.source or '<待 screenwriter 补>'}\n\n"
        "## 原文摘抄\n\n"
        "<经文片段>\n\n"
        "## 戏剧化加工说明\n\n"
        "- 加工 1：…\n",
        encoding="utf-8",
    )
    (ep_dir / "01_白话故事.md").write_text(
        f"# {args.id} · {args.slug} · 白话故事（treatment）\n\n"
        "<待 screenwriter 撰写，1500–2500 字；散文 / 第三人称 / 不写镜头>\n",
        encoding="utf-8",
    )
    (ep_dir / "02_beat-sheet.md").write_text(
        f"# {args.id} · {args.slug} · Beat Sheet\n\n"
        "| # | beat | 时长 | 内容 | 情绪曲线 |\n"
        "|---|---|---|---|---|\n"
        "| 1 | Teaser / 钩子 | 0:00–0:45 |  | ↑ 好奇 |\n"
        "| 2 | 设定 | 0:45–2:30 |  | → 平 |\n"
        "| 3 | 触发 | 2:30–4:00 |  | ↗ |\n"
        "| 4 | 试炼 | 4:00–7:30 |  | ↘ |\n"
        "| 5 | 顿悟 | 7:30–9:00 |  | ↑ |\n"
        "| 6 | 偈语 + 下集钩 | 9:00–10:00 |  | ↗ |\n",
        encoding="utf-8",
    )
    (ep_dir / "03a_角色画像.md").write_text(
        f"# {args.id} · {args.slug} · 角色画像\n\n"
        "<每个出场角色一段：身份/阶位/原典依据/目标/阻力/声音风格/弧线/关键决定时刻/lock 引用/易混淆点>\n",
        encoding="utf-8",
    )
    (ep_dir / "03b_人物关系图谱.md").write_text(
        f"# {args.id} · {args.slug} · 人物关系图谱\n\n"
        "```mermaid\ngraph TD\n  <Node A> -->|关系| <Node B>\n```\n\n"
        "## 阶位 / 空间关系说明\n\n"
        "<每条边的阶位 / 上下行 / 横向>\n",
        encoding="utf-8",
    )
    (ep_dir / "03c_分场大纲.md").write_text(
        f"# {args.id} · {args.slug} · 分场大纲\n\n"
        "| # | 场名 | 场景 | 时间 | 出场人物 | 戏剧冲突 | 进点 | 出点 | 时长 |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
        "| S01 |  |  |  |  |  |  |  |  |\n"
        "| ... |  |  |  |  |  |  |  |  |\n",
        encoding="utf-8",
    )
    (ep_dir / "03d_主题动机表.md").write_text(
        f"# {args.id} · {args.slug} · 主题动机表\n\n"
        "## 视觉动机\n- \n\n## 音乐动机\n- \n\n## 叙事动机\n- \n",
        encoding="utf-8",
    )
    (ep_dir / "03_完整剧本.md").write_text(
        f"# {args.id} · {args.slug} · 完整剧本（master scene 格式）\n\n"
        "> 编剧最终交付。**不分镜**——分镜归导演。每场 `## 场景 N · 名 · 时间`，"
        "段落分隔写动作描述与对白，括号 parenthetical 写音效注记。\n\n"
        "## 场景 1 · <场名> · <时间>\n\n"
        "<动作描述段>\n\n"
        "**<角色名>**\n<对白>\n",
        encoding="utf-8",
    )
    (ep_dir / "04a_分镜头脚本.md").write_text(
        f"# {args.id} · {args.slug} · 分镜头脚本（导演叙事化分镜）\n\n"
        "> 导演交付。每场拆 N 镜，每镜含：景别/机位/运镜/时长/戏核/声音 cue/转场。\n",
        encoding="utf-8",
    )
    (ep_dir / "04_shot-list").mkdir(exist_ok=True)
    (ep_dir / "04_shot-list" / "_meta.json").write_text(
        json.dumps({
            "episode": args.id,
            "title": args.slug,
            "version": "v0.1",
            "target_duration_sec": args.duration * 60,
            "total_duration_sec": 0,
            "total_shots": 0,
            "asl": None,
            "scene_order": [],
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (ep_dir / "06_audio-script.md").write_text(
        f"# {args.id} · {args.slug} · 06 audio script (spotting list)\n\n"
        "> 声音指导交付。承接编剧对白旁白 + 导演 sound_cue 的最终时间码 / 轨道分配 / 真人 vs TTS 决策。\n",
        encoding="utf-8",
    )

    # ledger
    ledger = ROOT / "ledger" / f"{args.id}.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    if not ledger.exists():
        ledger.write_text(
            json.dumps({
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "stage": "init",
                "tool": "new_episode.py",
                "unit": "-",
                "cost_cny": 0,
                "meta": {"id": args.id, "slug": args.slug},
            }, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    # 写 episodes.json
    episodes = json.loads(EPISODES_JSON.read_text(encoding="utf-8"))
    if any(e["id"] == args.id for e in episodes):
        print(f"! episodes.json 已有 {args.id}，跳过更新")
    else:
        episodes.append({
            "id": args.id,
            "slug": args.slug,
            "source": args.source,
            "title": args.slug,
            "logline": args.logline,
            "duration_min": args.duration,
            "split": None,
            "budget_tier": args.tier,
            "budget_cap_cny": {"Lean": 1200, "Standard": 2500, "Premium": 5000, "Special": 8000}[args.tier],
            "actual_cost_cny": None,
            "status": "plan",
            "scheduled_air": None,
            "bvid": None,
            "depends_on": [],
            "notes": "",
        })
        EPISODES_JSON.write_text(
            json.dumps(episodes, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    print(f"✓ 集骨架创建: {ep_dir.relative_to(ROOT)}")
    print(f"  下一步：交给 screenwriter 写 00_原典.md / 01_白话故事.md / 02_beat-sheet.md / 03_完整剧本.md")


if __name__ == "__main__":
    main()
