# 检查与验收

在仓库根目录运行。先安装锁定依赖。CI 使用和本地相同的四个脚本，真实模型与联网实验单独运行。

| 入口 | 覆盖范围 |
| --- | --- |
| `./scripts/check.sh` | 静态检查、格式、类型与 OpenAPI 契约 |
| `./scripts/test.sh` | 前端构建、后端及验收脚本的离线单元测试、Vitest |
| `./scripts/acceptance/recovery.sh` | Docker 临时 PostgreSQL、迁移、DBOS、跨进程恢复、协作及[后台派工与回报](background_tasks.py)，包括问题转交、交付前补充、单独停止、并发 MCP 防重与回报投递故障，部分场景需要 Git 基线 |
| `./scripts/acceptance/sandbox.sh` | [本机 gVisor 和镜像](../../docs/development/gvisor-install.md)、文件交付、报告与离线还原 |

## 单独复现

按场景选一个脚本。切换 Docker 引擎前核对当前 context 和架构。容量实验占用较多资源，只在隔离测试机运行。网络场景会访问 PyPI 和 npm。

```sh
uv run --directory apps/server --locked python ../../scripts/acceptance/migration.py
uv run --directory apps/server --locked python ../../scripts/acceptance/dbos_upgrade.py
uv run --directory apps/server --locked python ../../scripts/acceptance/restore.py
uv run --directory apps/server --locked python ../../scripts/acceptance/sandbox_network.py
uv run --directory apps/server --locked python ../../scripts/acceptance/sandbox_capacity.py
uv run --directory apps/server --locked python ../../scripts/acceptance/history_cost.py
```

## 真实模型

**以下命令使用配置中的真实模型，会产生费用。** 先核对配置、预算和验收环境，每次只跑所需场景。报告验收的来源和新输出目录见[完整示例](../../docs/development/production-acceptance-20261223.md)。

```sh
uv run --directory apps/server --locked python ../../scripts/acceptance/live_access.py --live
uv run --directory apps/server --locked python ../../scripts/acceptance/live_collaboration.py --live
uv run --directory apps/server --locked python ../../scripts/acceptance/live_model.py --live
uv run --directory apps/server --locked python ../../scripts/acceptance/live_model.py --live --large
uv run --directory apps/server --locked python ../../scripts/acceptance/live_reuse.py --live --cases same independent
uv run --directory apps/server --locked python ../../scripts/acceptance/live_reuse.py --live --guide --cases same independent
uv run --directory apps/server --locked python ../../scripts/acceptance/live_reuse.py --live --cases other private natural
uv run --directory apps/server --locked python ../../scripts/acceptance/live_reuse.py --live --guide --cases other private natural
```
