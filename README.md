# bodhi-pipeline

> An end-to-end, resumable pipeline for producing **fully AI-generated short films** — a project CLI plus a read-only producer dashboard. Extracted from **BODHI**, a series of animated Buddhist-scripture short films made by one person with AI.

**🔗 Live dashboard demo:** https://dashboard.ssbx.site
A static, read-only snapshot of a finished 17-minute episode — 122 shots, 800+ generation records, with per-shot prompts, takes, costs, continuity and budget views.

> Note: the CLI help text and dashboard UI are in Chinese (the project's working language).

![The producer dashboard — overview](docs/img/dashboard-overview.jpg)
<sub>Overview: live budget, per-stage spend, episode plan and shot-completion at a glance. All screenshots below are the real, read-only public demo.</sub>

---

## What this is

bodhi-pipeline is the engineering spine behind a one-person AI film studio. It turns a pile of independently-generated AI clips into a traceable, resumable production:

- **`scripts/bodhi`** — the project CLI: per-shot/asset state machine, an append-only generation ledger, consistency `lint`, take selection, TTS, compliance packaging, and the web dashboard.
- **`scripts/bodhi-run`** — a single choke-point wrapper around *every* image / video / TTS generation call. It appends to `runs.jsonl` (prompt + refs + cost + output sha256), auto-numbers takes/versions, and routes to the right backend — so every generation is traceable and reproducible.
- **`scripts/bodhi-web/`** — a dependency-light (stdlib + Pillow) producer dashboard: 13 views over the project's own ledgers (shots, runs, budget, continuity, events, characters, scenes, audio…). Ships `export_static.py`, which freezes a running dashboard into a pure static, **read-only** site — that's exactly how the live demo above is built.
- **orchestration helpers** — multi-shot chain rendering, music window/stitch, Jianying (CapCut) project export, AIGC-compliance packaging, and episode scaffolding.

## What this is *not* (and what's deliberately excluded)

This repo is the **pipeline tooling**, not a turnkey generator. It does **not** ship:

- **The underlying generation CLIs.** `bodhi-run` shells out to external commands you supply and put on your `PATH` (or point to with `BODHI_BIN_DIR`): image (`img-openai`, `img-dreamina`, …), video (`video-dreamina`, …), TTS (`tts-*`), music, 3D. Those are thin wrappers over third-party model APIs and are out of scope here.
- **Any credentials.** No API keys, tokens, cookies, or secrets.
- **Film content.** No scripts, character art, audio, or video — you bring your own `episodes/`, `characters/`, `series/`.
- **A reverse-engineered "international" channel** and its browser-automation internals.

## Requirements

- **Python 3.10+** — `Pillow` (dashboard thumbnails); `librosa` + `numpy` (music window); `pyJianYingDraft` (optional, CapCut export).
- **`ffmpeg` / `ffprobe`** on `PATH`.
- **Your own generation CLIs** on `PATH` — see above. The wrapper only orchestrates them.

## Quickstart

```bash
# 1. scaffold a new episode skeleton
make new-episode ID=E01 SLUG=my-story TIER=Standard DURATION=12

# 2. every generation goes through the wrapper (auto take/version + ledger)
scripts/bodhi-run --stage video --shot E01.M01 -- \
    video-dreamina --prompt "…" --image first.png --out -

# 3. inspect state / ledger / consistency; pick the winning take
scripts/bodhi state E01
scripts/bodhi lint  E01
scripts/bodhi select E01.M01 3 --reason "best motion"

# 4. producer dashboard
scripts/bodhi web              # http://127.0.0.1:7788  (read-only)
scripts/bodhi web --rw         # enable edits (select / prompt / regen)

# 5. freeze a static, read-only public copy (no backend, no edit UI)
python3 scripts/bodhi-web/export_static.py ./_site
```

## The dashboard

`scripts/bodhi web` serves a local dashboard that reads the project's own ledgers directly — there is no separate database. Without `--rw` it is fully read-only; `--rw` enables in-place edits (take selection, prompt edits, regen triggers).

`export_static.py` crawls the read-only server and bakes a static site: it forces read-only, removes every edit affordance, bakes query endpoints (runs/events/search) into static JSON, vendors Tailwind locally, and copies **only** the media actually referenced by the API (so nothing sensitive leaks). The result is what you see at the live demo.

## Screenshots

A walk through the 13 views, all from the [live demo](https://dashboard.ssbx.site) of one finished 17-minute episode.

**Shots panel** — every shot as a card: chosen take, frame count, per-shot cost, and filter chips (missing prompt / has take / selected). The grid *is* the cut.

![Shots panel](docs/img/shots-panel.jpg)

**Characters** — the character library: each role's locked design, identity color palette, appearance count and continuity status.

![Characters](docs/img/characters.jpg)

**Continuity (场记)** — a per-scene script-supervisor sheet: location, lighting note, who's on screen, wardrobe and props, regenerated straight from the ledger.

![Continuity](docs/img/continuity.jpg)

**Budget** — running spend vs. cap, broken down by stage, by episode, and the most expensive shots.

![Budget](docs/img/budget.jpg)

**Run ledger** — the append-only `runs.jsonl`: every generation call with its episode, shot, stage, tool, output and cost.

![Run ledger](docs/img/run-ledger.jpg)

## Layout

```
scripts/
  bodhi                 project CLI (state / ledger / lint / select / tts / web …)
  bodhi-run             generation wrapper (runs.jsonl + take/version numbering)
  chain_render.py       multi-shot first-frame + video chaining
  compliance_pack.py    AIGC watermark + filing manifest
  deliver.py            master/delivery helper
  music_window.py       pick the best N-second window of a long track
  music_stitch.py       stitch cues into a full-length score
  build_jianying_episode.py   export a CapCut/剪映 project
  new_episode.py        episode scaffolding
  _lib/bodhi_lib.py     shared helpers (paths, ledger, state)
  gen/                  continuity + utility generators
  bodhi-web/            producer dashboard + static exporter
Makefile                top-level entry (render / status / lint / new-episode)
```

## License

[MIT](LICENSE).
