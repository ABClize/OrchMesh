# OrchMesh V2 执行架构

2026-12-20 · `research` 分支 · [运行和切换手册](../development/task-runtime-v2.md) · [产品术语](../../GLOSSARY.md)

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
  Agent -->|新增消息| Store["Harness ConversationStore"]
  Store -->|借用业务事务连接| PG
  App -->|只按授权引用读取| Files
  App -->|快照与后续变化| Client
```

图中的 FastAPI 与智能体运行在同一个服务进程里。工具直接调用业务函数。所有业务任务共用一个 DBOS 队列。应用里的 [Tasks](../../apps/server/src/orchmesh/platform/tasks.py) 持有连接、资源名额和短暂预览，[durable.py](../../apps/server/src/orchmesh/platform/durable.py) 组合工作流。平台没有另一个 Agent 循环、消息转发表、常驻任务调度器或自研恢复队列。

### 直接复用什么

| 所有者 | 直接使用的能力 | 由 OrchMesh 决定 |
| --- | --- | --- |
| [DBOS 3.9.0](https://github.com/dbos-inc/dbos-transact-py/tree/3.9.0) | [事务入队、批量通知](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_client.py)、异步 SQLAlchemy 数据源、[持久接收](https://docs.dbos.dev/python/tutorials/workflow-communication)、取消与步骤重放 | 谁能发起或停止任务、哪些人在等、过期和结果的含义 |
| [Pydantic AI 2.83.0](https://github.com/pydantic/pydantic-ai/tree/v2.83.0) | Agent、模型适配、DynamicToolset、ToolSearch、延迟工具结果、用量限制和 [DBOSDurability](https://pydantic.dev/docs/ai/capabilities/durable_execution/dbos/) | 发布版本、冻结配置、调用授权、消息公开范围 |
| Harness 0.83.0 | [PostgresConversationStore](https://pydantic.dev/docs/ai/harness/conversation-store/)、AskUser、技能元数据、文件工具、[BoxLite 后端](https://pydantic.dev/docs/ai/harness/boxlite-sandbox/) | 每项任务的分支、问答批次、工作文件恢复、可交付文件 |
| [BoxLite 0.10.8](https://github.com/boxlite-ai/boxlite/tree/v0.10.8) | 本机微型虚拟机、磁盘、进程、只读卷与网络策略 | 申请名额、核对原实例、保存时机、确认旧写者退出 |
| FastAPI、PostgreSQL、SQLAlchemy | 账号、短事务、唯一约束、行锁、乐观并发和只读投影 | 版本、所有权、授权与收尾的业务规则 |

站内协作直接引用 Task。DSH Worker、内部 A2A、SSH 通道和原有代码执行容器已从任务路径移除。DSH 解码只用于只读旧记录和可选离线导入。执行时只走一种自托管虚拟机后端。选择它是因为官方 Workspace 已有可直接复用的本地后端，少维护一套命令协议、文件接口和远端接入服务。代价是依赖宿主 KVM，工作区封存与回收证明仍由平台维护。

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
- **用户停止**。单独的 DBOS 清理工作流负责取消执行、等待模型轮次退出、按创建树由叶到根回收环境并确认结局。收到停止请求不表示外部写入已经被撤销。无法确认退出时保持占用并退避重试。
- **能力边界**。已提交步骤可复用。模型服务在生成时进程死亡，若尚未保存响应且原截止时间仍有效，可能再次请求并计费。真正的外部扣款、发信等仍需提供方支持幂等键或可查询回执。平台没有跨系统恰好一次的承诺。

## 对话怎样延续

[history.py](../../apps/server/src/orchmesh/platform/history.py) 用账号作为 Harness 的 `scope`。每项任务有自己的 `session_key`。主任务从上一次成功的 `source_session + head` 分支开始，子任务从空历史开始。新任务重置模型请求预算，回答原问题保留原预算。失败、过期或取消的任务可查看已保存的片段，后续主任务继承它开始前的有效锚点。

[请求窗口](../../apps/server/src/orchmesh/platform/context.py)按完整用户请求切分，估算上下文并留出输出和格式开销。恢复输入先去掉明显放不下的继承历史，按 [Pydantic AI 的 Conversation 格式](https://pydantic.dev/docs/ai/core-concepts/message-history/)压缩保存。真正请求模型前再根据当前工具定义缩短继承部分。当前 Task 内的调用与返回成对保留，当前任务本身过大时提前失败。这个估算不会精确复刻各家 tokenizer。

工作流结果只带本任务的消息。保存时按 `new_message_index` 提取本轮增量，在原修订号上追加。完整历史仍由 Harness 管理。提示词面板使用两次裁剪位置之和，从原会话投影可见的输入。它不包含提供方私有推理或原始网络请求。DBOS 的恢复记录仍包含必要的输入与输出，应按对话数据保护。

[分支](../../apps/server/src/orchmesh/platform/session_forks.py)固定原消息锚点、检查点和当时获授权的输入。只读旧会话没有 Harness 锚点，只继承可展示的历史和授权文件。已结束主任务的旧下载不随下一轮编辑改变。浏览器重连先拿完整快照，之后只替换活动任务对应的后缀。预览在事务提交前可见，文件下载权只在成功提交时生效。

## 文件与命令在哪里运行

| 操作 | 执行位置 | 持久性 |
| --- | --- | --- |
| 纯对话、查阅所绑定 Skill 的 `read / glob / grep` | 平台按冻结版本读取获授权资料 | 不启动 VM，不能借只读权限运行脚本 |
| `read / glob / grep / write / edit / run_command` 操作工作区 | 首次需要时自动分配本机 VM，在该代内串行复用 | `/workspace` 保存普通文件和目录。进程、环境变量、临时目录、链接与特殊文件不会作为可续用状态 |
| 授权的材料和 Skill | 宿主专用只读目录经单个设备映射到 `/inputs`、`/skills`、`/seed` | 输入按 ID 和摘要核对。子任务不共享主任务的可写磁盘 |
| `present` | 读取受限大小的普通文件、校验、写成不可变副本 | 收到可公开的交付回执且 Task 成功才登记下载。每个文件上限 20 MiB |
| 网页和 MCP | 平台经独立授权的出站连接 | 不继承虚拟机的网络权限。按需模式仍会在平台端发现工具，模型通过 `search_tools` 选取参数 |

[分配和回收](../../apps/server/src/orchmesh/platform/sandboxes.py)先登记唯一创建名、容量和策略，再调用 [BoxLite](../../apps/server/src/orchmesh/platform/boxes.py)。工作进程重启时核对原名、实例 ID、镜像、CPU、内存和网络配置。已绑定实例丢失时拒绝创建同名空盘冒充原进度。旧操作结果不明时不把可能被写了一半的磁盘升级为新基线。

[保存](../../apps/server/src/orchmesh/platform/workfiles.py)在虚拟机内生成一次性归档，分块读取，宿主校验文件名、条目、总量和完整性，按摘要安装。默认最多 64 MiB、10,000 个条目。等待或正常结束前先记候选快照和关闭决定，再停止、核对宿主进程的启动时间与系统启动 ID、删除原实例并确认查不到该实例。[BoxLite 启动失败](https://github.com/boxlite-ai/boxlite/blob/v0.10.8/src/boxlite/src/litebox/state.rs#L472-L477)时可能留下无 PID 的记录。若没有活动进程且已知的旧进程已消失，可用 [SDK 非强制删除](https://github.com/boxlite-ai/boxlite/blob/v0.10.8/src/boxlite/src/runtime/rt_impl.rs#L1002-L1041)并复查。没有观测到进程时记录 `exited = null`，不能声称观察过进程退出。释放证据落库后才归还名额。数据库和文件系统不能原子提交，可能留下没有公开引用的候选文件。

一次任务同一时刻只有一台活动虚拟机。等待前保存并释放，恢复后可换新实例。镜像由 Buildx 一次性准备，命令在本机 KVM 内执行。OrchMesh 没有 SSH、常驻自建 Guest Helper 或独立 bwrap 执行器。BoxLite 的 Linux 宿主保护可能使用其自带的 bubblewrap。部署时仍需检查宿主权限和用户命名空间。

## 解释边界

这是**单机、单服务进程**的实现。`runtime.lock` 保护同一数据目录。同库不同目录的多副本、跨主机存储接管、PostgreSQL 主备切换、恶意租户隔离评估、自动清理所有失去引用的文件都不在当前验证范围。默认虚拟机断网。按域名放行依赖源后仍有 DNS 和获准站点的数据外发风险。应用数据库和持久文件都需要备份。

继续设计请先看[验收和已知限制](../development/task-runtime-v2.md)。取舍过程见[领域模型](multi-agent-collaboration.md)、[字段与事务提案](task-data-and-transactions.md)和[开源方案对照](../research/task-open-source-alternatives-20261220.md)。
