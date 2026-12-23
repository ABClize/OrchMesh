.DEFAULT_GOAL := help
.PHONY: benchmark-reuse
.PHONY: help setup dev run check test test-db-upgrade test-sandbox test-restore test-sandbox-network test-platform-recovery benchmark-sandbox benchmark-history benchmark-mcp test-live-collaboration test-live-access

help:
	@printf '%s\n' \
	  'make setup  安装锁定依赖、准备 PostgreSQL 与按需沙盒镜像（首次/升级）' \
	  'make dev    启动前后端热更新，Ctrl+C 一起停止' \
	  'make run    构建页面并启动单服务，Ctrl+C 停止' \
	  'make check  Lint 与类型检查' \
	  'make test-db-upgrade  用临时 PostgreSQL 验证数据库迁移和跨版本 DBOS 接管' \
	  'make test-sandbox-network  在两个临时沙盒中交替放行 PyPI 和 npm 的 HTTPS 请求' \
	  'make test-restore  还原临时数据库和文件，在新沙盒里继续同一对话' \
	  'make test-sandbox  在本机 gVisor 中验证沙盒、工作区和退出证明' \
	  'make benchmark-sandbox  在隔离测试机验证 1、2、4 个沙盒和单任务内存上限' \
	  'make test-platform-recovery  临时 PostgreSQL、DBOS 与跨版本故障接管（需 Docker）' \
	  'make test-live-access  真实模型验证双账号 MCP 授权与父子任务隔离（产生模型用量）' \
	  'make test-live-collaboration  真实模型委派与重启、gVisor 文件交付（产生模型用量）' \
	  'make benchmark-history  用临时 PostgreSQL 和本地模拟模型测量 52 轮对话的恢复数据量' \
	  'make benchmark-mcp  使用真实模型对照 MCP 加载方式（产生模型用量）' \
	  'make benchmark-reuse  对照真实模型的任务发现、复用和私有回答（产生模型用量）' \
	  'make test   构建并运行确定性测试（真实模型验收另见文档）' \
	  '端口、初始账号和模型配置统一编辑根目录 .env。'

setup:
	uv sync --directory apps/server --locked
	npm --prefix apps/web ci
	npm --prefix tools/skill-import ci --ignore-scripts
	@test -f .env || (umask 077; cp .env.example .env)
	uv run --directory apps/server orchmesh setup
	uv run --directory apps/server orchmesh build-image

dev:
	uv run --directory apps/server orchmesh dev

run:
	npm --prefix apps/web run build
	uv run --directory apps/server orchmesh run

check:
	node --check tools/legacy-import/export-history.mjs
	uv run --directory apps/server ruff check src tests ../../scripts
	uv run --directory apps/server ruff format --check src tests ../../scripts
	uv run --directory apps/server pyright src
	npm --prefix apps/web run lint
	npm --prefix apps/web run check
	npm --prefix apps/web run prettier -- --check src
	./scripts/check-api.sh

test:
	npm --prefix apps/web run build
	uv run --directory apps/server pytest -q
	npm --prefix apps/web test

ACCEPT := uv run --directory apps/server --locked python ../../scripts/acceptance

test-db-upgrade:
	$(ACCEPT)/migration.py
	$(ACCEPT)/dbos_upgrade.py

test-platform-recovery: test-db-upgrade
	$(ACCEPT)/runtime_recovery.py
	$(ACCEPT)/runtime_diagnostics.py
	$(ACCEPT)/human_interaction.py
	$(ACCEPT)/toolsets.py
	$(ACCEPT)/capabilities.py
	$(ACCEPT)/context_window.py
	$(ACCEPT)/preference_writes.py
	$(ACCEPT)/local_effects.py
	$(ACCEPT)/agent_publication.py
	$(ACCEPT)/agent_authoring.py
	$(ACCEPT)/platform_recovery.py
	$(ACCEPT)/database_recovery.py
	$(ACCEPT)/collaboration.py
	$(ACCEPT)/delivery_recovery.py
	$(ACCEPT)/history_recovery.py
	$(ACCEPT)/task_failures.py
	$(ACCEPT)/mcp_recovery.py
	$(ACCEPT)/remote_receipts.py
	$(ACCEPT)/skill_review.py

test-sandbox:
	uv run --directory apps/server --locked python ../../scripts/check-sandbox-skills.py
	$(ACCEPT)/sandbox_recovery.py
	$(ACCEPT)/sandbox_delivery.py

test-restore:
	$(ACCEPT)/restore.py

test-sandbox-network:
	$(ACCEPT)/sandbox_network.py

benchmark-sandbox:
	$(ACCEPT)/sandbox_capacity.py

benchmark-history:
	$(ACCEPT)/history_cost.py

benchmark-mcp:
	$(ACCEPT)/live_model.py --live
	$(ACCEPT)/live_model.py --live --large

test-live-collaboration:
	$(ACCEPT)/live_collaboration.py --live

test-live-access:
	$(ACCEPT)/live_access.py --live

benchmark-reuse:
	$(ACCEPT)/live_reuse.py --live --cases same independent
	$(ACCEPT)/live_reuse.py --live --guide --cases same independent
	$(ACCEPT)/live_reuse.py --live --cases other private natural
	$(ACCEPT)/live_reuse.py --live --guide --cases other private natural
