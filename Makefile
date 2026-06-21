.PHONY: help status status-all new-episode render audio post deliver compliance lint ledger verify check-bible

EP ?= E01
EP_DIR := $(firstword $(wildcard episodes/$(EP)_*))

help:
	@echo "BODHI 单集流水线"
	@echo ""
	@echo "  make new-episode SLUG=九色鹿 ID=E02 TIER=Standard DURATION=12"
	@echo "       创建新一集骨架 episodes/E02_九色鹿/"
	@echo ""
	@echo "  make EP=E01 status      — 显示该集各阶段产物完成度"
	@echo "  make EP=E01 lint        — 校验 shot list / prompt / 剧本一致性"
	@echo "  make EP=E01 render      — 跑视频生成（cinematographer 串行抽卡）"
	@echo "  make EP=E01 audio       — 跑配音 + Foley + 环境 + 配乐"
	@echo "  make EP=E01 post        — Resolve 剪辑 + 调色 + 字幕（人工辅助）"
	@echo "  make EP=E01 deliver     — 多版本派发（B 站 / 短视频 / Marginalia）"
	@echo "  make EP=E01 compliance  — 生成 AIGC 备案材料"
	@echo ""
	@echo "  make ledger EP=E01      — 单集账本汇总"
	@echo "  make verify [EP=E01] [STRICT=1]  — 核对 manifest/runs sha 与文件实际状态"
	@echo "  make status-all         — 全集状态总览"
	@echo "  make check-bible        — 校验 series-bible / episodes / style-guide 一致性"

status-all:
	@jq -r '.[] | "\(.id) \t\(.status)\t¥\(.budget_cap_cny)\t\(.title)"' series/episodes.json

status:
	@test -n "$(EP_DIR)" || { echo "no episode dir found for $(EP)"; exit 2; }
	@echo "Episode: $(EP) → $(EP_DIR)"
	@echo "------------------------------------------------------------"
	@printf "  原典:        %s\n"   "$$(test -f $(EP_DIR)/00_原典.md && echo OK || echo -)"
	@printf "  白话故事:     %s\n"  "$$(test -f $(EP_DIR)/01_白话故事.md && echo OK || echo -)"
	@printf "  beat sheet:  %s\n"   "$$(test -f $(EP_DIR)/02_beat-sheet.md && echo OK || echo -)"
	@printf "  角色画像:     %s\n"  "$$(test -f $(EP_DIR)/03a_角色画像.md && echo OK || echo -)"
	@printf "  关系图谱:     %s\n"  "$$(test -f $(EP_DIR)/03b_人物关系图谱.md && echo OK || echo -)"
	@printf "  分场大纲:     %s\n"  "$$(test -f $(EP_DIR)/03c_分场大纲.md && echo OK || echo -)"
	@printf "  主题动机:     %s\n"  "$$(test -f $(EP_DIR)/03d_主题动机表.md && echo OK || echo -)"
	@printf "  完整剧本:     %s\n"  "$$(test -f $(EP_DIR)/03_完整剧本.md && echo OK || echo -)"
	@printf "  分镜头脚本:   %s\n"  "$$(test -f $(EP_DIR)/04a_分镜头脚本.md && echo OK || echo -)"
	@printf "  shot list:   %s\n"   "$$(test -f $(EP_DIR)/04_shot-list/_meta.json && echo OK || echo -)"
	@printf "  prompts:     %s\n"   "$$(test -d $(EP_DIR)/05_video-prompts && ls $(EP_DIR)/05_video-prompts/*.json 2>/dev/null | wc -l || echo 0)"
	@printf "  raw 镜数:    %s\n"   "$$(test -d $(EP_DIR)/raw && ls $(EP_DIR)/raw/*.mp4 2>/dev/null | wc -l || echo 0)"
	@printf "  cuts 选定:    %s\n"  "$$(test -f $(EP_DIR)/cuts/select.json && echo OK || echo -)"
	@printf "  audio 5 轨:  %s\n"   "$$(test -f $(EP_DIR)/audio/master.wav && echo OK || echo -)"
	@printf "  final:       %s\n"   "$$(test -f $(EP_DIR)/final/$(EP)_master.mp4 && echo OK || echo -)"
	@printf "  deliverables: %s\n"  "$$(test -d $(EP_DIR)/deliverables && ls $(EP_DIR)/deliverables 2>/dev/null | wc -l || echo 0)"
	@printf "  compliance:  %s\n"   "$$(test -f $(EP_DIR)/compliance/manifest.json && echo OK || echo -)"

new-episode:
	@test -n "$(SLUG)" -a -n "$(ID)" || { echo "usage: make new-episode SLUG=<slug> ID=E0N [TIER=Standard] [DURATION=10]"; exit 2; }
	python3 scripts/new_episode.py "$(ID)" "$(SLUG)" \
		--tier "$(or $(TIER),Standard)" --duration "$(or $(DURATION),10)"

lint:
	@test -n "$(EP_DIR)" || { echo "no episode dir for $(EP)"; exit 2; }
	scripts/bodhi lint "$(EP)"

render:
	@test -n "$(EP_DIR)" || { echo "no episode dir for $(EP)"; exit 2; }
	@test -f "$(EP_DIR)/04_shot-list/_meta.json" || { echo "missing 04_shot-list/_meta.json (director 还没出 shot list)"; exit 2; }
	@if [ -z "$(SHOTS)" ] && [ -z "$(FROM)" ]; then \
		echo "用法："; \
		echo "  make EP=$(EP) render SHOTS=M07,M08         # 单/多镜"; \
		echo "  make EP=$(EP) render FROM=M07 TO=M73        # 区间"; \
		echo "  附加 DRY=1 只打印命令；FF_ONLY=1 只生 first-frame；SKIP_FF=1 跳过 first-frame"; \
		exit 2; \
	fi
	scripts/chain_render.py --ep $(EP) \
		$(if $(SHOTS),--shots $(SHOTS),) \
		$(if $(FROM),--from $(FROM) --to $(TO),) \
		$(if $(DRY),--dry-run,) \
		$(if $(FF_ONLY),--only-first-frame,) \
		$(if $(SKIP_FF),--skip-first-frame,) \
		$(if $(DURATION),--duration $(DURATION),) \
		--continue-on-error

audio:
	@test -n "$(EP_DIR)" || { echo "no episode dir for $(EP)"; exit 2; }
	@echo "→ 配音 / 旁白 / Foley / 环境 / 配乐 阶段非全自动；按 skill bodhi-sound（配乐见 §10）推进"
	@echo "  配音入口（按 shot 一键，走 bodhi-run）："
	@echo "    scripts/bodhi tts $(EP).<SHOT> [--kind dx|vo]"
	@echo "  配乐入口：bodhi-run --stage music-gen（Suno 默认通道）+ scripts/music_window.py 挑窗"

post:
	@echo "→ 剪辑 / 调色 / 字幕 阶段在 DaVinci Resolve 进行（半自动）"
	@echo "  导入 raw/ + audio/master.wav 后按 skill bodhi-post 推进"
	@echo "  ffmpeg 自动派发由 'make deliver' 处理"

deliver:
	@test -n "$(EP_DIR)" || { echo "no episode dir for $(EP)"; exit 2; }
	@test -f "$(EP_DIR)/final/$(EP)_master.mp4" || { echo "missing final/$(EP)_master.mp4"; exit 2; }
	python3 scripts/deliver.py "$(EP_DIR)" "$(EP)"

compliance:
	@test -n "$(EP_DIR)" || { echo "no episode dir for $(EP)"; exit 2; }
	python3 scripts/compliance_pack.py "$(EP_DIR)" "$(EP)"

ledger:
	scripts/bodhi ledger "$(EP)"

verify:
	scripts/bodhi verify $(if $(EP),$(EP),) $(if $(STRICT),--strict,)

check-bible:
	@jq empty series/series-bible.json
	@jq empty series/episodes.json
	@test -f series/style-guide.md
	@echo "✓ series/* 文件 JSON 与文件存在性 OK"
