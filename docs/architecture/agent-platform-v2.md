# OrchMesh V2 执行架构

2026-12-21 · `orchmesh-v2.6` · [运行和切换手册](../development/task-runtime-v2.md) · [产品术语](../../GLOSSARY.md)

## 一次委派是怎么完成的

假设用户说“查价格和库存，做一份报价表”。主助手先分出价格和库存两项工作。库存助手问用户选哪个地区。用户这时离开，第二天在手机上打开对话，能看到原问题、已完成的价格和仍在等待的主助手。回答后主助手领取两份结果，运行脚本生成报价表。等用户说“改成含税价”，新任务会从上次成功的消息和工作文件继续。老报价表仍可原样下载。

```mermaid
flowchart TD
  Client["浏览器 · 请求、回答、停止"] --> App["FastAPI · 身份、权限、任务规则"]
  App -->|同一事务写入业务记录和调度指令| PG[("PostgreSQL")]
  DBOS["DBOS · 领取、等待、重放"] <--> PG
  DBOS -->|"execute_task → run_agent_turn"| Agent["Pydantic AI · 一轮智能体运行"]
  Agent --> Provider["模型服务"]
  Agent --> Tools["已授权的工具"]
  Tools -->|委派、等待、领取| App
  Tools -->|网页或 MCP| External["外部服务"]
  Tools -->|工作文件和命令| Guest["Harness Workspace · 本机 BoxLite"]
  Guest -->|校验、封存| Files[("本机不可变文件与快照")]
  DBOS -->|按任务事务追加本轮消息| Store["Harness ConversationStore"]
  Store -->|借用业务事务连接| PG
  App -->|只按授权引用读取| Files
  App -->|快照与后续变化| Client
```

图中的 FastAPI 与智能体运行在同一个服务进程里。工具直接调用业务函数。所有业务任务共用一个 DBOS 队列。应用里的 [Tasks](../../apps/server/src/orchmesh/platform/tasks.py) 持有连接、资源名额和短暂预览，[durable.py](../../apps/server/src/orchmesh/platform/durable.py) 组合工作流。平台没有另一个 Agent 循环、消息转发表、常驻任务调度器或自研恢复队列。

### 应用启动、运行与退出

[FastAPI 的 lifespan](../../apps/server/src/orchmesh/main.py) 进入 [worker](../../apps/server/src/orchmesh/platform/worker.py) 后，先取得进程独占权和数据目录锁。DBOS 在一个进程内共享注册表。第二个应用即使用另一个数据目录，也会在接触 DBOS 前被拒绝。只有成功取得运行权的应用可以清理资源。

| 阶段 | 负责的代码 | 边界 |
| --- | --- | --- |
| 启动一次 | [worker.py](../../apps/server/src/orchmesh/platform/worker.py)、[durable.py](../../apps/server/src/orchmesh/platform/durable.py) | 准备数据库、HTTP 和调度客户端。让工作流函数直接引用这个应用和数据源，构造一个可复用的 Agent，注册后再启动 DBOS。任何一步启动失败都按逆序清理已取得的资源 |
| 准备一轮 | [turn.py](../../apps/server/src/orchmesh/platform/turn.py) | 在事务中核对写权、读取历史、授权和按需 MCP 目录。只有全量模式的连接需要在事务外列举远端工具。DBOS 的 `read_turn` 保存本轮指令、模型配置、内置能力开关、远端工具描述和压缩历史。连接凭证、客户端和进程对象留在本机 |
| 执行一轮 | [agent.py](../../apps/server/src/orchmesh/platform/agent.py) | 每次进入 `Agent.run` 都把当前服务和已记录的 `Turn` 作为 `RunDeps` 传入。模型解析、工具和流式预览通过 Pydantic AI 上下文取得依赖。重放时重新检查模型端点，配置不符就停止 |
| 交出本轮 | [lifecycle.py](../../apps/server/src/orchmesh/platform/lifecycle.py)、[pauses.py](../../apps/server/src/orchmesh/platform/pauses.py) | 模型退出即释放名额。封存文件并确认退出后，在同一个事务内保存消息和待办或结果。预览保留到提交结束。恢复时根据原会话的延迟调用组装答案，整批齐备才能继续 |
| 关闭应用 | [worker.py](../../apps/server/src/orchmesh/platform/worker.py)、[boxes.py](../../apps/server/src/orchmesh/platform/boxes.py) | 停止本进程的执行协程，释放 DBOS 注册和连接，停止专用目录中的运行中虚拟机并保留磁盘。未完成的任务仍可由同版本服务接管 |

正常关机不会替用户取消工作。一个 Task 从受理到交付由一个 `execute_task` 工作流负责。每次需要模型时，它调用独立的 `run_agent_turn`，这样等待用户的时间不会消耗下一轮的执行时限。只有明确请求停止才调度 `close_tasks`。三个工作流都使用 DBOS 原生调度。

### 直接复用什么

| 所有者 | 直接使用的能力 | 由 OrchMesh 决定 |
| --- | --- | --- |
| [DBOS 3.9.0](https://github.com/dbos-inc/dbos-transact-py/tree/3.9.0) | [事务入队、批量通知](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_client.py)、异步 SQLAlchemy 数据源、[持久接收](https://docs.dbos.dev/python/tutorials/workflow-communication)、取消与步骤重放 | 谁能发起或停止任务、哪些人在等、过期和结果的含义 |
| [Pydantic AI 2.83.0](https://github.com/pydantic/pydantic-ai/tree/v2.83.0) | Agent、模型适配、Capability、DynamicCapability、FunctionToolset、DynamicToolset、ToolSearch、延迟工具结果、用量限制和 [DBOSDurability](https://pydantic.dev/docs/ai/capabilities/durable_execution/dbos/) | 发布版本、冻结配置、调用授权、消息公开范围 |
| Harness 0.83.0 | [PostgresConversationStore](https://pydantic.dev/docs/ai/harness/conversation-store/)、AskUser、技能元数据、文件工具、[BoxLite 后端](https://pydantic.dev/docs/ai/harness/boxlite-sandbox/) | 每项任务的分支、问答批次、工作文件恢复、可交付文件 |
| [BoxLite 0.10.8](https://github.com/boxlite-ai/boxlite/tree/v0.10.8) | 本机微型虚拟机、磁盘、进程、只读卷与网络策略 | 申请名额、核对原实例、保存时机、确认旧写者退出 |
| FastAPI、PostgreSQL、SQLAlchemy | 账号、短事务、唯一约束、行锁、乐观并发和只读投影 | 版本、所有权、授权与收尾的业务规则 |

站内协作直接引用 Task。DSH Worker、内部 A2A、SSH 通道和原有代码执行容器已从任务路径移除。DSH 解码只用于只读旧记录和可选离线导入。执行时只走一种自托管虚拟机后端。选择它是因为官方 Workspace 已有可直接复用的本地后端，少维护一套命令协议、文件接口和远端接入服务。代价是依赖宿主 KVM，工作区封存与回收证明仍由平台维护。

## 工具怎样注册和执行

用户说“请库存助手查一下上海的库存”时，拥有协作权限的助手先看到一行协作能力说明。模型调用 `load_capability(id="collaboration")` 后，下一次请求才包含协作指引和五个函数。用 `discover_agents(query="库存")` 查询候选，按准确 ID 和版本委派。无协作权限的任务看不到这组说明，猜出函数名也不能调用。

1. [agent.py](../../apps/server/src/orchmesh/platform/agent.py) 在 DBOS 启动前注册同一个 Agent 的所有能力。[tools.py](../../apps/server/src/orchmesh/platform/tools.py) 通过 `DynamicToolset(per_run_step=False)` 组装基础工具和已授权的 MCP 工具，通过 `DynamicCapability` 按本轮授权返回 `Capability(defer_loading=True)` 或 `None`。不需要额外的分类模型。
2. 执行轮次只携带 [Turn](../../apps/server/src/orchmesh/platform/turn.py) 和压缩历史。进程只缓存本地函数签名和随应用提供的固定指引。函数签名、字段约束和文档由 `FunctionToolset` 生成参数定义、校验和分发。框架可以在本地构造函数，未展开的组不会在普通聊天中提交完整参数。官方 `DBOSDurability` 记录工具步骤。
3. [RunDeps](../../apps/server/src/orchmesh/platform/dependencies.py) 传入服务、任务和写入代次。能力加载不改变授权。执行和复用回执前都要在数据库中复核。单轮工具串行，独立子任务可并行。

| 模型可见范围 | 函数及关键约束 |
| --- | --- |
| 基础工具 | Harness 的提问工具、现有检索，按权限提供偏好保存、网页、`read`。有延迟能力时提供 `load_capability`。读取已绑定的 Skill 不申请 VM |
| [authoring](../../apps/server/src/orchmesh/platform/author_tools.py) | 查找和预览 Skill、列出 MCP 连接、查阅和保存智能体草稿。只供有作者权限的任务。编辑时省略字段保留原值，空列表清空，拒绝显式 `null` |
| [skill_authoring](../../apps/server/src/orchmesh/platform/author_tools.py) | 只含 `save_skill_draft`，另需执行权。先编写工作区目录，校验后保存私稿。发布仍由用户确认 |
| [collaboration](../../apps/server/src/orchmesh/platform/collaboration_tools.py) | 发现、委派、列举、等待、领取。等待只返回状态。领取和转交材料都要核对任务关系 |
| [workspace](../../apps/server/src/orchmesh/platform/workspace_tools.py) | 只有 Skill 阅读权限时仅可在已绑定目录用 `glob`、`grep`。有执行权限时增加 `write`、`edit`、`run_command`、`present`。展开能力本身不分配虚拟机 |

**系统提示与 Skill**　[默认指令](../../apps/server/src/orchmesh/prompts/platform.md)保留授权、核实和交付原则。工具操作步骤随组展开。智能体名单从常驻提示移除。查询助手、草稿和 MCP 连接默认每页 5 项，最多 20 项。Skill 查询默认 5 项，最多 50 项。长说明和文件列表可分段预览。个人偏好从最近 20 条中选取，合计最多 4,096 个字符，放不下的整条略过。

[Skill 选择](../../apps/server/src/orchmesh/platform/capabilities.py)把手输斜杠和菜单选择合并，每次最多显式选择 30 项。菜单批量取元数据。导入时通过 Harness `Skills.load` 解析。运行时仅向核准的默认助手提供[受信内置指引](../../apps/server/src/orchmesh/platform/skill_runtime.py)，需匹配系统目录记录和整包修订。短的 `agent-creator` 正文由 `SkillDefinition.render` 随创建组提供。较长的 `skill-creator` 按需读取。显式选择前者通过 `before_run` 预开创建组，后者预开工作区和技能存稿组。普通绑定仅提供名称和前 200 个描述字符。私稿和第三方文件只当资料，不能触发内置指引。

**MCP**　[连接探测](../../apps/server/src/orchmesh/platform/mcp.py)将按需工具声明和独立目录修订保存在原有探测记录中，API 仅返回名称和摘要。受理任务时固定连接和目录修订。[远端工具](../../apps/server/src/orchmesh/platform/remote_tools.py)按定义设置 `defer_loading`，交给官方 `ToolSearch`。本地搜索每次最多命中 5 项。没有目录或修订不一致时不自动连接远端补齐。全量加载的连接仍按轮列举。

真正调用按需工具时，在同一 MCP 会话核对目标声明，复核当前任务、授权和修订，再登记操作并发送。变更或无法核实时拒发。平台拒绝外部 schema 引用，使用 Draft 2020-12 补足 `Tool.from_schema` 跳过的参数校验。凭据仅在平台端使用。支持原生搜索的模型接口可能接收附带延迟标记的定义，不能把模型当时可用的工具数量等同于网络字节数。

**错误与恢复**　参数无效时，模型收到字段位置和错误类别，可修正后重新请求。已知业务拒绝在持久步骤内转为 `ToolFailed`。已进入函数的内部数据错误不会被当作可重试的输入错误。结果未知的写入仍走核实流程。[时间线](../../apps/server/src/orchmesh/platform/transcript.py) 隐藏流式生成中、参数被拒和结果未知的调用参数，保留已确认的问答和等待信息。原始模型调用和 DBOS 记录仍可能含用户输入，应按对话数据保护。

## 六张表各记录哪件事

[ORM 和索引](../../apps/server/src/orchmesh/storage.py) · [数据库迁移](../../apps/server/migrations/platform_versions/r20261220_task_control.py) · [领取记录](../../apps/server/migrations/platform_versions/s20261220_collect_results.py)

| 表 | 保存的事实 | 最关键的约束 |
| --- | --- | --- |
| `task` | 身份、归属、版本、时间、当前暂停、写入代次和结局 | 同一对话只有一个未结束的主任务。用户请求号在账号内唯一，工作键在同根的子任务中唯一 |
| `task_input` | 原始请求与引用、执行配置、分支起点、重做来源 | 受理后保持不变。已发布的完整定义由版本取回，仅存任务级差异。模型密钥与 MCP 凭据留在配置端 |
| `delegation` | 调用方、执行轮次、工具调用号、目标、是否复用、首次领取时间 | 调用重放返回原目标。同一目标可以被不同调用者复用 |
| `pending_action` | 等用户、等任务、待核实和收尾，包含截止时间及已冻结的结果 | 主键为任务、暂停批次、调用号。一项待办最多结算一次 |
| `task_operation` | 操作号、代次、工具、入参摘要、回执 | 同一任务至多一个未确认操作。外部请求发出前登记意图 |
| `sandbox_binding` | 创建名、代次、实例 ID、镜像和策略、检查点、退出证据 | 每任务至多一条未释放记录。未证实退出时保留占用 |

原有 Task 从 29 列变为 17 列。保留的字段可以按四组读。

- `id / owner_id / conversation_id / root_id / parent_id` 定位归属和创建树。
- `request_key / version_id` 确定本次请求和执行版本。
- `created_at / started_at / stop_requested_at / finished_at / admin_hidden_at` 分开记录发生时间。管理端隐藏不改变执行结果和去重。
- `pause_id / writer_epoch / revision / outcome / resolution` 控制续跑、并发与结果引用。完整消息、问题列表、运行配置、协议 ID、虚机状态和清理进度已退出主表。

账号、对话、智能体版本、文件授权、DBOS 内部表和 Harness 会话表另计。按项目约定，业务表无外键。每次业务写入显式核对账号、对话、根任务和目标，先锁根行再锁具体成员。该锁保护同一协作的短事务，模型、虚拟机和外部网络调用在锁外进行。


## 状态与事务边界

`Task.status` 由时间、`pause_id` 和 `outcome` 推导，Python 和 SQL 使用相同优先级。已经结算先看结局，随后依次检查停止请求、暂停、首次接手和受理。模型生成中、等沙盒名额、正在保存等信息只用于显示活动。

```mermaid
stateDiagram-v2
  [*] --> accepted: 受理并入队
  accepted --> running: 首次接手
  accepted --> cancelling: 启动前停止
  running --> waiting: 待办或收尾
  waiting --> running: 同批结果齐备
  running --> cancelling: 请求停止
  waiting --> cancelling: 请求停止
  cancelling --> cancelled: 已撤权且完成回收
  running --> succeeded: 成果提交
  running --> failed: 失败收尾完成
  waiting --> expired: 问题过期且收尾完成
  waiting --> failed: 恢复失败或失败收尾结束
  waiting --> succeeded: 成功收尾结束
```

终态不可逆。`expired` 处理等待用户过期，模型调用时间超限记作 `failed`。确认结果未知的待办没有自动过期时间，用户可确认已知悉或停止。模型正常返回时如果还有自己创建的活跃子任务，先保存候选结论，等它们都结束再结算。失败或过期会先停止尚活跃的直属子树。子任务失败只说明那项工作结束，由调用者根据结果决定主任务如何交付。

### 哪些写入必须一起提交

| 业务动作 | 同一 PostgreSQL 事务内 | 提交失败时 |
| --- | --- | --- |
| [提交请求](../../apps/server/src/orchmesh/platform/admission.py) | 锁定对话、核权和查重、冻结输入、写主任务、`enqueue_in_transaction` | 无孤立工作流。原请求号可重试。换参数复用同一号会冲突 |
| [安排工作](../../apps/server/src/orchmesh/platform/coordination.py) | 锁根、查调用号和工作键、核对版本与文件。新建时写任务和入队，随后写委派关系 | 重放按调用号取原结果。复用现有工作只增加关系 |
| 首次接手 | 校验可接手、递增写入代次、按上次确认的锚点创建 Harness 分支 | 找不到原历史则明确失败，避免偷偷从空上下文回答 |
| [发布等待](../../apps/server/src/orchmesh/platform/pauses.py) | 保存本轮新增消息和待返回的调用、写暂停编号与本批全部待办、检查环与已完成目标 | 公开记录看不到半批提问。已完成的目标当场满足等待 |
| 回答、确认或晚到回执 | 校验归属、批次、调用号和期限，写结果、增加修订号，用 `send_bulk_in_transaction` 唤醒 | 完全相同的回答可重复提交，答案不同或来自已失效批次会被拒绝 |
| 继续 | 任务持有该暂停号且全部待办已解决，清除暂停、推进代次、返回原调用结果和状态 | 多次通知不会发起第二轮。未齐时继续用 DBOS 等待 |
| [成功或失败收尾](../../apps/server/src/orchmesh/platform/lifecycle.py) | 检查子树和虚机已释放、写结局。成功才登记成果引用。满足条件的所有等待者同时冻结结果并发出通知 | 任一步失败整笔回滚。单独的失败事务只能处理原来的接手、轮次或暂停 |
| 请求停止 | 校验目标任务号和对话，逐项撤销该创建子树的写权，事务入队 `close_tasks` | 旧页面的停止按钮不能停止后续请求。实际取消和退出确认在锁外完成 |

[dispatch.py](../../apps/server/src/orchmesh/platform/dispatch.py) 把调用者的 SQLAlchemy 连接传给 DBOS。工作流里的业务事务使用 `AsyncSQLAlchemyDatasource.transaction` 和同一业务引擎。Harness 借用该事务里的 asyncpg 连接。三者要指向**同一个 PostgreSQL 数据库**。不能把 DBOS 系统表移到另一个库后继续假设提交是原子的。

### 创建、等待、领取是三种关系

1. `parent_id` 只记录创建者，确定停止和收尾的范围。相同根任务内，`work_key` 加等价请求可复用同一份工作。显式重做有新身份和 `retry_of`。
2. `wait_for_tasks` 针对本根内的目标集合，按 `any` 或 `all` 冻结满足条件那一刻各目标的状态。已结束包括失败、取消和过期。等待图还包含父任务最终必须等待直属子任务的隐式边，用 `graphlib.TopologicalSorter` 拒绝环。业务结果取自待办表，DBOS 消息仅提示重新检查。
3. `get_task_result` 只给有委派记录的调用者。第一次领取成功结果时，写入 `collected_at`，其已发布文件才能进入调用者的只读输入。仅在关系图上看到任务、等待它结束或猜到文件编号都不足以获得授权。

库存和报告助手可以共用一次价格查询。若报告助手只复用了库存助手发起的查询，停止报告助手不会停止查询。停止原创建者会停止其尚未结束的子树。其他调用者仍能看到查询被取消。


## 一个 Task 如何恢复

`execute_task(task_id)` 是每项业务工作的持久工作流。同一 Task 可以经历多次 `run_agent_turn`。一轮内部可能多次请求模型、调用多个工具。每轮单独使用 DBOS 子工作流，已经返回的轮次恢复时直接取记录，用户几小时后回答不会重新进入已超时的旧 Agent 运行。

```mermaid
sequenceDiagram
    participant R as 主任务
    participant D as PostgreSQL 与 DBOS
    participant S as 库存任务
    participant U as 用户
    R->>D: 写委派与子任务并入队
    D->>S: 接手原编号
    R->>D: 等待结果，保存并释放资源
    S->>D: 保存消息与地区问题，释放资源
    Note over D: 进程可在这里重启
    D-->>U: 重连看到同一问题和截止时间
    U->>D: 答案、暂停批次、调用号
    D-->>S: 检查原待办并续跑
    S->>D: 提交结果和成果，冻结等待结果
    D-->>R: 唤醒主任务
    R->>D: 领取结果及文件授权
    R->>D: 生成并提交最终交付
```

- **接管同一项工作**。工作流重放可继续沿用未撤销的 `Claim`。执行者写入前核对任务、用户、根、对话和 `writer_epoch`。恢复等待和停止会推进代次。进程重启次数不等于代次。`revision` 另行保护 ORM 更新，Harness 的 `revision` 保护会话追加。
- **等待**。保存消息和待办后用 `DBOS.recv_async` 等待 `pause/<批次>`。超时从数据库截止时间计算。等待者不占模型名额、数据库连接或虚拟机。共用队列不设置会被父任务占满的运行数上限。模型名额只在真正运行一轮时取得。
- **中断外部调用**。[操作记录](../../apps/server/src/orchmesh/platform/operations.py)以任务代次、模型步骤和调用号定位一次操作，并核对工具和操作内容的摘要。写文件、改脚本、执行命令和 MCP 先登记再派发。重放时有回执就复用，无回执就停下核实。确认未知后同一任务不会因超时参数改变而重发原命令。写入和编辑按工作区相对路径、内容和替换片段去重，变更校验条件也不会重发。MCP 参数保留原义，同根下相同连接、工具和参数的再次提交会被拦截。记录不能证明改写参数、另一个连接或全新请求在外部系统里语义等价。
- **用户停止**。清理工作流调用 `DBOS.cancel_workflows_async` 取消执行及其轮次，再按创建树由叶到根结算。若本机工具仍在清理，通过退出事件等它结束，等待期间不占数据库事务。即使本机没有活跃轮次，也要独立确认旧虚拟机已退出。收到停止请求不表示外部写入已经被撤销。无法确认退出时保持占用并退避重试。
- **能力边界**。已提交步骤可复用。模型服务在生成时进程死亡，若尚未保存响应且原截止时间仍有效，可能再次请求并计费。真正的外部扣款、发信等仍需提供方支持幂等键或可查询回执。平台没有跨系统恰好一次的承诺。

## 对话怎样延续

[history.py](../../apps/server/src/orchmesh/platform/history.py) 用账号作为 Harness 的 `scope`。每项任务有自己的 `session_key`。主任务从上一次成功的 `source_session + head` 分支开始，子任务从空历史开始。新任务重置模型请求预算，回答原问题保留原预算。失败、过期或取消的任务可查看已保存的片段，后续主任务继承它开始前的有效锚点。

[请求窗口](../../apps/server/src/orchmesh/platform/context.py)按完整用户请求切分，估算上下文并留出输出和格式开销。恢复输入先去掉明显放不下的继承历史，按 [Pydantic AI 的 Conversation 格式](https://pydantic.dev/docs/ai/core-concepts/message-history/)压缩保存。在 `prepare_model_request` 中用当前模型的 `prepare_request` 解析本次工具声明，再按最终声明缩短继承部分并记录名称。当前 Task 内的调用与返回成对保留，当前任务本身过大时提前失败。这个估算不会精确复刻各家 tokenizer。

同一 Task 的提问、等待和重放保留框架记录的能力加载和 MCP 搜索结果。新 Task 只处理继承前缀的副本，移除旧的指令、加载及工具可见性记录，保留调用配对、回答和真实业务回执。模型输入与提示词面板共用这一投影，原始会话不改写。

轮次工作流返回压缩后的本任务会话和可选的最终文本。待办来自 `Conversation.deferred_tool_requests`，每个待办只存自身的业务内容。恢复时调用 Pydantic AI 的 `build_results` 和 `remaining` 检查回答。保存时按 `new_message_index` 提取本轮增量，在原修订号上追加。完整历史仍由 Harness 管理。提示词面板使用两次裁剪位置之和，从原会话投影可见的输入。它不包含提供方私有推理或原始网络请求。DBOS 的恢复记录仍包含必要的输入与输出，应按对话数据保护。

[分支](../../apps/server/src/orchmesh/platform/session_forks.py)固定原消息锚点、检查点和当时获授权的输入。只读旧会话没有 Harness 锚点，只继承可展示的历史和授权文件。已结束主任务的旧下载不随下一轮编辑改变。浏览器重连先拿完整快照，之后只替换活动任务对应的后缀。预览在事务提交前可见，文件下载权只在成功提交时生效。

## 文件与命令在哪里运行

| 操作 | 执行位置 | 持久性 |
| --- | --- | --- |
| 纯对话、查阅所绑定 Skill 的 `read / glob / grep` | 平台按冻结版本读取获授权资料 | 不启动 VM，不能借只读权限运行脚本 |
| `read / glob / grep / write / edit / run_command` 操作工作区 | 首次需要时自动分配本机 VM，在该代内串行复用 | `/workspace` 保存普通文件和目录。进程、环境变量、临时目录、链接与特殊文件不会作为可续用状态 |
| 授权的材料和 Skill | 宿主专用只读目录经单个设备映射到 `/inputs`、`/skills`、`/seed` | 输入按 ID 和摘要核对。子任务不共享主任务的可写磁盘 |
| `present` | 读取受限大小的普通文件、校验、写成不可变副本 | 收到可公开的交付回执且 Task 成功才登记下载。每个文件上限 20 MiB |
| 网页和 MCP | 平台经独立授权的出站连接 | 不继承虚拟机的网络权限。按需模式搜索探测目录，执行时才联系服务核实并调用 |

[分配和回收](../../apps/server/src/orchmesh/platform/sandboxes.py)先登记唯一创建名、容量和策略，再调用 [BoxLite](../../apps/server/src/orchmesh/platform/boxes.py)。工作进程重启时核对原名、实例 ID、镜像、CPU、内存和网络配置。已绑定实例丢失时拒绝创建同名空盘冒充原进度。旧操作结果不明时不把可能被写了一半的磁盘升级为新基线。

[保存](../../apps/server/src/orchmesh/platform/workfiles.py)在虚拟机内生成一次性归档，分块读取，宿主校验文件名、条目、总量和完整性，按摘要安装。默认最多 64 MiB、10,000 个条目。等待或正常结束前先记候选快照和关闭决定，再停止、核对宿主进程的启动时间与系统启动 ID、删除原实例并确认查不到该实例。[BoxLite 启动失败](https://github.com/boxlite-ai/boxlite/blob/v0.10.8/src/boxlite/src/litebox/state.rs#L472-L477)时可能留下无 PID 的记录。若没有活动进程且已知的旧进程已消失，可用 [SDK 非强制删除](https://github.com/boxlite-ai/boxlite/blob/v0.10.8/src/boxlite/src/runtime/rt_impl.rs#L1002-L1041)并复查。没有观测到进程时记录 `exited = null`，不能声称观察过进程退出。释放证据落库后才归还名额。数据库和文件系统不能原子提交，可能留下没有公开引用的候选文件。

一次任务同一时刻只有一台活动虚拟机。等待前保存并释放，恢复后可换新实例。镜像由 Buildx 一次性准备，命令在本机 KVM 内执行。OrchMesh 没有 SSH、常驻自建 Guest Helper 或独立 bwrap 执行器。BoxLite 的 Linux 宿主保护可能使用其自带的 bubblewrap。部署时仍需检查宿主权限和用户命名空间。

## 解释边界

这是**单机、单服务进程**的实现。`runtime.lock` 保护同一数据目录。同库不同目录的多副本、跨主机存储接管、PostgreSQL 主备切换、恶意租户隔离评估、自动清理所有失去引用的文件都不在当前验证范围。默认虚拟机断网。按域名放行依赖源后仍有 DNS 和获准站点的数据外发风险。应用数据库和持久文件都需要备份。

继续设计请先看[验收和已知限制](../development/task-runtime-v2.md)。取舍过程见[领域模型](multi-agent-collaboration.md)、[字段与事务提案](task-data-and-transactions.md)和[开源方案对照](../research/task-open-source-alternatives-20261220.md)。

2026-12-21 的后续研究包含[技术栈与耦合审视](../research/v2-stack-coupling-20261221.md)、[Task、Workflow 和 Agent Run 的职责与对照实验](../research/task-workflow-agent-run-20261221.md)以及 [Harness 源码核对](../research/harness-task-evidence-20261221.md)。其中的删减方案只在隔离副本试验，本文描述当前运行路径。

协作专题见[创建、委派、等待、领取与停止](../research/collaboration-model-20261221.md)、[T3 Code 与 Orca 源码对照](../research/collaboration-peer-systems-20261221.md)和[隔离实验](../research/collaboration-experiments-20261221.md)。单项等待并领取、改进混合等待检查均为实验方案。

[共享任务的归属与停止范围](../research/shared-work-ownership-20261221.md)比较了由主助手或不同分支先创建同一工作的结果，包含重启验收和分支停止的交互建议。

[任务发现与按编号复用](../research/task-discovery-20261221.md)在隔离副本验证了去掉模型所填工作键的方案。当前运行版本仍使用 `work_key`。

[委派时的上下文与权限](../research/context-sharing-20261221.md)区分直接对话、委派和跨分支复用，记录了[双账号、故障恢复与 BoxLite 验收](../research/context-sharing-experiments-20261221.md)。关闭子任务记忆只在隔离副本试验，当前运行版本仍允许读取和写入。

[工具权限与资源授权](../research/resource-grants-20261221.md)整理 MCP、Skill、知识和文件在发布、委派及撤销时的边界。受理时固定连接修订和按需目录修订已落地。回执入库时追加复查的方案见[隔离实验](../research/resource-grants-experiments-20261221.md)。

[智能体发布与版本](../research/agent-publication-20261221.md)分析草稿、试运行、旧对话升级与下架。[隔离对照](../research/agent-publication-experiments-20261221.md)验证了让线上直接使用作者选中的试跑版本。当前服务仍在发布时重新创建版本。

[用默认助手创建智能体](../research/agent-authoring-20261221.md)梳理了自然语言改稿、试运行和作者确认。[服务对照](../research/agent-authoring-experiments-20261221.md)验证了聊天与网页并发编辑及独立试跑，当前产品仍需到管理页发布。

[默认助手的能力模块与按需加载](../research/assistant-capabilities-20261221.md)区分授权、模型可见性和实际执行。[八组隔离实验](../research/assistant-capabilities-experiments-20261221.md)对比助手目录分页、按组加载指引与工具、统一搜索和 MCP 目录复用。按组加载、分页查询和本地搜索已在 v2.6 落地，见[服务验收](../development/task-runtime-v2.md#默认助手按需加载验收)。

[默认助手的上下文与记忆](../research/assistant-context-20261221.md)整理系统指令、历史、偏好、知识和子任务结果的取舍。[六组服务对照](../research/assistant-context-experiments-20261221.md)验证请求副本与证据分段，[压缩与恢复实验](../research/assistant-context-compaction-20261221.md)记录直接挂载自动压缩与现有历史下标的冲突。当前运行版本仍按用户轮次裁切旧历史。

[用户交互与人工介入](../research/human-interaction-20261221.md)区分提问、发布确认、执行前审批和结果核实。[服务实验](../research/human-interaction-experiments-20261221.md)验证了答复并发、停止、超时和重启。一次性工具审批和任务结束后的独立提醒仅在隔离副本验证，当前版本仍只接受问卷和知悉结果未知两类人工答复。

[工具执行与副作用](../research/tool-effects-20261221.md)区分模型调用号、业务操作号和尝试次数，梳理了本地事务、文件、命令与 MCP 各自的重试条件。[服务与 BoxLite 实验](../research/tool-effects-experiments-20261221.md)复现了工具报错后重复写入。按原号查证、接收方去重和保留迟到证据仅在实验副本验证。

[智能体运行时整体设计](../research/runtime-architecture-20261221.md)串起受理、委派、模型运行、等待、交付和停止，按源码列出可复用和可删的部分。[隔离实验](../research/runtime-architecture-experiments-20261221.md)复现了同进程第二个应用启动失败时关闭原有工作流服务的问题，验证了启动互斥、显式依赖、缩小重放数据和跨任务文件继承。上述改动已进入 `orchmesh-v2.4`，见[本轮验收](../development/task-runtime-v2.md#2026-12-21-运行时重构验收)。[原生工具改造](../research/runtime-architecture-tools-20261221.md)已进入 `orchmesh-v2.5`，见[工具验收](../development/task-runtime-v2.md#2026-12-21-工具体系验收)。
