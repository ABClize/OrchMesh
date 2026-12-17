.DEFAULT_GOAL := help
.PHONY: help setup dev run check test test-dsh-upgrade test-platform-recovery benchmark-mcp

help:
	@printf '%s\n' \
	  'make setup  安装锁定依赖、准备 PostgreSQL 与按需沙盒镜像（首次/升级）' \
	  'make dev    启动前后端热更新；Ctrl+C 一起停止' \
	  'make run    构建页面并启动单服务；Ctrl+C 停止' \
	  'make check  Lint 与类型检查' \
	  'make test-dsh-upgrade  验证旧版 DSH 会话和中断恢复' \
	  'make test-platform-recovery  临时 PostgreSQL、DBOS 与跨版本故障接管（需 Docker）' \
	  'make benchmark-mcp  使用真实模型对照 MCP 加载方式（产生模型用量）' \
	  'make test   构建并运行确定性测试（真实模型验收另见文档）' \
	  '端口、初始账号和模型配置统一编辑根目录 .env。'

setup:
	uv sync --directory apps/server --locked
	npm --prefix apps/web ci
	npm --prefix apps/runtime ci --ignore-scripts
	@test -f .env || (umask 077; cp .env.example .env)
	uv run --directory apps/server orchmesh setup
	uv run --directory apps/server orchmesh build-image

dev:
	uv run --directory apps/server orchmesh dev

run:
	npm --prefix apps/web run build
	uv run --directory apps/server orchmesh run

check:
	node --check apps/runtime/model-route.mjs
	node --check apps/runtime/model-probe.mjs
	node --check apps/runtime/task-worker.mjs
	node --check apps/runtime/runtime-core.mjs
	node --check apps/runtime/task-prompt.mjs
	node --check apps/runtime/task-policies.mjs
	node --check apps/runtime/task-output.mjs
	node --check apps/runtime/task-questions.mjs
	node --check apps/runtime/task-mcp.mjs
	node --check apps/runtime/mcp-sse.mjs
	node --check apps/runtime/mcp-probe.mjs
	node --check apps/runtime/task-session.mjs
	node --check apps/runtime/session-info.mjs
	node --check apps/runtime/model-observation.mjs
	node --check apps/runtime/task-remote.mjs
	node --check apps/runtime/export-history.mjs
	node --check apps/runtime/observe-session.mjs
	node --check apps/runtime/prompt-observation.mjs
	node --check apps/runtime/skill-probe.mjs
	node --check apps/runtime/skill-import.mjs
	uv run --directory apps/server ruff check src tests
	uv run --directory apps/server ruff format --check src tests
	uv run --directory apps/server pyright src
	npm --prefix apps/web run lint
	npm --prefix apps/web run check
	npm --prefix apps/web run prettier -- --check src
	./scripts/check-api.sh

test:
	npm --prefix apps/web run build
	uv run --directory apps/server pytest -q
	npm --prefix apps/web test

test-dsh-upgrade:
	bash scripts/acceptance/dsh-upgrade.sh

test-platform-recovery:
	bash scripts/acceptance/dsh-upgrade.sh --platform

benchmark-mcp:
	uv run --directory apps/server --locked python ../../scripts/acceptance/mcp_benchmark.py
