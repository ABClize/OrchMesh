# Pydantic AI Workspace 能替 OrchMesh 省下哪些工作

2026-12-18 · Pydantic AI Slim 2.82.0、Harness 0.82.0、DBOS 3.8.0 · 本地隔离实验

**建议复用官方 Workspace、FileSystem 和精简后的 Shell。** 用 Task 绑定一份独立工作区，再由后端按需分配 Cube。主对话保留已确认的文件版本。协作状态、执行授权和外部操作的核实仍由平台负责。

## 最容易踩的坑

[WorkspaceRef](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/messages.py#L6336-L6346) 是服务端可以保存的环境标识，只有提供方和 ID。创建工作区对象时不需要建立连接，但在一句普通聊天里，也可能在模型开始前先查询工作目录。

- [FileSystem 和 Shell 自动提供工作目录说明](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/announce_working_directory/_capability.py#L15-L51)，拼接模型指令时调用 `working_dir()`。
- [DBOS 持久执行时也会提前确认环境](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/durable_exec/_workspace.py#L444-L493)，需要可恢复的引用及工作目录。只隐藏工具仍可能触发这一步。
- [内置 E2B 后端](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/e2b_sandbox/_backend.py#L658-L726)为确定实际目录会执行 `pwd -P`。直接给每个助手挂上这个后端，存在纯聊天分配沙盒的风险。[后续组件实测](pydantic-cube-e2b-20261218.md)已观察到官方 E2BSandbox 在纯聊天的首次模型调用前发起创建请求。

## 对照实验

[脚本](../../.scratch/cube-sdk-execution/probes/pa_workspace.py#L203-L286)使用真实框架、临时 PostgreSQL 和脚本模型，后端用内存字典模拟实例、文件及命令返回值。分配次数按模拟实例首次创建计数。

| 场景 | 结果 |
| --- | --- |
| 只装工作区提供方，普通聊天 | 无目录查询，0 次分配 |
| 查询目录就创建实例，装 FileSystem 或 DBOS 持久执行 | 两种配置都在模型首次调用前分配 1 次 |
| 预先绑定工作区 ID，查询固定目录时不分配 | 开启 DBOS 和文件工具后，纯聊天 0 次分配 |
| 同 Task 写入、局部编辑、读取、文件名匹配、内容搜索，再传入原引用续跑 | 只分配 1 次，续跑读到修改后的内容 |
| 带着上轮消息启动新 Task，指定 `workspace="new"` | 未沿用旧引用，纯聊天 0 次分配。跨任务文件复制另测 |
| 只给 Shell 开启 `run_command`，同时装五个文件工具 | 模型看到六个工具，命令进入模拟后端一次，无宿主命令执行 |

## 建议怎么接

1. **工具尽量直接选用。** [FileSystem](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/file_system/README.md#L72-L88) 提供 `read_file`、`write_file`、`edit_file`、`find_files`、`search_files`，后两项分别按文件名和内容查找。保留两个独立入口。对外保留原命名时做映射。需要严格的 `grep` 行为可选官方同名工具并在模板里准备 `rg`。目录检查和内容哈希可复用，不能只靠路径过滤来隔离命令。[Shell](https://pydantic.dev/docs/ai/harness/shell/) 只开启 `run_command`。本篇用纯文件后端验证。后续已在 [Cube 来宾环境](pydantic-cube-e2b-20261218.md)验证 find_files、grep 和 run_command。
2. **绑定和分配分开。** [提供方样例](../../.scratch/cube-sdk-execution/probes/pa_workspace.py#L104-L123)演示绑定方式。正式实现由服务端按所有人、任务和执行代次授权工作区，固定返回由模板保证的规范路径 `/workspace`。首次实际操作再创建或重连，核验真实目录及权限，保存实例 ID 和凭据引用。目录约定不成立则拒绝执行。同一 Task 等用户回答期间保留工作区身份，不应因一次模型 run 结束而回收。
3. **控制历史与恢复。** [DBOS 集成](https://pydantic.dev/docs/ai/capabilities/durable_execution/dbos/)会记录工作流层的工作区调用，关注文件内容、命令、输出的大小和敏感数据。外部操作已生效但尚未保存结果时，仍要先查回执。用[官方生命周期接口](https://pydantic.dev/docs/ai/core-concepts/workspace/)续接环境。[工作文件版本、交接和故障回收](../architecture/task-recovery-and-sandbox-state.md#L45-L135)继续沿用平台设计。
4. **实机验收。** 用[官方后端一致性测试](https://pydantic.dev/docs/ai/core-concepts/workspace-custom/)覆盖路径、命令和文件语义。补测执行中杀进程、重连、命令结果未知、超时后仍有子进程、授权被撤销和跨任务恢复文件。

在仓库根目录复现，需已有项目 Python 环境及测试数据库夹具的 Docker。Docker 只运行临时 PostgreSQL。设置 `WS_TRACE=1` 可额外查看谁在查询工作目录。

```sh
PYDANTIC_AI_NO_BANNER=1 PYDANTIC_AI_NO_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1 uv run --no-project --isolated --python apps/server/.venv/bin/python --no-build --with 'pydantic-ai-slim[dbos,mcp]==2.82.0' --with "dbos==3.8.0" --with "pydantic-settings" --with "psycopg[binary]" --with httpx --with sqlalchemy --with 'pydantic-ai-harness==0.82.0' --with asyncpg python .scratch/cube-sdk-execution/probes/pa_workspace.py
```
