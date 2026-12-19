# Task 存什么，谁来保证一次提交

> 这是重构前的方案。当前运行方式见 [V2 架构](../architecture/agent-platform-v2.md)和[切换与验收](../development/task-runtime-v2.md)。旧源码和实验请对照 [2c05332](https://github.com/ABClize/OrchMesh/tree/2c05332)。

2026-12-20 · 从零设计的提案，基于 OrchMesh [79919a2](https://github.com/ABClize/OrchMesh/commit/79919a2aeeb814aaed79676f4e324b264becad11)。不要求兼容 DSH 日志、A2A 内部身份或旧表布局。提案撰写时应用和数据库尚未切换。

[领域模型](multi-agent-collaboration.md) · [可执行表结构](../../.scratch/task-data-model/schema.sql) · [故障与并发实验](../research/task-transaction-experiments-20261220.md) · [其他开源项目对照](../research/task-open-source-alternatives-20261220.md)

**建议直接复用 DBOS 的事务入队、消息与恢复，Pydantic AI Harness 的会话存储，以及 PostgreSQL 的约束和行锁。** Task 主表从 29 列减到 17 列，删除可独立改写的 `status`。保留八种用户可见阶段，只保存能够判定它们的事实。业务代码集中在授权、复用、交付条件和未决操作上。

举例，价格助手查完价格，报告助手和成本助手都在等这个结果。价格助手提交一次，保存完整对话、确认价格任务成功、固定两份等待结果，并给两个等待者发通知。任何一项写入失败，整笔回滚。提交后立刻宕机，恢复时两位助手拿到同一份结果。这条路径已在临时数据库跑通。

## 1. 开源组件能直接省掉哪些开发

| 直接复用 | 用在哪 | 仍由平台负责 |
| --- | --- | --- |
| [DBOSClient 事务入队](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_client.py#L807-L832) | 接受任务、接受委派、安排取消和清理。业务写入与工作流入队共用连接 | 同一请求是否换了参数，调用者是否有权复用这项工作 |
| [DBOS 事务通知和批量通知](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_client.py#L1288-L1321) · [批量入口](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_client.py#L1376-L1405) | 回答、子任务结束和接管后唤醒。单库内不另建消息转发表、轮询发送进程或 Redis 队列 | 选出应该唤醒谁，冻结哪些结果，旧通知是否仍有效 |
| [AsyncSQLAlchemyDatasource](https://docs.dbos.dev/python/tutorials/transaction-tutorial) | 工作流内的事务函数同时保存业务变更和步骤返回值。重放时可直接读回，不用自己建步骤去重表 | 返回小而稳定的决定和引用。模型、文件、网络操作放在可能重试的数据库事务外 |
| [PostgresConversationStore](https://pydantic.dev/docs/ai/harness/conversation-store/) | 保存原始模型消息、工具调用与结果、待处理请求、修订和分支。复用 `save / load / load_entries / fork` | 会话所有人、任务起止边界、可见内容、文件绑定和分支授权 |
| [DeferredToolRequests 与 DeferredToolResults](https://pydantic.dev/docs/ai/tools-toolsets/deferred-tools/) | 由框架保存并校验原始调用号和模型协议 | 用户可操作的题面、期限、是否已答、依赖条件、可公开的结果 |
| [AskUser 与 ask_user_result](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/ask_user/_toolset.py#L45-L78) | 可接管单选、多选、手填和整组答案校验，并生成原工具所需的返回值。见[七个用例](../../.scratch/task-data-model/task_transactions.py#L398-L434) | 服务端从已保存的题面映射选项和标题，固定答题者身份、截止时间和原调用号。时间到期与主动拒答分别处理 |
| [PostgreSQL 部分唯一索引](https://www.postgresql.org/docs/16/indexes-partial.html)、[行锁](https://www.postgresql.org/docs/16/explicit-locking.html)与条件更新 | 防止同对话双写、重复创建和迟到覆盖。无需另设分布式锁服务 | 所有写入走统一的事务函数，所有权、根任务和当前执行代次都要核对 |
| [Python graphlib](https://docs.python.org/3.12/library/graphlib.html) | 根任务锁内校验活动父子收尾义务与等待边合在一起后是否有环 | 首版可保守拒绝未满足的任一等待环。只用它查环，任务调度交给 DBOS |

**当前就能做。** 项目锁定的 [DBOS 3.3.0](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/pyproject.toml#L5-L18) 已有[入队](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_client.py#L347-L373)和[单条及批量通知](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_client.py#L655-L761)。这部分可以先落地。Pydantic AI 2.83.0 的 [DBOS 扩展最低要求 3.4.0](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pyproject.toml#L204)，联合实验使用 3.9.0。必须单独验收升级。核心库 DBOS、Pydantic AI Slim、Harness、SQLAlchemy 在本轮版本的发行包中均标注 MIT。

**暂不增加第二套工作流或状态机。** LangGraph 的中断编号、Temporal 的受理和完成分离值得借鉴。将它们接成第二套执行历史会增加对账工作。transitions 不能替数据库裁决并发提交。[PostgresStepStore](../research/pydantic-conversation-store-20261218.md#L24) 可选择性用于诊断，避免用它再做一条恢复路径。DBOS 内部表只在实验中只读观察，业务查询不依赖其字段或清理周期。

### 现成的 Task 能直接替代哪些工作

| 上游对象 | 建议复用的层次 | 为什么仍需保留平台 Task |
| --- | --- | --- |
| Harness [Planning](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/planning/_types.py#L12-L59) | 展示模型列出的计划和步骤依赖。需要这类清单时再引入 | `PlanItem.status` 可由模型更新。模型勾选「已完成」不能授予文件读取权或宣告子任务交付 |
| Harness [SubAgents](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/README.md#L402-L407) | 回答当前轮的短分工。普通函数能完成的直接做成工具 | 当前持久子助手不能独立追问、收消息或续接。DBOS 下请求后台还会退到前台。需要独立权限、等待和恢复的分工单独建 Task |
| DBOS [wait_first_async](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_dbos.py#L2310-L2325) | 仅关心某个工作流结束时可直接等待 | [查询按工作流状态取一项](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_sys_db.py#L3534-L3560)，未按业务提交时间排序。多个结果已到时不能还原首个交付时其他成员的状态，故产品等待保存当时快照 |
| Harness [PGTaskDurability](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/pgtask/_capability.py#L72-L93) | 另选持久执行引擎时的候选，本轮只读源码 | 将模型和工具调用记录在 pgtask 步骤里，职责和现有 DBOS 持久执行重合，未提供本项目的业务归属与交付规则 |

**开源版的容量约束。** 沿用[现有队列](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L207-L223)，限制模型或虚机的实际占用。等待时释放这些稀缺资源。不要给共用工作流队列设置会被父任务占满的并发限制，见[单名额对照](../research/collaboration-recovery-20261219.md#L51-L54)。本轮不依赖 Enterprise 的 `suspend=True`。

## 2. Task 主表逐字段取舍

[原 Task 的 29 列](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/storage.py#L202-L238)中，11 列保留原职责或改名，18 列转移或删除，再增加 6 列，得到[17 列主表](../../.scratch/task-data-model/schema.sql#L5-L31)。这是控制并发和所有权的设计取舍，不能据此推算磁盘节省比例。

| 现有字段 | 新位置或处理 | 依据 |
| --- | --- | --- |
| `id`、`owner_id`、`conversation_id` | 原位 | 固定任务、使用者和对话归属。主业务工作流 ID 直接用 Task ID |
| `root_id`、`parent_id` | 原位 | 跨层查询、整组停止与根锁需要 root。创建关系保持唯一 |
| `request_id` | 改为 `request_key` | 根任务用客户端请求号，子任务用本根内工作键。两种作用域分别建唯一索引 |
| `version_id` | 原位 | 关联不可变发布或试跑版本。没有发布版本的统一助手使用完整冻结配置 |
| `created_at`、`finished_at` | 改成带时区的数据库时间 | 支持排序、持续时间和截止时间比较 |
| `revision` | 原位，改为每次受保护变更递增 | [今天发布时才递增](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L119-L130)。不能拿这个旧值当完整并发保护 |
| `admin_deleted_at` | 改名 `admin_hidden_at` | [管理端仅隐藏](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/admin.py#L242-L264)。隐藏不能释放占用、清除历史或使请求号失效 |
| `agent_id`、`definition` | 优先由 [AgentVersion](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/storage.py#L74-L99) 找回，任务级差异放入冻结输入 | 已发布助手与试跑均有[受理快照](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L338-L371)。不重复存同一份完整定义。显式保存工具、模型及授权材料的版本引用 |
| `prompt`、`context` | `task_input.request_body` | 请求正文、引用、所选助手、输入文件与版本。用于核对重复请求。当前 [context 还包含临时路径](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L432-L452)，新设计在执行时生成路径 |
| `platform_prompt`、`continuation_prompt`、`model` | `task_input.execution_spec` | 保存实际生效配置或不可变引用，凭据只存服务端引用。取消 DSH 专用续跑提示后删掉对应字段 |
| `session_id`、`session_start_seq`、`session_end_seq` | 输入保存 `session_key` 和 `start_after_entry`，结局保存 `head_entry`（实验简写为 `head`） | 用会话条目 ID 定位左开右闭区间。无新增消息沿用最近保存的末条。分支固定在已确认的末条和文件版本 |
| `messages` | 原始消息交给 Harness，会话展示按需投影 | 不为每项任务持久复制整段历史。面板的业务结论和可见摘要仍保存在平台 |
| `questions` | `pending_action`，答案也在同一行 | 以 Task、暂停编号、调用号定位。支持同一轮多个问题及多次等待 |
| `status`、`error` | 删除独立状态写入，错误码和可公开原因进入 `resolution` | 运行阶段从事实推导，业务结局只允许一次。临时告警、同步和回收失败另行展示 |
| `sandbox`、`workspace_cleaned_at` | 授权进冻结配置，实例与释放证据进 `sandbox_binding` | [原字段同时参与能力激活](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L486-L507)。有权限、已开机、已保存和已回收是不同事实 |
| `a2a_id`、`a2a_context` | 站内方案删除 | 站内直接委派。如将来开放外部 A2A，再建单独协议映射 |

**新增六列。** `started_at` 标记首次接手，`stop_requested_at` 记录停止意图，`pause_id` 指向当前暂停，`writer_epoch` 标记哪一代执行者仍有写权，`outcome` 记录不可逆结局，`resolution` 保存短结论、会话末条和交付版本引用。三种版本独立检查，Task 的 `revision` 防止覆盖较新业务变更，执行者代次拒绝旧进程，会话修订保护消息历史。任何一个都不能代替其余两个。

**接管时不要把进程重启次数当代次。** 同一工作流在原写权仍有效时可重放同一决定。若已撤权或转交给另一执行者，旧步骤读回的代次只能用于识别旧操作，禁止直接套用最新代次写入。先确认旧写者失效，按新决定认领并重新读取会话边界。数据库能拒绝旧代次提交，拦不住一个已派发的命令继续改文件。

### 只为不同生命周期分表

| 业务表 | 何时写 | 可以省掉的另一份数据 |
| --- | --- | --- |
| `task` | 受理、接手、暂停、续跑、停止和结算 | 单独的业务状态表、运行镜像和结果表 |
| `task_input` | 受理时插入一次，后续只读 | 独立提示词表、入参快照表和每项任务的完整定义副本 |
| `delegation` | 首次调用或跨分支复用时记一行 | 不必用第二棵父子树表示复用。调用记录与目标任务分开 |
| `pending_action` | 每次暂停登记，回答或依赖满足时只填一次结果 | 首版合并 Answer、TaskWait，不额外建等待批次表、轮次表或等待成员表 |
| `operation` | 仅对可能改变外部状态的操作先登记后补回执 | 扩展现有 ToolReceipt，普通只读步骤的结果交给 DBOS |
| `sandbox_binding` | 需要自托管执行时才登记，一代实例一行 | 不给纯对话分配资源，不再把清理结果写进任务结局 |

这里的六张表只覆盖 Task 领域。账号、对话、版本、[成果授权表](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/storage.py#L256-L269)、工作区保存点、DBOS 和 Harness 内部表另计。业务表继续不用外键，统一在短事务里核权和检查跨表关系。SQL 草案的 JSON 只承载结构化内容，正式实现用带模式版本的 Pydantic 类型验证。DDL 没有自动实现授权、只读输入和所有状态转换。

**等待成员先用数组。** 对报价这种成员固定且规模小的等待，`depends_on` 保存去重、已授权的任务编号，`wait_mode` 保留任一或全部。用[部分 GIN 索引](https://www.postgresql.org/docs/16/gin-builtin-opclasses.html)反查未解决的批次。每次计算还要核对本根、本使用者、当前暂停和目标数。已有[重叠等待实测](../../.scratch/task-data-model/task_controls.py#L75-L135)。若出现大批依赖、频繁增删、逐成员授权或需要单独的证据列，再将数组拆成 `wait_member`，保留同一批次身份。未做吞吐量测试。

## 3. 哪些状态可以砍

今天的 [ACTIVE 与 SETTLED](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L45-L46) 共七个值。目标保留[八种可见阶段及转换规则](task-state-machine.md#L9-L76)，主表只显式存四种结局。查询统一走 [task_phase 视图](../../.scratch/task-data-model/schema.sql#L108-L116)，从上到下取第一个匹配项。

| 可验证的事实 | 展示 | 对现有状态的处理 |
| --- | --- | --- |
| `outcome` 已填 | 成功、失败、已停止、提问到期 | `completed` 改 `succeeded`，保留 `failed`。仅已确认的停止写 `cancelled`。删除含义模糊的 `waiting_message`，有效提问到期写 `expired` |
| 有停止请求 | `cancelling` 停止中 | 取代[一收到请求就写 stopped](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L1116-L1155)。断联时显示「停止待确认」 |
| 有当前暂停 | `waiting` 等待中 | 用户问题、依赖、收尾和核实可以同时出现，按待办逐项展示。全部已解决但尚未接手显示「已收齐，等续跑」 |
| 未首次开工 | `accepted` 已受理 | 砍掉平台自己的 `queued`。队列位置和出队归 DBOS，平台记录已受理的工作 |
| 其余 | `running` 执行中 | 区分业务仍在推进和当前有进程在线。掉线、接管、重试次数、回收进度单独显示 |

普通调用失败且允许修正时保持执行中。只有仍未答的有效用户问题才能触发提问到期。等依赖的定时唤醒只触发复查。成功必须从执行中提交，只有收尾的暂停也要先认领。失败或到期还有活动子任务时，保存含拟结局的 `join.payload`，关闭新派发，安排子树收尾，最后提交原原因。用户明确停止先于最终提交时，按停止处理。终态只允许补回执、回收资源或修复展示。重做建立新任务，恢复保留原 ID。

**不把 DBOS 的状态同步成 Task 状态。** 实验在同一个时刻读到了业务成功和工作流 `PENDING`，也读到过工作流 `CANCELLED` 和业务停止中。前者已交付，后者仍要检查执行者。工作流自身异常、超过重试上限或缺少匹配版本且业务未结算时，面板应告警，按原工作流 ID 检查和恢复，禁止凭超时重派一个新 Task。上线前需要验证该异常处理路径。

## 4. 每次提交必须包含什么

下表每行是一次短数据库事务。前提是业务表、DBOS 系统表、数据源记录和 Harness 会话表在**同一 PostgreSQL 数据库**，每次写入共用同一条已开启事务的物理连接。仅主机相同、数据库名相同或共用连接池均不够。分库后必须重做投递与对账设计。

| 操作 | 缺一项就回滚 | 提交之外 |
| --- | --- | --- |
| 接受根任务 | 锁住已授权的对话，查重并检查原会话可写。固定版本、输入文件、授权上限、会话起点。写 Task 和 task_input，事务入队 | 提交后返回 Task ID。首次执行时确认仍能使用相关资源 |
| 新建或复用子任务 | 锁本根。核对调用者、有效轮次、父任务与复用条件。新建时写 Task、输入、独立会话绑定、委派记录和入队。复用时只记新委派，重复调用直接返回旧决定 | 待执行的子任务由 DBOS 调度。复用者不接管创建者权限 |
| 首次接手或转交写权 | 核对可执行、未停止、旧写者已隔离。固定当前写者代次、首次开始时间、会话前缀与版本。在工作流事务内保存决定 | 运行 Pydantic AI。任何实际派发前重新检查写权和当前授权，重放所得的旧许可不可通行 |
| 暂停 | 持久化模型历史及未解决的工具调用，设置暂停编号。按调用保存待办、期限与目标，检查环并结算已满足的项。更新修订号，必要时通知 | 工作流用 [recv_async](https://docs.dbos.dev/python/tutorials/workflow-communication) 等最早期限或通知。不得持有业务连接等待 |
| 答题或期限裁决 | 验权，核对当前暂停、题面和期限，锁内用 [clock_timestamp()](https://www.postgresql.org/docs/16/functions-datetime.html) 判断。仅首次有效答案写入待办，同步更新任务修订并发出所需通知。若到期则走收尾或结算 | 已受理的相同答案可重交，冲突返回 409。提交时间晚于受理裁决时刻不重新判罚。答题成功只确认收到 |
| 认领续跑 | 核对暂停仍有效、所有必要调用均已解决且无停止。条件更新清除暂停、递增修订。用数据源事务记录本轮会话前缀、冻结结果引用、下一轮 ID 和去向 | 按原调用号一次交齐 [DeferredToolResults](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/_tool_execution.py#L900-L922)。仅需收尾时跳过模型 |
| 成功、失败、提问到期或确认停止 | 验证对应入口和必要的退出证据。写最终会话边界、成果授权与引用、一次性结局及结束时间。关闭本任务待办，结算所有被影响的等待批次，推进等待方修订并批量通知。需要后续回收时同事务安排 | 文件字节预先准备。界面推送、非关键投影和资源清理可重试，均不改结局 |
| 请求停止 | 以指定 Task 为入口，按创建关系锁住仍活动的子树。写停止意图、提升写者代次和修订，封住新工作，按稳定 ID 事务入队一个独立的 DBOS 收尾工作流 | 收尾工作流按确定的 ID 取消、核实并逐项结算。不能等待已取消的执行者自救 |
| 有外部影响的工具 | 派发前用稳定操作号、工具、参数和执行代次登记意图。得到证据后在另一次短事务里写唯一回执，核实待办受影响时一并结算和通知 | 实际调用在两次提交之间。若对方不支持按号查证或幂等重试，未确认时暂停核实，禁止自动重发 |

### 同一结果如何唤醒两个人

```mermaid
sequenceDiagram
    participant A as 报告助手
    participant P as 价格助手
    participant G as PostgreSQL
    participant B as 成本助手
    A->>G: 登记等待价格，提交后由 DBOS 等待
    B->>G: 登记另一份等待，提交后由 DBOS 等待
    P->>P: 模型返回，准备好成果
    rect rgb(232, 244, 238)
      P->>G: 锁根，检查权限、修订与写者代次
      P->>G: 保存会话，写交付引用与成功结局
      P->>G: 固定两份等待结果，批量通知，记录步骤结果
      G-->>P: 一次提交
    end
    G-->>A: DBOS 通知
    G-->>B: DBOS 通知
    A->>G: 复查自己的全部待办，认领续跑
    B->>G: 复查自己的全部待办，认领续跑
```

**用一处加锁规则防丢唤醒。** 需要操作对话时先锁对话，然后锁根，再按固定 Task ID 顺序锁相关任务、待办与会话。无需对话锁的操作从根开始，途中不得逆序取锁。登记等待与结束目标都锁同一根。前者先到，后者可反查等待方。后者先到，前者当场看到结果。进入根锁后再用后续语句读取受保护集合。事务短，模型和各子任务仍可并行。根锁可能限制超大树的写吞吐，先测后拆。

**按批次冻结。** 当前 [TaskWait](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/storage.py#L323-L328) 用等待者和目标做键，[清理时丢失第二批](../research/collaboration-recovery-20261219.md#L19-L29)。新键为 `(task_id, pause_id, call_id)`。同一批内任一或全部进入终态就保存当时的观察，失败也算已结束。收尾只等自己创建的子任务。结束时须反查所有等待者，包括复用同一份工作的其他分支。对同一任务同一暂停合并通知，topic 带暂停号，去重键包含接收者、暂停和事件身份。旧消息只能触发复查，不得充当答案。

**避免误复用。** [现有检查](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L276-L303)只覆盖部分参数。[DBOS 默认复用同 ID 的行为](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_sys_db.py#L1722-L1749)也不能核对业务输入。平台须区分三种身份。

1. 根请求按使用者与请求号唯一，比较规范化正文、对话、所选助手、显式版本、引用、文件版本和能力选择。已有记录先核权再回原决定，不能因今天发布了新版而重选。相同号换参数拒绝。
2. 原调用按调用者、持久轮次、原调用号唯一，轮次由已持久化的模型响应或步骤结果确定。重放时核对原目标、工作键和输入。跨调用复用按使用者、根、工作键唯一，还须核对目标版本、有效授权及输入完全匹配。无权查看时不泄漏旧结果。唯一键冲突回滚后重新读取核对。
3. 主工作流按 Task ID 唯一。3.9.0 的 [工作流 ID 冲突策略](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_enqueue_options.py#L42-L60)与[队列去重策略](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_client.py#L722-L741)不同。事务入队不支持队列键冲突时的 `return-existing`。任何一种都不能替代前两项。

**最后一次写入必须带条件。** 例如成功路径在锁内已经确认交付条件后，再执行下列语句。停止、失败等另有对应条件。零行时整笔撤销并重新读取，禁止无条件写失败。相同决定的重放直接取已保存的结果。表的 CHECK 只检查一行内的形状，无法约束前后变化。

```sql
UPDATE study.task
   SET outcome = 'succeeded', resolution = :result,
       finished_at = clock_timestamp(), revision = revision + 1
 WHERE id = :task AND owner_id = :owner AND root_id = :root
   AND revision = :expected AND writer_epoch = :writer
   AND started_at IS NOT NULL AND pause_id IS NULL
   AND outcome IS NULL AND stop_requested_at IS NULL
RETURNING id, revision;
```

[PostgreSQL READ COMMITTED](https://www.postgresql.org/docs/16/transaction-iso.html) 下，竞争写入等对手提交后重新检查条件。SQLAlchemy 的 [version_id_col](https://docs.sqlalchemy.org/en/20/orm/versioning.html) 只覆盖 ORM flush，不能代替这里的条件更新。读模型或投影失败不得进入当前 [mark_failed](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L133-L161) 的覆盖路径。

## 5. 复用上游时，平台只补哪些接口

建议先在同一个 Python 服务提供一组短事务函数。FastAPI 调用受理、回答、停止，工作流调用认领、暂停、结算，工具调用委派和操作登记。DBOS 负责驱动这些函数，Pydantic AI 负责生成下一次模型请求。无需另加任务协调服务、常驻恢复扫描器或独立 Agent 循环。

### 连接怎样交给两个库

[运行过的完整例子](../../.scratch/task-data-model/task_transactions.py#L130-L193)使用 [DBOSDurability](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L114-L195)。在工作流内调用 `agent.run()`，模型请求由 DBOS 记录。完成或暂停后，工作流直接调用用 `ds.transaction` 装饰的函数，数据库内保存决定。下面只展示连接传递，省略授权和更新逻辑。

```python
# 创建数据源时显式传入 postgresql+asyncpg 的 SQLAlchemy 异步引擎。
ds = await AsyncSQLAlchemyDatasource.create(dsn, engine=engine)

@ds.transaction(isolation_level="READ COMMITTED")
async def settle(proposal):
    session = ds.sql_session()
    await lock_and_check(session, proposal)
    conn = await session.connection()
    driver = (await conn.get_raw_connection()).driver_connection
    assert driver.is_in_transaction()
    store = PostgresConversationStore(connection=driver)
    entries = await store.save(copy.deepcopy(proposal.conversation), scope=proposal.owner_scope)
    decision, signals = await settle_and_freeze(session, proposal, entries)
    if signals:
        await conn.run_sync(lambda sync: client.send_bulk_in_transaction(sync, signals))
    return decision  # 返回持久引用和下一步决定
```

- **数据源事务只包数据库。** [DBOS 源码](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_datasource.py#L442-L523)在工作流上下文中检查已记录的结果，在同一事务里执行用户函数、写返回值并检查执行权。不要把它套在普通步骤里面再期待同等重放保证。HTTP 请求、普通步骤和工具回调仍要用业务唯一键。保持工作流内持久调用顺序，恢复按原版本和已记录的决定走。步骤结果不充当永久业务历史。
- **需要一个很小的连接适配层。** [DBOS 默认异步驱动是 psycopg](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_pg_driver.py#L74-L81)。实测给数据源传入 asyncpg 引擎，先执行锁查询再将驱动连接传给 [Harness 的 connection 参数](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/conversation_store/_postgres.py#L39-L106)。同连接的调用必须串行，不让 Store 另外从池子取连接。通过 SQLAlchemy 的 `run_sync` 调 DBOS 事务客户端。在 API 事务、步骤或上述数据源事务中调用，禁止从工作流主体直接发事务消息。
- **回滚后重建保存对象。** [save 会修改传入对象的 revision](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/conversation_store.py#L342-L392)。[已复现](../../.scratch/task-data-model/task_transactions.py#L218-L240)外层回滚后复用旧对象触发冲突。每次尝试从同一份未修改的提案构造对象。[DBOS 对特定数据库错误可能重试](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_datasource_postgres.py#L18-L29)。若实际数据库版本已被别人推进，则撤销本次提交并重新核对归属和前缀，禁止强行替换版本号。
- **会话读写不能省略服务端 scope。** [默认不传 scope 不做归属过滤](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/conversation_store.py#L182-L185)。服务端核对使用者、Task 与文件授权，固定历史点用 [fork](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/conversation_store.py#L586-L643) 并绑定对应文件保存点。历史若改写过，先校验起点是终点的祖先，无法直连时显式保留分支边界。不要用数组下标猜测。Harness [内部表自带外键](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/conversation_store/_postgres.py#L126-L169)，按库自有表独立管理，业务表不引用其外键。部署时预建和验证表，避免首次业务提交才执行建表。

### 不在数据库里完成的工作

- **文件。** [现行 publish](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L68-L103) 持锁期间做文件采集。建议先把字节落在平台控制的私有不可变版本中，再提交成果归属、摘要和读取许可。支持本机硬链接时可用 [os.link 条件发布](../research/task-open-source-alternatives-20261220.md#L24-L29)。未提交的文件不可见，残留可按保存点核对清除。不要把仍可写的沙盒文件直接链接给用户。
- **自托管沙盒。** 沿用按需启用、每 Task 至多一个有效沙盒、同一 Task 单写、独立子任务并行。创建前登记唯一创建号，启动后回填实例号。拿不到创建结果先按号查。丢失连接或代次递增无法阻止旧实例改文件。只有确认旧环境退出或在实际存储层彻底撤销写权后才能把同一文件交给新执行者。是否已停止仍须核对执行退出。若后端无从查证，保持待核实。候选后端需在自托管环境单独验收。
- **MCP 和其他外部写入。** [当前回执](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/tools.py#L336-L347)及 DBOS 步骤结果都无法消除对方成功、本地记录前宕机的窗口。参考[已有实测](../research/agent-recovery-experiments-20261219.md#L43-L51)，每次实际派发时检查相同操作号、参数、授权和停止意图。外部已完成的事实允许补记，禁止用迟到回执重启或改判已结束任务。

## 6. 建议实施顺序

1. **先复用已安装的 DBOS。** 将[保存答案后另发消息](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/main.py#L612-L659)改为事务通知。统一停止与交付条件，分离[投影异常](../research/collaboration-recovery-20261219.md#L33-L37)。先用真实 API 做回滚和并发验收。无需等 Pydantic AI 或沙盒。
2. **以新表跑通一条任务树。** 直接按新结构建隔离测试库。实现委派、复用、待办、终结与停止，复用同一组事务函数，联测两名等待者、同轮多问题、回答与期限竞争、收尾环、取消子树和接管。无需设计旧状态映射、双写或 A2A 中转。
3. **单独升级 DBOS，再接入 Harness。** 验证锁定版本到目标版本的工作流恢复和旧执行者退出，随后按[联合实验](../research/task-transaction-experiments-20261220.md)接入正式会话、动态版本、真实模型和工具。新版本成为唯一执行路径前，跑跨用户、分支、故障和实际成本验收。
4. **最后联调自托管文件与命令执行。** 覆盖未确认外部操作、旧进程仍可写、实例创建结果丢失、取消后回收、下一个 Task 读取保存点。没有这些证据，不能把数据库事务测试等同于整套 Agent 的恢复验收。

首版刻意限制在单库、每个对话一个活动根、每个 Task 一个有效暂停、每批固定小集合。若以后需要跨库、超大协作图或一个对话中的并行根，优先重审相应约束。表结构和探针是评审材料，尚未替换 ORM、迁移脚本或生产执行路径。
