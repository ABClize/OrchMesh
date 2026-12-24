.DEFAULT_GOAL := help
.PHONY: help setup config dev run

help:
	@printf '%s\n' \
	  'make setup   首次安装或升级依赖，准备数据库和沙盒镜像' \
	  'make config  查看启动配置、来源和缺项' \
	  'make dev     开发调试，前后端热更新' \
	  'make run     构建页面并启动应用'

setup:
	@uv sync --directory apps/server --locked
	@npm --prefix apps/web ci
	@npm --prefix tools/skill-import ci --ignore-scripts
	@uv run --directory apps/server --locked orchmesh setup
	@uv run --directory apps/server --locked orchmesh build-image
	@printf '\n%s\n' '安装完成。首次使用请在 .env 填写管理员邮箱和密码（至少 12 位）。'
	@printf '%s\n' '运行 make run 启动应用，开发调试用 make dev。配置预览用 make config。'

config:
	@test -x apps/server/.venv/bin/orchmesh || { echo '请先运行 make setup 安装项目依赖。'; exit 1; }
	@uv run --directory apps/server --locked --no-sync orchmesh config

dev:
	@uv run --directory apps/server --locked orchmesh dev

run:
	@printf '%s\n' '正在构建页面…'
	@npm --prefix apps/web run build -- --logLevel warn
	@uv run --directory apps/server --locked orchmesh run
