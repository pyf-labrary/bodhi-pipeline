#!/usr/bin/env python3
"""gen_continuity — roll up 04_shot-list/S*.json continuity_anchors into a single
episodes/<ep>/continuity.json.

This is the **source of truth** DP must read when writing prompts; the
blocking sheets remain the authoring surface. If the sheets ever diverge
from continuity.json, the lint flags it.

Output structure:
{
  "_meta": {episode, generated_at, source: "04_shot-list/S*.json"},
  "by_scene": {
    "S01": {costume_state: {...}, props: [...], character_state: {...}},
    ...
  },
  "by_character": {
    "恒伽达": [
      {scene: "S01", costume: "...", state: "..."},
      {scene: "S02", costume: "...", state: "..."}
    ],
    ...
  }
}

Usage:
  python scripts/gen/gen_continuity.py episodes/E01_恒伽达
  python scripts/gen/gen_continuity.py episodes/E01_恒伽达 --check  # diff vs existing, exit 1 if drifted
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent


def build(blocking_dir: Path, episode: str) -> dict:
    by_scene: dict[str, dict] = {}
    by_char: dict[str, list[dict]] = {}
    for sheet in sorted(blocking_dir.glob("S*.json")):
        with sheet.open() as f:
            sd = json.load(f)
        scene_id = sd.get("scene_id", sheet.stem)
        anchors = sd.get("continuity_anchors") or {}
        by_scene[scene_id] = {
            "scene_name": sd.get("scene_name", ""),
            "time_of_day": sd.get("time_of_day", ""),
            "location_lock": sd.get("location_lock", ""),
            "light_motivation": sd.get("light_motivation", ""),
            "costume_state": anchors.get("costume_state", {}),
            "props": anchors.get("props", []),
            "character_state": anchors.get("character_state", {}),
        }
        for char, costume in (anchors.get("costume_state") or {}).items():
            by_char.setdefault(char, []).append({
                "scene": scene_id,
                "costume": costume,
                "state": (anchors.get("character_state") or {}).get(char, ""),
            })
    return {
        "_meta": {
            "episode": episode,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": "04_shot-list/S*.json",
            "regenerate_with": "python scripts/gen/gen_continuity.py episodes/<ep>",
        },
        "by_scene": by_scene,
        "by_character": by_char,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("episode_dir")
    ap.add_argument("--check", action="store_true",
                    help="diff against existing continuity.json; exit 1 if drifted")
    args = ap.parse_args()

    ep = (REPO / args.episode_dir).resolve()
    blocking_dir = ep / "04_shot-list"
    if not blocking_dir.is_dir():
        sys.exit(f"not found: {blocking_dir}")

    out_path = ep / "continuity.json"
    new = build(blocking_dir, ep.name)

    if args.check:
        if not out_path.exists():
            print(f"ERROR: {out_path} missing — run without --check first")
            return 1
        with out_path.open() as f:
            old = json.load(f)
        new_clone = dict(new)
        new_clone["_meta"] = old.get("_meta", {})  # ignore generated_at drift
        if old != new_clone:
            print(f"DRIFT: {out_path} differs from blocking sheets")
            return 1
        print(f"OK: {out_path} matches blocking sheets")
        return 0

    with out_path.open("w") as f:
        json.dump(new, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"wrote {out_path.relative_to(REPO)}")
    print(f"  scenes: {len(new['by_scene'])}")
    print(f"  characters: {len(new['by_character'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
