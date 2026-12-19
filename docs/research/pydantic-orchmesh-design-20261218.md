# OrchMesh 能否用 Pydantic AI Harness 和 DBOS 完全替换 DSH

2026-12-18 · OrchMesh `475e08f` · 技术选型和隔离验证 · 现有架构与项目依赖保持原样

后续[内部协作与沙盒对照](internal-collaboration-and-sandbox-20261218.md)验证了去掉 A2A 后的两次故障恢复和任务面板查询。本文第 1 至 3 节按站内协作修订，第 4 节保留初次使用官方 A2A 的实验结果。

**建议把彻底移除 DSH 定为目标，下一步先做一条贯通的替代路径。** 目前没有发现这三项产品能力必须依赖 DSH。发布、提问、动态委派和接管已用同一个测试服务串通。会话存储与事务另有独立实验。两个实验还要合到真实业务表上，再经过真实模型和 Cube 验收，才能删除旧运行时。

拿一次询价为例。用户让助手查价格和库存。价格先返回 12，库存要问地区。作者此时发布新版库存助手，平台又重启了。用户补答“北区”，原任务应该沿用旧规则和已查到的库存，主助手拿到两份结果。明天用户说“按昨天的结果生成表格”，主助手应带上昨天的上下文和文件，新委派的助手只看到交给它的材料。[产品要求](../product/agent-platform-discovery.md#L29-L70)和[主对话连续性](../design/conversation-continuity.md#L5-L28)决定了以下分工。

| 用户关心的事 | 谁负责 | 保存什么 |
| --- | --- | --- |
| 我发布的是哪个助手 | OrchMesh 目录和受理接口 | 发布版本、作者授权、试运行依据，每个 Task 绑定的版本 |
| 它接下来要做什么 | Pydantic AI 的 Agent 循环，按需装配 Harness 能力 | 一次 run 的模型消息、工具调用、待回答问题 |
| 重启后从哪里继续 | 每个 Task 对应一个 DBOS 业务工作流 | 已完成步骤结果、等待、计时、消息，固定应用版本 |
| 下次聊天能记得什么 | Harness 的 PostgreSQL 会话存储，OrchMesh 验权 | 有归属的完整会话、各任务封存边界、独立的工作区版本和正式成果引用 |
| 谁能委派、复用、停止和拿文件 | OrchMesh 管业务归属，DBOS 管等待 | 任务归属、工作键、等待关系、授权材料、结果引用 |
| 代码在哪里跑 | 每个有需要的 Task 一台 Cube | 实例绑定、操作回执、工作区版本，离开虚拟机仍能查询 |

```mermaid
flowchart TB
  P["作者试运行并确认发布"] --> V[("不可变 AgentVersion")]
  U["用户提交消息"] --> A["OrchMesh 受理与授权"]
  V --> A
  A --> T[("Task 快照与 DBOS 入队同事务")]
  T --> W["DBOS 执行固定的 execute_task"]
  W --> R["Pydantic AI + Harness 跑一轮"]
  R -->|结果或待回答问题| S["提交会话和业务状态"]
  S --> C[("PostgreSQL 对话与成果引用")]
  S -->|有效回答后续跑| W
  R -->|动态选择已发布协作者| D["站内委派与去重"]
  D -->|独立子 Task| A
  R -->|获准的工作区操作| B["本 Task 的 Cube"]
```

图中回到受理入口会创建或复用一个独立子任务。回到同一工作流只发生在当前工作可以继续时。模型如何思考、调用几轮工具、何时返回都交给 Pydantic AI。保留小型业务工作流，移除目前[整段 Worker 包在一个步骤里](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L56-L69)的结构。无需另写 Agent 循环、运行队列或扫描消息重放的服务。

建议在现有业务模型里明确以下约束。名字只表示数据含义，实际字段以迁移设计为准。

| 记录 | 必要标识和约束 |
| --- | --- |
| 智能体和发布版本 | 定义指向当前版本，已发布版本只追加。受理后永远通过 Task 绑定的版本解析 |
| 主对话和执行会话 | 主对话持有稳定会话 ID 和已确认的工作区版本。子任务保留原主对话 ID 方便展示，另分配执行会话 ID 和工作目录 |
| Task | 全局 Task ID 对应业务工作流 ID。所有人和请求 ID 联合唯一。携带根 ID、直接父 ID、执行版本与模型快照 |
| 执行记录 | 每次 run 归一个 Task，保存输入及输出的会话边界。问题用任务、等待批次和调用 ID 定位。等待依赖单独存放 |
| 外部操作和成果 | 每次操作保留参数指纹、派发状态和回执。成果绑定来源任务及授权范围，文件内容独立持久化 |

## 1. 动态发布靠版本数据，运行代码随服务部署

[DBOSDurability 绑定源码](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L223-L266)在 Agent 绑定时准备模型步骤、工具集及必要的辅助工作流。[官方集成说明](https://pydantic.dev/docs/ai/capabilities/durable_execution/dbos/)要求在 DBOS 启动前完成注册。把每个广场 Agent 都注册成一个 Python 对象，会把用户发布和服务启动绑在一起。

**启动时只注册固定的执行程序。** 原型用一个 `orchmesh_published`、固定工具函数、固定 ID 的 `DynamicToolset`、`ResolveModelId`、`DBOSDurability`、`AskUser` 和 `ToolSearch`。生产中内部创建助手若有私有工具，可单独注册一个受限入口。发布者只能组合已准入的能力。新提示词、知识、Skill 修订、已支持的 MCP 绑定走发布接口。新增有特权的 Python 工具、模型协议或工作流步骤顺序变更走代码部署。

1. **草稿和试运行。** 沿用[冻结定义](../../apps/server/src/orchmesh/platform/catalog.py#L80-L101)及[发布检查](../../apps/server/src/orchmesh/platform/catalog.py#L298-L330)。确认发布时重新核对试运行的内容，包括知识、Skill 和 MCP 绑定修订。相同内容产出不可变版本，只切换目录指针。共享定义不携带个人记忆、历史和密钥。
2. **受理。** 沿用[现有任务锁和请求去重](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L254-L298)，同一主对话只允许一个活动根任务。持久化版本 ID、平台提示词版本、工具及资源引用、模型配置、当前会话边界、输入材料授权。主任务取对话模型，子任务继承父任务快照，[这一点与发布版本分开](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L452-L468)。[任务与入队同一事务](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L497-L543)，工作流 ID 用 Task ID。
3. **运行与重放。** [原型代码](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L88-L153)用步骤载入快照，每次 `run` 显式传指令、依赖和模型字符串。相同的输入应重建同一模型配置。`ResolveModelId` 在 `DBOSDurability` 前，禁止在解析器里重新查最新配置或做外部 I/O。构造时提供默认模型或[能提供模型的能力](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/durable_exec/_base.py#L3336-L3357)。模型实例跨步骤有[注册约束](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L160-L173)。凭据只传引用，在受控请求层使用，禁止将明文密钥写入工作流、历史或模型参数。
4. **执行权限。** `PrepareTools` 控制模型看见什么。真实派发入口还要检查用户、任务状态、执行代次、版本授权、资源是否撤销。旧版本可以继续使用原规则，已撤销的权限立即失效。模型提出越权请求也必须拒绝。平台自己的查阅 Skill、保存草稿、试运行和确认发布仍按现有权限区分。

**现在有个会影响版本隔离的缺口。** [项目只冻结 MCP 的 ID 和名称](../../apps/server/src/orchmesh/platform/mcp.py#L160-L204)，执行时再取作者的连接配置。即使版本 ID 不变，原连接也可能指向新地址。Pydantic [重建工具时核对类型和参数结构](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/durable_exec/_toolset.py#L375-L427)，无法识别接口相同但端点换了的情形。建议冻结服务修订、允许的工具及关键配置指纹，密钥独立轮换。原修订不可用则暂停或明确失败，禁止静默转到新服务。多服务同名工具使用稳定命名空间。[ToolSearch](https://pydantic.dev/docs/ai/capabilities/tool-search/) 可按需展示定义，首次列出工具仍可能连接 MCP。

**版本号有两个。** 作者发布 Agent v2，旧 Task 继续用 v1。部署新的 Python 工作流时，DBOS 还要处理应用代码版本和[确定性重放](https://docs.dbos.dev/python/tutorials/workflow-tutorial)。本轮只验证前者和同代码重启。实际切换建议旧工作流先跑完，或保留匹配版本的执行进程直至排空。禁止用不兼容的新步骤序列直接接管旧任务。

## 2. 会话持久化分清三种“继续”

| 情况 | 加载什么 | 绝不能做什么 |
| --- | --- | --- |
| 进程崩溃，继续原 Task | DBOS 按原工作流重放，复用最初读出的会话版本和已提交结果 | 读取最新聊天末尾再追加一次旧用户输入 |
| 用户回答当前问题 | 恢复同一 Task 的待处理调用和本轮会话，把答案按调用 ID 交回下一次 run | 重新委派子任务，或把回答当成一条新任务 |
| 用户明天追问 | 新 Task 载入主对话最近封存历史、工作文件和授权成果，按当时生效规则选版本 | 复活昨日的进程或自动继承子任务私有会话 |

沿用[八状态与转换规则](../architecture/task-state-machine.md#L9-L92)。将原设计中的 DSH Session 替换为 [Pydantic Conversation](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/conversation.py#L48-L116)。一次 Task 可含多次 run，多个根 Task 共用一个主会话。子任务各自有独立会话。使用平台分配的会话 ID，[默认 ID 从工作流运行位置推导](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L336-L349)，不能据此串起不同 Task。

### 写入和分支

- **正式历史。** 存完整 Conversation，保留模型消息、工具配对、用量和待处理调用。每次读写由服务端生成 `scope`，再验所有人、对话和任务归属。实验里省略 scope 可以读到其他归属的记录。子任务只传必要材料。平台记忆和共享知识独立保存。
- **单写者。** Task 记起始末条 ID、起始 revision，每次交接记 run ID 和新末条 ID。同对话只允许已获授权的当前执行者写。保存冲突先核对本次提交是否已经成功。revision 只做相等校验，另用递增事件号让界面断线后继续读取进度。
- **历史分支。** [fork](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/conversation_store.py#L558-L614) 从已封存的任务末条建立新会话，继承当时的文件版本和授权成果。源历史保持只读。取完整末尾会继承未决调用，必须拒绝从未封存的问题处继续。到期或取消时保留原始证据，下一次送模型前按协议闭合悬空调用，不能编造成功、授权或用户回答。此处需真实供应商验收。
- **展示与诊断。** 进度、任务时间线和协作结果由正式记录投影。[StepPersistence](https://pydantic.dev/docs/ai/harness/step-persistence/) 可选作故障诊断，首版不启用第二个恢复入口。长会话可在模型输入端验证[上下文压缩](https://pydantic.dev/docs/ai/harness/compaction/)，保留完整历史和可分支边界。工具回执和权限判断须能独立查询。

### 哪些操作必须同时成功

| 时机 | 同一短事务里的事实 | 事务结束后 |
| --- | --- | --- |
| 接单 | 归属和幂等校验、Task 快照、[DBOS 入队](https://github.com/dbos-inc/dbos-transact-py/blob/3.8.0/dbos/_client.py#L807-L834) | Worker 才能收到已提交的任务 |
| 提问 | 会话新增内容、待回答调用、提问批次与原截止时间、`waiting`、进度事件 | DBOS 工作流按本次等待编号收消息，释放模型请求 |
| 回答 | 同锁校验用户、等待编号、状态及期限，保存答案、[发送 DBOS 通知](https://github.com/dbos-inc/dbos-transact-py/blob/3.8.0/dbos/_client.py#L1288-L1321) | 唤醒后重新查已受理的答案和取消状态 |
| 完成 | 检查写入权、会话封存、已核实的工作区与成果引用、终态、待同步事件 | 界面按事件 ID 更新，失败只重试同步 |
| 停止 | 锁原根任务、阻止新操作、转入 `cancelling`、可靠登记停止工作 | 用独立的 DBOS 收尾工作流核实工作流、写入者与 Cube 退出，确认后转 `cancelled` |

事务消息与入队要求连接指向 DBOS 系统库。建议沿用同一个 PostgreSQL 数据库、分 schema 管理。大文件先落到不可变地址并验证，再提交引用。禁止在行锁内等模型、用户、其他服务的网络响应或 Cube。

**数据库接法已经验证到哪一步。** [会话存储实验](pydantic-conversation-store-20261218.md)用独立的 SQLAlchemy asyncpg 引擎交给 DBOS 数据源，系统库继续用 psycopg。在同一个数据源事务里先通过 SQLAlchemy 执行锁行业务 SQL，确认底层事务已开启，再把底层连接交给 Harness。直接拿连接先写会话，可能让会话先独立提交。事务回滚后丢弃修改过的内存对象。当前实验用模拟业务表，建议先把它换成真实的 Task、问题和成果表，避免全项目先换驱动。

### 提问、超时与接管

采用 [AskUser 的延迟返回方式](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/ask_user/README.md#L266-L314)。`answerer=None` 让本轮返回 `DeferredToolRequests`。同一 Task 可以多次提问。为每批问题分配独立等待编号和原始调用 ID，避免第二轮收到第一轮的旧通知。[DBOS.recv_async](https://github.com/dbos-inc/dbos-transact-py/blob/3.8.0/dbos/_dbos.py#L2570-L2598) 放在工作流层。答案先到也能留在数据库。

回答和超时在相同的行锁内按数据库时钟裁决。已在截止前受理的回答优先，调用 `ask_user_result` 校验，按原调用 ID 传 `DeferredToolResults`。无有效答案且到期时关闭问题、封存并进入 `expired`，不让模型自行猜测。回答到达时若已进入停止流程，不能再发起模型或工具调用。原型只测一轮、一个调用和无竞争的到期。

**外部动作的底线。** [工具重放对照](pydantic-conversation-store-20261218.md#L10-L17)里，同一个普通 Python 工具执行了两次，包在显式 `@DBOS.step` 里的读取只执行一次。按[官方说明](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/docs/durable_execution/dbos.md#L173-L195)拆出有 I/O 的步骤。外部服务成功但回执尚未落库时，步骤仍可能重进。用 `task_id + run_id + tool_call_id` 对应稳定操作记录，外加参数指纹。服务支持去重时沿用原操作键。能查回执先查，无法确认则转 `waiting` 核实，禁止直接重发写操作。

## 3. 多智能体协作保留一套公开委派机制

Harness 的 [SubAgents 和动态创建](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/docs/harness/subagents.md#L397-L404) 能在工作流中组织临时分工。这个版本在 DBOS 持久模式下有具体限制。受管子任务不能提问、接收消息或恢复会话，`background=True` 会退到前台。`dynamic_agents` 的名单随工作流重建。广场发布还要求多人可用、试运行、独立身份与权限。**首版不接入这套内置子任务控制。** 每个已发布的协作者都是独立业务 Task，在自己的工作流内调用相同的 Pydantic AI 运行程序，因此可以独立问用户、交付和恢复。

### 模型自由选人，平台管一致性

1. **发现。** [现有目录](../../apps/server/src/orchmesh/platform/catalog.py#L61-L78)来自已发布定义，只向允许访问的用户返回公开摘要。建议加入可校验的版本标识。查询结果由 DBOS 步骤保存，恢复中复用原选择。模型可多次发现、并发分工、等待其他分支或自己完成，无须把协作顺序写死。
2. **委派。** 通过[内部受理函数](internal-collaboration-and-sandbox-20261218.md)直接创建子任务。建议在新委派首次受理时锁定协作者的已发布版本。发现后到受理前版本发生变化则要求重新发现。已存在的委派先按工作键找原任务，即使广场已升级也沿用原版本。此规则为建议，原型测了已受理后重新发布。
3. **复用。** 在同一所有人和根任务下约束 `work_key` 唯一。对照目标、任务要求、输入版本及授权材料摘要。相同请求返回原 ID，取进度、等待或复用结果。键相同但工作不同返回冲突。失败后明确发起重试并记录来源。不同键的语义重复需要靠祖先及同级工作的可见摘要辅助判断。现有[去重](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L375-L464)主要比对目标和任务文本。
4. **材料。** 子任务拿新会话、独立工作区和明确授予的输入。现有[输入枚举](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L432-L451)按对话取候选文件，子任务受理应进一步限定到委派清单。只把结果摘要和可核权的 artifact ID 交还主任务，按需导入主工作区。主任务下一轮能继续用，其他协作者不能据此获得整段聊天或作者的 MCP 密钥。
5. **等待。** 所属关系决定谁负责收尾，等待关系决定谁可以继续。沿用[锁定根任务并拒绝环路](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L225-L311)。`any` 有一项结束即可继续，`all` 等全部结算。登记、读状态、清理边各用幂等步骤。中间由工作流调用 [wait_first_async](https://github.com/dbos-inc/dbos-transact-py/blob/3.8.0/dbos/_dbos.py#L2321-L2355) 或读取工作流结果，禁止把整段等待包进普通步骤。唤醒后核实业务终态，失败及取消也要收集。若工作流已终止但业务仍在收尾，改等收尾完成的通知。全部必要依赖及仍归自己管理的子任务结算后，父级才能提交成功。
6. **停止。** 在根任务上串行化新委派与停止请求。根据业务归属列出仍在途的 Task ID，批量取消并确认，不能顺着跨分支等待关系误杀。DBOS [事务入队](https://github.com/dbos-inc/dbos-transact-py/blob/3.8.0/dbos/_client.py#L722-L741)在上述两种实验路径中都没有原工作流父级。其[级联取消](https://github.com/dbos-inc/dbos-transact-py/blob/3.8.0/dbos/_sys_db.py#L2103-L2118)只能沿 DBOS 自己记录的父子关系走。现有[逐项停止](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1116-L1155)应保留这一原则。单独停止子任务的实验只验证隔离性，产品入口仍遵循原根任务停止规则。

同一 Task 先用顺序工具模式，子任务各自排队执行。[协作工具样例](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L155-L227)把真实外部 I/O 放进步骤，等待放在工作流上下文。上线还需检验并发容量，尤其多个父级等待时子任务能否拿到执行位置。工具成功、DBOS 工作流正常返回与产品 Task 成功三个结果要分别检查。

## 4. 本轮验证了什么

源码基准为 [Pydantic AI Slim 2.82.0 与 Harness 0.82.0](https://github.com/pydantic/pydantic-ai/tree/faf7d73d3eef8e9a9859b720652c83002d86ed29) 和 [DBOS Python 3.8.0](https://github.com/dbos-inc/dbos-transact-py/tree/d4418f43ce306b8538d2f45772f19480c263977d)。按 Git blob 哈希核对三个已安装包内的 553、523、52 个 Python 文件，均匹配固定提交。重点阅读绑定、动态工具、延迟提问、会话保存、事务入队与消息、等待、取消和数据源恢复路径。[项目锁定 DBOS 3.3.0](../../apps/server/pyproject.toml#L10-L21)，[本次 Pydantic AI 集成要求至少 3.4.0](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pyproject.toml#L193-L195)，升级在临时环境完成。

**实验 A 用了真实发布和协作接口。** [原型](../../.scratch/cube-sdk-execution/probes/pa_catalog.py)启动本地 FastAPI、JWT、现有发布路由、`Engine.admit`、A2A SDK 1.2.3、DBOS 和临时 PostgreSQL 16.10。测试客户端只改入队的工作流名称，运行测试工作流。发布者和使用者是两个测试账号。模型使用按消息返回指定动作的 `FunctionModel`，协作者 ID 从运行中的目录读取。没有启动 DSH Worker。Node 只负责现有的 30 工具 MCP 测试服务。

| 场景 | 结果 |
| --- | --- |
| [发布及重新发布](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L443-L461) | DBOS 启动后发布 Planner、Price、Stock，再发 Stock v2。每次未经匹配试运行先返回 409，试运行后确认发布成功 |
| [动态发现与复用](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L230-L317) | Planner 依次委派 Price、Stock、Stock。三次请求只有两个子任务，各有 A2A ID，连同父级有三个独立 session ID。等待任一时一份完成，等待全部后读回 12 和 original North |
| [版本隔离](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L520-L552) | Stock v1 在等答案时发布无 MCP 的 v2。新对话明确选 green，使用新版规则且看不到 MCP 搜索工具。旧任务保留 blue 和旧规则。更新后同工作键仍返回旧 Task，换任务文本收到冲突 |
| [回答及回滚](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L463-L481) | 发布者无法替使用者作答。强制回滚后，答案和 DBOS 通知均为 0。重启后使用者回答，只有一条有效答案，任务结束后拒绝迟到提交 |
| [整个测试服务强杀](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L708-L794) | 价格已完成、库存已查 MCP 并在等待、父级等待全部。杀死包含 HTTP 和 DBOS 的进程，数据库及 MCP 夹具继续运行。同一应用版本、同一执行器标识重启后，模型仍拿到原随机回执，MCP 实际调用一次，父任务完成 |
| [到期和停止](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L574-L629) | 一秒无回答后关闭问题且不续跑模型。单独取消子工作流后 DBOS 为 CANCELLED，业务仍是 waiting，测试显式关闭后拒答，父任务仍可完成。另一组只取消根并传 `cancel_children=True`，子工作流仍为 PENDING，明确列出两个 ID 后都取消 |
| [实验 B，独立会话与崩溃](pydantic-conversation-store-20261218.md) | 同一 revision 并发保存一成一败，分支共享前缀且不修改源。提交后立即硬退出，重启后会话提交函数累计执行一次。另复现事务未开始时的独立提交，以及普通工具重放 |

**实测范围。** 实验 A 通过平台方法受理 Task，用测试回答函数、简化的业务状态和 `r.all_messages()` 续接当前任务。它未接入现有回答及停止 HTTP 路由，也未实现完整的八状态、等待边清理和权限撤销。实验 B 使用真实 Harness 存储和模拟业务表。[此前跨任务续聊验证](pydantic-ai-runtime-20261218.md#L9-L19)由另一组工作流完成。三项证据尚未在同一个生产路径同时成立。未测真实大模型选人质量、异机或跨代码版本接管、数据库整机故障、真实 Cube、远程写操作中途被杀和浏览器体验。

## 5. 哪些可以删，切换前还要做什么

| 范围 | 建议 |
| --- | --- |
| 原生执行 | 用 Python Agent、DBOS 和延迟提问替换 [Node 进程与工具通信](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L895-L962)、进程内问题等待和 DSH 续跑。保留业务受理、权限、状态转换及交付规则 |
| 历史和交付 | 重写 [Session 查询](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sessions.py#L20-L44)、[历史分支](../../apps/server/src/orchmesh/platform/session_forks.py)、[消息投影](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/dsh/events.py)、[成果解析](../../apps/server/src/orchmesh/platform/artifacts.py#L14-L35)。新库可从空会话开始。旧数据若需保留，可只读归档，在线服务不再需要 DSH 解析器 |
| 工具接入 | 补齐[模型探测](../../apps/server/src/orchmesh/model_settings.py#L13)、[初始化校验](../../apps/server/src/orchmesh/bootstrap.py#L8)、[Skill 导入和检查](../../apps/server/src/orchmesh/platform/skills.py#L90-L132)、[MCP 探测](../../apps/server/src/orchmesh/platform/mcp.py#L98-L106)及授权。只读已绑定 Skill 不开 Cube |
| 沙盒 | 依照[六个工具及重构计划](../development/cubesandbox-refactor-plan.md#L5-L11)，工作区读写和执行都接入同一台按需 Cube，平台保存工作区版本和成果。迁移时移除旧执行链内的 SSH、Helper、bwrap 和 Docker 执行回退。禁止接入宿主 Shell |
| 保留 | FastAPI、PostgreSQL、DBOS、平台任务与文件授权、现有界面协议。移除 DSH 不影响前端构建仍使用 Node |

建议按以下顺序验收。各轮使用独立测试库，禁止两套执行器同时处理同一个任务。

1. **先合并两个实验。** 用真实 Task、Answer 和成果表接 Harness 会话存储，把发布、跨用户委派、提问、强杀、回答、交付、下一轮追问和历史分支串起来。验证重复请求、同轮多问、截止时刻、取消竞争、父级尚未收到子级结果就崩溃和数据源事务重试，逐步消除模拟表和测试辅助入口。
2. **压测故障和升级。** 固定依赖与工作流版本，重做 PostgreSQL 与 DBOS 整体接管、异机恢复、跨代码版本兼容、并发委派同键、等待环、并发容量及回执未知。核对服务端重新鉴权，撤权、配置漂移或旧写者未清除时禁止继续派发。
3. **验证用户实际能否交付。** 用真实模型与同一批需求对照现有运行时，检查工具选择、长对话、Skill、MCP、六个工作区工具、Cube 接管和停止证据、成果下载、时间线与页面重连。替代路径全部通过后，删除 DSH 包和启动脚本，验收后端在未安装 DSH 的环境中可独立启动并完成上述任务。

## 复现

在仓库根目录运行。依赖已准备好的 `apps/server/.venv`（Python 3.12）、uv、Node、现有 `apps/runtime` 测试服务依赖和 Docker。只用 Docker 启动一次性 PostgreSQL，测试进程自行回收。命令不依赖真实用户或在线模型密钥。

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-project --isolated --python apps/server/.venv/bin/python --no-build --with 'pydantic-ai-slim[dbos,mcp]==2.82.0' --with "dbos==3.8.0" --with "pydantic-settings" --with "psycopg[binary]" --with httpx --with sqlalchemy --with 'pydantic-ai-harness==0.82.0' --with asyncpg python .scratch/cube-sdk-execution/probes/pa_catalog.py
```

会话实验的独立命令见[存储报告](pydantic-conversation-store-20261218.md#L35-L41)。两个脚本仅供本地调研，未纳入默认测试套件。
