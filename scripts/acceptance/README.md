# 检查与验收

在仓库根目录运行。先安装锁定依赖。CI 使用和本地相同的四个脚本，真实模型与联网实验单独运行。

| 入口 | 覆盖范围 |
| --- | --- |
| `./scripts/check.sh` | 静态检查、格式、类型与 OpenAPI 契约 |
| `./scripts/test.sh` | 前端构建、后端及验收脚本的离线单元测试、Vitest |
| `./scripts/acceptance/recovery.sh` | Docker 临时 PostgreSQL、迁移、DBOS、跨进程恢复、协作及[后台派工与回报](background_tasks.py)，包括[工作流双向调用与恢复](workflows.py)、问题转交、交付前补充、单独停止、并发 MCP 防重与回报投递故障，部分场景需要 Git 基线 |
| `./scripts/acceptance/sandbox.sh` | [本机 gVisor 和镜像](../../docs/development/gvisor-install.md)、文件交付、报告与离线还原 |

## 单独复现

按场景选一个脚本。切换 Docker 引擎前核对当前 context 和架构。容量实验占用较多资源，只在隔离测试机运行。网络场景会访问 PyPI 和 npm。

```sh
uv run --directory apps/server --locked python ../../scripts/acceptance/migration.py
uv run --directory apps/server --locked python ../../scripts/acceptance/workflows.py
uv run --directory apps/server --locked python ../../scripts/acceptance/dbos_upgrade.py
uv run --directory apps/server --locked python ../../scripts/acceptance/restore.py
uv run --directory apps/server --locked python ../../scripts/acceptance/sandbox_network.py
uv run --directory apps/server --locked python ../../scripts/acceptance/sandbox_capacity.py
uv run --directory apps/server --locked python ../../scripts/acceptance/history_cost.py
```

[工作流验收](workflows.py)默认使用脚本模型，覆盖编排单价复算、试跑 27、发布后主助手调用得到 88，以及双账号出货复核、改绑、停止、重启和回报。库存使用本地 MCP 夹具。

[订单包装复核](../../docs/development/workflow-order-acceptance.md)用同一条不点名的业务请求检查发现、审批、MCP、助手使用技能、原对话回报和追问。默认用脚本模型，加 `--live` 会调用付费模型。[子流程验收](workflow_subflows.py)用脚本模型运行父子流程，覆盖审批期间重启、原对话仅一次回报、停止和紧急撤权。库存来自本地测试服务。

```sh
uv run --directory apps/server --locked python ../../scripts/acceptance/workflow_order.py
uv run --directory apps/server --locked python ../../scripts/acceptance/workflow_subflows.py
```

[工作流工具验收](workflow_tools.py)启动临时 PostgreSQL、DBOS 和本地 MCP 接收端。拒绝、过期、撤权及紧急停止应为零派发。外部结果未知时禁止重复写入，确认已知风险也不能据此发布。另在接收端已登记后强停应用，重启后应按原操作号查证一次并回报一次。

```sh
uv run --directory apps/server --locked python ../../scripts/acceptance/workflow_tools.py
```

## 真实模型

要复验浏览器导出的图，可从「智能体库 → 工作流 → 从出货复核创建」直接导出 JSON。运行下列命令时将路径换成该文件的绝对路径，只使用未修改的测试模板。脚本将流程命名为“东仓装运核单”，绑定两个测试智能体，整图试跑 38 杯，再由主助手调用同一发布版本检查 36 杯。确认两个分支、每单一次本地库存查询和正式订单的一次原对话回报。

**以下命令使用配置中的真实模型，会产生费用。** 先核对配置、预算和验收环境，每次只跑所需场景。报告验收的来源和新输出目录见[完整示例](../../docs/development/production-acceptance-20261223.md)。

```sh
uv run --directory apps/server --locked python ../../scripts/acceptance/workflows.py --live --shipping-graph /absolute/path/to/shipping.json
uv run --directory apps/server --locked python ../../scripts/acceptance/workflows.py --live
uv run --directory apps/server --locked python ../../scripts/acceptance/workflow_tools.py --live
uv run --directory apps/server --locked python ../../scripts/acceptance/live_access.py --live
uv run --directory apps/server --locked python ../../scripts/acceptance/live_collaboration.py --live
uv run --directory apps/server --locked python ../../scripts/acceptance/live_model.py --live
uv run --directory apps/server --locked python ../../scripts/acceptance/live_model.py --live --large
uv run --directory apps/server --locked python ../../scripts/acceptance/live_reuse.py --live --cases same independent
uv run --directory apps/server --locked python ../../scripts/acceptance/live_reuse.py --live --guide --cases same independent
uv run --directory apps/server --locked python ../../scripts/acceptance/live_reuse.py --live --cases other private natural
uv run --directory apps/server --locked python ../../scripts/acceptance/live_reuse.py --live --guide --cases other private natural
```
