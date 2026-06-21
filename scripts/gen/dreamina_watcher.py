#!/usr/bin/env python3
"""dreamina_watcher — poll any 'querying' Dreamina submit_id in
_logs/dreamina_tasks.jsonl and act on completion.

Behavior:
- For each task with status='querying': run `dreamina query_result --submit_id`.
- success → download to <out_dir>, set status='success', record image path.
- failed  → set status='failed' + reason; if retry_count < max_retry, attempt
            prompt shortening (trim to 1200 chars + drop banned phrases) and
            re-submit, recording new submit_id with retry_count+1.

Usage:
  # one-shot pass
  python scripts/gen/dreamina_watcher.py episodes/E01_恒伽达
  # daemon mode: poll every N seconds
  python scripts/gen/dreamina_watcher.py episodes/E01_恒伽达 --watch 30
  # add a task by hand (useful for ad-hoc submits)
  python scripts/gen/dreamina_watcher.py episodes/E01_恒伽达 --enqueue \
      --shot M07 --submit-id <id> --mode image2image \
      --prompt-hash <h> --out 04b_keyframes/S02/M07.png

Task record schema (one JSON object per line in _logs/dreamina_tasks.jsonl):
{
  "ts": iso8601,
  "shot": "M07",
  "mode": "image2image" | "text2image" | "image2video" | "multimodal2video",
  "submit_id": "...",
  "anchor": "characters/.../base.png" or "",
  "prompt_hash": "sha256-12hex",
  "prompt": "..." (full prompt, kept for re-submit on failure),
  "out": "04b_keyframes/S02/M07.png",
  "status": "querying" | "success" | "failed",
  "retry_count": 0,
  "reason": "" (filled when failed),
  "image_path": "" (filled when success)
}
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
MAX_RETRY = 2
TRIM_TARGET = 1200


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_tasks(ledger: Path) -> list[dict]:
    if not ledger.exists():
        return []
    out: list[dict] = []
    for line in ledger.read_text().splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def write_tasks(ledger: Path, tasks: list[dict]) -> None:
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("w") as f:
        for t in tasks:
            f.write(json.dumps(t, ensure_ascii=False) + "\n")


def run_dreamina(args: list[str]) -> dict:
    cp = subprocess.run(["dreamina", *args], check=False, text=True,
                        capture_output=True)
    if cp.returncode != 0:
        return {"_error": f"exit {cp.returncode}", "stderr": cp.stderr,
                "stdout": cp.stdout}
    try:
        return json.loads(cp.stdout)
    except json.JSONDecodeError:
        return {"_error": "non-JSON", "stdout": cp.stdout}


def shorten_prompt(p: str, banned: list[str]) -> str:
    """Aggressive shortening for retry: drop banned phrases, hard truncate."""
    out = p
    for b in banned:
        out = out.replace(b, "")
    out = re.sub(r"\bABSOLUTELY\s*", "", out, flags=re.IGNORECASE)
    out = re.sub(r"\([^)]*\bNOT\b[^)]*\)", "", out, flags=re.IGNORECASE)
    out = re.sub(r"  +", " ", out)
    if len(out) > TRIM_TARGET:
        out = out[:TRIM_TARGET].rsplit(".", 1)[0] + "."
    return out


def load_banned() -> list[str]:
    vp = REPO / "series" / "prompt-vocabulary.json"
    if not vp.exists():
        return []
    vocab = json.loads(vp.read_text())
    flat: list[str] = []
    for v in vocab["banned_words"].values():
        if isinstance(v, list):
            flat.extend(v)
        elif isinstance(v, dict):
            flat.extend(v.get("tokens", []))
    return flat


def query_one(task: dict, ep_dir: Path, banned: list[str]) -> dict:
    sid = task.get("submit_id")
    if not sid:
        task["status"] = "failed"
        task["reason"] = "no submit_id"
        return task
    out_path = (ep_dir / task["out"]) if not Path(task["out"]).is_absolute() \
        else Path(task["out"])
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="dreamina-watch-") as tmp:
        body = run_dreamina([
            "query_result", f"--submit_id={sid}", f"--download_dir={tmp}"
        ])
        if body.get("_error"):
            task["reason"] = f"query failed: {body.get('_error')}"
            return task  # leave querying, transient
        status = body.get("gen_status")
        if status == "success":
            images = (body.get("result_json") or {}).get("images") or []
            if images:
                src = Path(images[0]["path"])
                src.replace(out_path)
                task["status"] = "success"
                task["image_path"] = str(out_path.relative_to(REPO)) \
                    if out_path.is_relative_to(REPO) else str(out_path)
                task["completed_at"] = now_iso()
            else:
                task["status"] = "failed"
                task["reason"] = "success but no images in payload"
        elif status in {"failed", "fail"}:
            reason = (body.get("result_json") or {}).get("fail_reason") or "unknown"
            task["status"] = "failed"
            task["reason"] = str(reason)
        # else: still in queue/processing → leave as querying
    return task


def maybe_retry(task: dict, banned: list[str]) -> dict | None:
    """If task failed and retry_count < MAX_RETRY, re-submit with a shortened
    prompt and return a NEW task record. Otherwise return None."""
    if task.get("status") != "failed":
        return None
    rc = task.get("retry_count", 0)
    if rc >= MAX_RETRY:
        return None
    mode = task.get("mode")
    full_prompt = task.get("prompt", "")
    if not full_prompt:
        return None
    short = shorten_prompt(full_prompt, banned)
    if short == full_prompt:
        return None  # nothing to shorten

    args: list[str]
    if mode == "text2image":
        args = ["text2image", f"--prompt={short}", "--ratio=16:9",
                "--model_version=5.0", "--resolution_type=2k"]
    elif mode == "image2image":
        anchor = task.get("anchor") or ""
        if not anchor:
            return None
        anchor_path = (REPO / anchor) if not Path(anchor).is_absolute() else Path(anchor)
        if not anchor_path.is_file():
            return None
        args = ["image2image", f"--images={anchor_path}", f"--prompt={short}",
                "--ratio=16:9", "--model_version=5.0", "--resolution_type=2k"]
    else:
        return None  # video retries are caller's responsibility (cost too high to auto)

    body = run_dreamina(args)
    new_sid = body.get("submit_id")
    if not new_sid:
        return None
    return {
        "ts": now_iso(),
        "shot": task["shot"],
        "mode": mode,
        "submit_id": new_sid,
        "anchor": task.get("anchor", ""),
        "prompt_hash": hashlib.sha256(short.encode()).hexdigest()[:12],
        "prompt": short,
        "out": task["out"],
        "status": "querying",
        "retry_count": rc + 1,
        "reason": "",
        "image_path": "",
        "_parent_submit_id": task["submit_id"],
    }


def pass_once(ep_dir: Path) -> tuple[int, int, int]:
    ledger = ep_dir / "_logs" / "dreamina_tasks.jsonl"
    tasks = load_tasks(ledger)
    if not tasks:
        return (0, 0, 0)
    banned = load_banned()
    n_succ = n_fail = n_retry = 0
    new_tasks: list[dict] = list(tasks)
    for i, t in enumerate(tasks):
        if t.get("status") != "querying":
            continue
        updated = query_one(dict(t), ep_dir, banned)
        new_tasks[i] = updated
        if updated.get("status") == "success":
            n_succ += 1
        elif updated.get("status") == "failed":
            n_fail += 1
            retry = maybe_retry(updated, banned)
            if retry:
                new_tasks.append(retry)
                n_retry += 1
    write_tasks(ledger, new_tasks)
    return (n_succ, n_fail, n_retry)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("episode_dir")
    ap.add_argument("--watch", type=int, default=0,
                    help="poll interval seconds; 0 = single pass")
    ap.add_argument("--enqueue", action="store_true",
                    help="append a single task record (provide --shot/--submit-id/...)")
    ap.add_argument("--shot")
    ap.add_argument("--submit-id", dest="submit_id")
    ap.add_argument("--mode")
    ap.add_argument("--anchor", default="")
    ap.add_argument("--prompt", default="")
    ap.add_argument("--out")
    args = ap.parse_args()

    ep_dir = (REPO / args.episode_dir).resolve()
    if not ep_dir.is_dir():
        sys.exit(f"not found: {ep_dir}")

    if args.enqueue:
        if not (args.shot and args.submit_id and args.mode and args.out):
            sys.exit("--enqueue needs --shot --submit-id --mode --out")
        ledger = ep_dir / "_logs" / "dreamina_tasks.jsonl"
        ledger.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "ts": now_iso(),
            "shot": args.shot,
            "mode": args.mode,
            "submit_id": args.submit_id,
            "anchor": args.anchor,
            "prompt_hash": hashlib.sha256(args.prompt.encode()).hexdigest()[:12],
            "prompt": args.prompt,
            "out": args.out,
            "status": "querying",
            "retry_count": 0,
            "reason": "",
            "image_path": "",
        }
        with ledger.open("a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"enqueued {args.shot} submit_id={args.submit_id}")
        return 0

    if args.watch > 0:
        print(f"watching {ep_dir}/_logs/dreamina_tasks.jsonl every {args.watch}s "
              "(Ctrl-C to stop)")
        while True:
            s, f, r = pass_once(ep_dir)
            if s or f or r:
                print(f"[{now_iso()}] +{s} success / +{f} failed / +{r} retried")
            time.sleep(args.watch)
    else:
        s, f, r = pass_once(ep_dir)
        print(f"pass: {s} success / {f} failed / {r} retried")
    return 0


if __name__ == "__main__":
    sys.exit(main())
