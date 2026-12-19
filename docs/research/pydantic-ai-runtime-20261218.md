# 用 Pydantic AI 替换 DSH 的可行性

2026-12-18 · OrchMesh `475e08f` · 隔离原型，未切换生产。前置比较见[多智能体持久执行选型](durable-agent-patterns-20261218.md)。

后续[发布、会话与 A2A 协作实验](pydantic-orchmesh-design-20261218.md)已接入现有发布路由与委派接口，另测了会话事务、超时和停止。下文记录最初的固定分工实验。

**如果允许重写执行层，建议把 Pydantic AI + 官方 Harness + DBOS 作为优先验证的替代方案。** 去掉 DSH 后，Agent 循环、工具和工作流均可在 Python 里运行。目标架构仍有 DBOS、PostgreSQL、Cube 和 OrchMesh 的任务权限。前端构建也仍需 Node。现在还不宜删除已有运行时。

上一轮建议保留 DSH，主要考虑现有会话能力和 Pydantic AI [内置子任务控制的限制](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/docs/harness/subagents.md#L397-L404)。新证据是，每个已发布 Agent 都可以在自己独立的 DBOS 工作流里调用 Pydantic AI，直接使用 [AskUser](https://pydantic.dev/docs/ai/harness/ask-user/)。不依赖内置的 `SubAgents.task_control`，子任务就能独立提问和恢复。平台仍需决定哪次委派创建任务、何时复用、谁可以停止。

## 实测结果

[验证脚本](../../.scratch/cube-sdk-execution/probes/pydantic_handoff.py)使用 Python 3.12、Pydantic AI Slim 2.82.0、Pydantic AI Harness 0.82.0、DBOS 3.8.0 和临时 PostgreSQL 16.10。使用真实框架和确定性 `FunctionModel`，不消耗在线模型额度。两条用例均通过。脚本没有加载 DSH。

| 场景 | 实测 |
| --- | --- |
| [两个并行子工作流](../../.scratch/cube-sdk-execution/probes/pydantic_handoff.py#L146-L171) | 甲完成，乙登记问题等待地区。确认甲为 SUCCESS、乙和父级为 PENDING 且提问步骤已提交，再强制终止整个测试 Worker 进程 |
| [同版本接管](../../.scratch/cube-sdk-execution/probes/pydantic_handoff.py#L174-L227) | 新进程通过官方 `resolve_external_event` 送入答案。乙拿到一次有效回答，父级拿到两份结果并汇总。甲完成和乙提问各发生一次 |
| 跨任务历史 | 三份会话分别保存。新工作流重新用 `PostgresConversationStore` 加载主对话，模型看见原始汇总请求、旧答复和新追问，未混入子任务的工具历史 |
| [额外接入 30 个 MCP 工具](https://github.com/ABClize/OrchMesh/blob/79919a2/scripts/acceptance/mcp-catalog.mjs) | 乙使用 Streamable HTTP。模型初始可见 `ask_user_question` 和 `search_tools`，搜索 shipment 后增加 `lookup_shipment`。提问前调用一次，重启后模型仍能读到相同的随机回执。测试服务器全程只收到一次工具调用。此用例单独用 Node 启动已有模拟服务 |

这验证了工具定义按需展示。DBOS 仍记录了首次 `get_tools`。未验证延迟建连、真实模型选用工具的准确率或成本。回执在崩溃前已写入步骤记录，外部调用生效后尚未落库的窗口仍需独立处理。原型用固定父子拓扑、同一个预注册 Agent 和不同输入，未实现模型动态选人、跨分支依赖、A2A 受理或用户鉴权。

## 替换范围

| 当前 DSH 职责 | 建议实现 | 证据与缺口 |
| --- | --- | --- |
| Agent Loop、模型、工具 | [Pydantic AI 与 DBOSDurability](https://pydantic.dev/docs/ai/capabilities/durable_execution/dbos/) | 模型调用和 MCP 进入 DBOS 步骤，普通自定义工具的外部写入仍须显式处理持久化与防重。需验证供应商、动态配置与流式取消 |
| 原生 Session 与重启 | [PostgresConversationStore](https://pydantic.dev/docs/ai/harness/conversation-store/) 管跨任务历史，DBOS 接管在途执行 | 已验证基本续聊。旧版本并发保存会报冲突。业务必须校验 owner、对话及版本。按需要验证 [StepPersistence](https://pydantic.dev/docs/ai/harness/step-persistence/) 的轨迹和操作记录，避免两个恢复入口 |
| 提问与回答 | Harness AskUser 或延迟工具结果 | 原生超时后会把超时结果交给模型继续。为满足 [expired 终态](../architecture/task-state-machine.md#L57-L76)，优先验证 `answerer=None` 保存问题、工作流在外层等待、只在有效答复时继续。原型只测了及时回答 |
| MCP、Skill 和长上下文 | [ToolSearch](https://pydantic.dev/docs/ai/capabilities/tool-search/)、[Skills](https://pydantic.dev/docs/ai/harness/skills/)、[Compaction](https://pydantic.dev/docs/ai/harness/compaction/) | 可让 Skills 读取平台冻结的资料，纯查阅不分配 Cube。Skill 权限、SSE、真实模型与压缩行为尚未对照 |
| 文件与命令 | 用 [WorkspaceBackend 扩展点](https://pydantic.dev/docs/ai/core-concepts/workspace-custom/) 或注册自定义工具，对接 Cube Python SDK | 保持既定六个工具与按任务隔离策略。禁用宿主执行回退。需重验 [Cube 文件和命令语义](dsh-six-tools-cube-sdk-20261218.md)以及写权限交接 |
| 进度、交付、协议 | 平台继续管理业务状态，按事件转换给现有前端，A2A 继续管理协议 | 移除 [Worker 进程通信](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L895-L962)前须替换历史读取、分支、模型探测、[Skill](../../apps/server/src/orchmesh/platform/skills.py#L90-L102) 和 [MCP 探测](../../apps/server/src/orchmesh/platform/mcp.py#L98-L106)。取消仍需核实外部命令退出 |

## 切换前的三个判断条件

1. **发布后无需重启。** 官方 DBOS 集成要求 Agent 在 `DBOS.launch()` 前构造。验证预注册通用 Agent，按每次 Task 的冻结版本注入指令、模型路由、权限和 MCP 清单。运行甲时发布乙，再重启。甲必须恢复原配置，乙只对新任务生效。若此项需要大量重做框架内部机制，应重新权衡保留 DSH。
2. **停止、到期和交付可核实。** 官方 [resolve_external_event](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_external_events.py#L109-L167) 使用发送接口。原型没有实现答案与业务记录同事务。会话存储使用 asyncpg 兼容连接，项目现用 SQLAlchemy 与 psycopg，不能假设同库即同事务。需测试保存后崩溃的幂等重入、回答与取消竞争及 A2A 同步失败。
3. **跑同一批真实任务做对照。** [现有项目](../../apps/server/pyproject.toml)锁定 DBOS 3.3.0，[本次 Pydantic AI 版本](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pyproject.toml#L193-L195)要求至少 3.4.0。另用隔离库和新工作流版本验证真实模型、MCP、长对话、动态委派、Cube、文件交付与浏览器。Harness 仍为 0.x，锁定版本并保留回归。通过后再删除 DSH 装配、会话桥接和对应依赖。

## 复现

仓库根目录运行以下两条命令。使用 uv 临时环境和独立数据库。仅数据库使用 Docker。第二条需已有 MCP 测试服务的 Node 依赖。

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-project --isolated --python apps/server/.venv/bin/python --no-build --with 'pydantic-ai-slim[dbos,mcp]==2.82.0' --with "dbos==3.8.0" --with "pydantic-settings" --with "psycopg[binary]" --with httpx --with sqlalchemy --with 'pydantic-ai-harness==0.82.0' --with asyncpg python .scratch/cube-sdk-execution/probes/pydantic_handoff.py
PYTHONDONTWRITEBYTECODE=1 uv run --no-project --isolated --python apps/server/.venv/bin/python --no-build --with 'pydantic-ai-slim[dbos,mcp]==2.82.0' --with "dbos==3.8.0" --with "pydantic-settings" --with "psycopg[binary]" --with httpx --with sqlalchemy --with 'pydantic-ai-harness==0.82.0' --with asyncpg python .scratch/cube-sdk-execution/probes/pydantic_handoff.py --mcp
```
