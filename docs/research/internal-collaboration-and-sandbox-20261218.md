# 内部多智能体协作、状态管理和沙盒选型

2026-12-18 · 基于 OrchMesh `475e08f` 的替代架构提案与本地对照实验。应用、依赖和现有数据库保持原样。

**建议首版去掉内部 A2A，保留独立子任务、协作状态和恢复机制。** 继续用 Pydantic AI + Harness 跑 Agent，DBOS 管持久执行，PostgreSQL 保存任务归属和交付事实。沙盒按既定自托管目标优先试 CubeSandbox，若愿意托管则对照 E2B。两者无需同时部署。

## 1. 用户应该看到什么

举例，主助手委派价格与库存两项工作，允许先用一份结果写初稿，要求收到两份才能定稿。下面是原型强杀服务前、恢复后都能查到的同一组状态。

| 任务 | 建议界面显示的进度 | 恢复后允许做什么 |
| --- | --- | --- |
| 主助手 | 等待全部，已完成 1/2，剩余库存 | 等库存结算，取回两份结果 |
| 价格助手 | 已交付 12 | 读取原结果，避免重新询价 |
| 库存助手 | 等待用户选择地区 | 由本次任务的使用者回答原问题 |

页面上的 1/2 可以由已保存的依赖记录和终态计算。已核对的是数据库与后端的状态查询，未改前端。原型的提问记录只保存了调用 ID，正式实现要保存完整题面、选项和截止时间。

### 现有模块就能承接多数职责

- **谁委派了谁。** [Task](../../apps/server/src/orchmesh/storage.py#L202-L231) 持有所有人、对话、根任务、直接父任务、版本和独立会话。同一个已发布助手被委派两次，可以有两项不同工作。按任务 ID 展示各自状态，按助手聚合计数只用于概览。
- **谁在等谁。** [TaskWait](../../apps/server/src/orchmesh/storage.py#L323-L328) 记录等待关系。一个分支可以依赖另一个分支，不能由此取得停止权。保留环路检查、`any`、`all`。建议增加等待批次、原因、必要性和结算事件。完成时关闭本批等待，保留历史，防止上一批的通知唤醒下一批。
- **谁能继续。** [DBOS 消息及等待](https://docs.dbos.dev/python/tutorials/workflow-communication)负责持久唤醒。醒来后重查已受理的回答、依赖、停止意图和操作回执。[业务状态机](../architecture/task-state-machine.md#L9-L93)仍保留八种状态。用户提问、依赖未齐、外部操作待核实，都用 `waiting` 加原因表达。一个问题解决后其余条件仍有效。
- **谁能看和交付。** 沿用[任务图和详情](../../apps/server/src/orchmesh/platform/observation.py#L329-L465)，按用户和根任务过滤。成品只交付最终文本、可授权下载的成果 ID 和来源。禁止开放其他任务的私有历史。当前代码还依赖 Worker 是否挂在内存里判断执行活动，改用 DBOS 后需要更新这部分推断。

## 2. 可以直接删掉哪一段

[现有 Agent Card](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L61-L77)指向同一服务的 `127.0.0.1/a2a`。[发起委派](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L375-L464)会生成短期令牌并经过 HTTP、A2A Handler，最终仍调用 [Engine.admit](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L90-L113)。[取结果](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L490-L515)又要先将业务结果写入协议表，再通过协议读回。

[A2A 的主要价值是独立系统互通](https://a2a-protocol.org/latest/specification/)。此前[产品记录](../product/agent-platform-discovery.md#L53-L69)将它列为技术要求。按当前只求实现站内功能的方向，建议取消这一限制。若有外部调用方依赖 `/a2a`，移除端点会影响兼容性，切换前应核对。以后确有跨平台接入需求，可以在外层加适配器。

```mermaid
flowchart LR
  A["主助手选择协作者"] --> B["权限、版本和工作键校验"]
  B -->|已有相同委派| C["返回原 Task ID"]
  B -->|首次委派| D["同事务保存子 Task 和 DBOS 入队"]
  D --> E["独立执行、提问、交付"]
  E --> F[("任务、等待、成果")]
  C --> F
  F --> G["协作面板"]
  F --> H["主助手核对后继续"]
```

保留[现有工具入口](../../apps/server/src/orchmesh/platform/tools.py#L364-L380)。目录发现、委派、列任务、等待和取结果都调平台内部函数。只传任务身份和获准材料，数据库里的执行者决定权限。将受理检查、工作键与输入指纹核对、版本选择和[事务入队](https://docs.dbos.dev/python/reference/client)放进同一个事务。DBOS 执行进程可以分开部署。

移除内部回调、临时 JWT、协议任务和事件投影后，仍需按业务树管理停止。用客户端事务入队创建的子任务在本次实验中没有 DBOS 原生父级。取消根工作流并设置 `cancel_children=True` 后，独立子工作流仍在等待。按业务归属列出明确 ID 后才能一起取消。这里沿用[事务受理和原生子工作流的取舍](durable-agent-patterns-20261218.md#L32-L45)。

## 3. 现成方案怎么选

| 方案 | 能直接复用的能力 | 对 OrchMesh 的判断 |
| --- | --- | --- |
| Pydantic AI + DBOS + PostgreSQL | 模型工具循环、步骤重放、持久消息、同库事务入队，已有任务图 | 首选。把平台已有协作规则从协议类里移出来，不另建调度器 |
| [Temporal 子工作流](https://docs.temporal.io/child-workflows) + [Pydantic AI](https://pydantic.dev/docs/ai/capabilities/durable_execution/temporal/) | 原生父子执行、父级关闭策略、工作流历史与[运维界面](https://docs.temporal.io/web-ui) | 多服务独立部署、已有 Temporal 运维能力时值得优先评估。仍需处理业务数据与调度一致性、跨分支复用和权限。若选它就替换 DBOS |
| [LangGraph 子图](https://docs.langchain.com/oss/python/langgraph/use-subgraphs) + [Deep Agents 沙盒](https://docs.langchain.com/oss/python/deepagents/sandboxes) | 图状态、检查点、中断、多种沙盒后端 | 固定节点较多时适合。官方指出，工具函数里动态调用的子图不能直接通过父图查看其子图状态。动态广场委派仍要保存任务关系 |
| Harness 内置 [SubAgents](https://pydantic.dev/docs/ai/harness/subagents/) | 单次执行中的临时分工 | 本次版本在 DBOS 持久模式下受管子任务无法独立提问、接收消息和续接，不用于广场任务 |

## 4. 沙盒单独选型

后续[官方 Workspace 的对照实验](pydantic-workspace-20261218.md)发现工作目录查询可能早于第一次模型调用。要保证纯聊天零分配，建议将工作区身份和虚拟机分开管理。

**自建优先 [CubeSandbox](https://github.com/TencentCloud/CubeSandbox)。** 延续单节点 KVM 微虚拟机方案，无需让 Agent 代码在 Docker 执行。使用官方 Python SDK，按 [WorkspaceBackend 契约](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/workspaces/protocol.py#L317-L333) 做适配，复用[官方一致性测试](https://pydantic.dev/docs/ai/core-concepts/workspace-custom/)。Cube 声明兼容 E2B SDK，仍需验证固定版本下的私有凭据、网络、挂载、断线、暂停和销毁行为。优先验证 Cube 原生 SDK，避免依赖未经验证的兼容行为。

**少运维可选 [E2B](https://e2b.dev/security)。** 托管 Firecracker 微虚拟机，Harness 有[内置实现](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/e2b_sandbox/_capability.py#L34-L74)，支持按引用连接和[暂停恢复](https://docs.e2b.dev/sandbox/persistence)。该实现默认允许联网，须显式关闭并验证依赖源例外。取舍是文件进入外部服务、运行费用和数据处理要求。本轮未上传项目文件或调用托管服务。

两条路线共用以下规则。

1. **一个 Task 可以包含多次模型运行。** 第一次获准访问工作区才分配沙盒。纯聊天、只查 Skill、只调用 MCP 均无需分配。平台持久化 Task、沙盒身份、凭据引用和写入代次。恢复先核实身份。[Harness 允许按引用重连且不会自动清理环境](https://pydantic.dev/docs/ai/core-concepts/workspace/)。新 Task 显式请求新环境，防止旧消息里的引用把它带回上一台机器。
2. **工作文件属于对话。** 每项任务有独立可写副本。只把校验过的版本交给下一项任务。并行子任务交付稳定成果，主助手明确导入。只有有效执行者能发布新版本。独立副本仍不能排除旧实例继续产生外部影响。
3. **沙盒状态和命令回执独立保存。** 连接失效或删除 API 返回成功都不足以覆盖所有故障，[Cube v0.9.0 源码里的反例](cubesandbox-exit-evidence-20261218.md#L5-L20)尚待实机复现。无法确认命令结果时暂停核实。旧执行者仍可能写入时禁止交接同一目录。按[既有方案](../architecture/task-recovery-and-sandbox-state.md#L45-L135)验收，禁止靠超时推断退出。

## 5. 隔离实验及剩余缺口

[共用测试入口](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L632-L703)保留原 A2A 对照模式。`--internal` 模式禁用 A2A SDK 导入，不挂载 `/a2a`，不初始化协议存储，任务的两个协议字段均为空。使用相同的 Pydantic AI 2.82.0、Harness 0.82.0、DBOS 3.8.0、一次性 PostgreSQL、真实发布接口和任务受理。模拟模型按脚本选人，MCP 由本地测试服务提供。以下内部模式断言均已通过。

| 故障或操作 | 观察结果 |
| --- | --- |
| [价格已交付，父级委派步骤尚未返回](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L163-L184) | 进程硬退出后重进委派。由原工作键找到相同子任务 ID。价格助手完成记录只有一次 |
| [同时发起两份库存委派](../../.scratch/cube-sdk-execution/probes/pa_internal.py#L180-L209) | 复用一个 ID，同键不同目标或内容拒绝。整组只产生两个子任务。跨根取结果和等待、等待祖先、委派草稿均拒绝 |
| [等待期间强杀并重启](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L532-L605) | 先等任一，再等全部。库存助手查完 MCP 后提问，作者同时重新发布新版。恢复沿用旧任务及其回执，收到正确回答后完成。测试服务只收到一次 MCP 工具调用 |
| [查询真实任务图与详情](../../.scratch/cube-sdk-execution/probes/pa_internal.py#L212-L253) | 强杀前、重启后均看到一个 completed、一个 waiting_dependency、一个 waiting_user。父级只剩库存一项待完成。发布者访问使用者子任务返回 404 |
| [过期与停止](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L606-L629) | 过期后拒绝回答。单独停止子任务后父级仍能完成。根工作流取消未自动覆盖事务入队的子工作流，明确列出 ID 后全部取消 |

复现时在已完成项目依赖准备的仓库根目录运行。沿用[前一实验](pydantic-orchmesh-design-20261218.md)的临时数据库夹具，Docker 只运行测试用 PostgreSQL。省略 `--internal` 运行原协议对照，额外的首次硬退出、并发冲突及面板断言仅在内部模式运行。

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-project --isolated --python apps/server/.venv/bin/python --no-build --with 'pydantic-ai-slim[dbos,mcp]==2.82.0' --with "dbos==3.8.0" --with "pydantic-settings" --with "psycopg[binary]" --with httpx --with sqlalchemy --with 'pydantic-ai-harness==0.82.0' --with asyncpg python .scratch/cube-sdk-execution/probes/pa_catalog.py --internal
```

**边界。** 这验证了同一执行器标识、同一代码版本重启。故障注入用临时标记文件保存测试期望值，工作流只读取原业务库和 DBOS 记录恢复。原型仍复用现有 Engine 的受理代码，使用简化业务状态和测试回答函数。并发请求来自同一进程，权限预检、工作键冲突与入队还需合成同一生产事务。未验收多机竞争、线上模型、浏览器、真实沙盒和整库故障。本轮没有删除正式 A2A 端点、改动业务数据或向第三方上传任务。

**下一个验收场景。** 把价格结果换成真实文件。子任务写完文件、平台确认版本后强杀服务。父任务恢复后只能取回一次已授权成果。下一次对话在新沙盒修改同一文件。同时注入旧命令返回不明，确认旧写入者无法发布、模型不重发命令、面板能显示具体阻塞原因。
