# OrchMesh V2 执行架构

2026-12-30 · `orchmesh-v2.31` · [运行和切换手册](../development/task-runtime-v2.md) · [产品术语](../../GLOSSARY.md)

## 后台工作如何回到原对话

一个助手可在多个对话中各自协调工作。[方案取舍和验证](../research/conversation-background-tasks-20261229.md)记录了与 Orca 等项目的对照。共享配置遵循既有授权，前台执行历史按对话隔离。

```mermaid
sequenceDiagram
    participant U as 用户
    participant C as 原对话
    participant A as 后台核算
    participant B as 后台查库存
    U->>C: 核算订单
    C->>A: 派独立任务
    C-->>U: 已安排
    A-->>U: 地区问题卡
    U->>C: 再查库存
    C->>B: 派独立任务
    C-->>U: 已安排
    U->>C: 讨论预算
    B-->>C: 完成，保存结果
    C-->>U: 先完成预算回复
    C-->>U: 主动回报库存
    alt 在原对话回答
        U->>C: 告诉核算员查华东
        C->>A: 核对待答问题，转交原话
        A-->>C: 原问题已受理
        C-->>U: 已转交
    else 在问题卡回答
        U->>A: 选择华东
    end
    U->>C: 核算时算上运费
    C->>A: 记录补充，下次模型调用时读取
    A-->>C: 完成
    C-->>U: 主动回报核算结果
```

[派工工具](../../apps/server/src/orchmesh/platform/collaboration_tools.py)只向有协作权限的正式前台对话开放。正常问答直接回复，独立工作优先用 `start_background_task`。省略助手编号时使用通用执行者，指定时核验发布版本及使用授权。执行者从空历史和空工作区开始，文件范围受派工时的授权限制。通用执行者不继承个人选择的技能、私人 MCP、个人记忆或草稿编辑权限。每个后台根任务可在自己的树内继续协作。并行后台根任务数和同一轮派出的数量均受 `max_tasks_per_root` 限制。

[任务类型](../../apps/server/src/orchmesh/storage.py)由创建关系和回报标记决定。对外的 `kind` 分为用户请求 `chat`、独立后台工作 `background`、自动回报 `report` 和协作树内的子任务 `child`。用户请求和回报可以推进主对话历史。助手版本单独记录。仅用户请求可以派出独立后台工作。

**跟进已有工作**。主助手通过 [list_background_tasks](../../apps/server/src/orchmesh/platform/background.py) 查询本对话仍在处理的任务和普通问题。用户明确作答后，`answer_background_question` 根据任务、暂停和工具调用生成的问题编号定位原待办，核对本轮用户原话，复用[问题卡的校验和唤醒事务](../../apps/server/src/orchmesh/platform/pauses.py)。直接答复记录用户，转交记录来源轮次。转交不允许共享答案或代为审批、确认未知操作。用户在聊天中说的话会保留在前台历史，私下填写的问题卡不会因此向主助手公开。

**运行中补充要求**。`send_background_message` 在智能体后台根任务上记录用户原话。工作流受理后输入固定，变更参数需重新发起。它不结束等待，也不中断已经开始的工具。下次模型请求会读取补充。若补充先于最终结果落库，且本次模型请求尚未读到，原工作流用剩余预算继续修订，保留已有历史和已执行操作的回执。结束、停止或进入最终收尾的任务拒收补充。

**交付与未读**

1. [结算](../../apps/server/src/orchmesh/platform/lifecycle.py)先提交任务结局、成果和历史。后台任务有结局且 `reported_by` 为空，表示尚待投递。
2. [原 DBOS 工作流](../../apps/server/src/orchmesh/platform/durable.py)在根任务结算后用另一个事务[安排回报](../../apps/server/src/orchmesh/platform/background.py)。它和用户消息受理锁定同一对话。前台忙时由下一个根任务收尾时复查。空闲时最多合并 4 项，把新回报、各项的 `reported_by` 和 DBOS 入队一起提交。投递事务失败时按 1 秒至 60 秒退避，重启后仍可继续。执行者的成果和结局不受影响。
3. 回报按当前平台规则和对话已确认的在线版本验收，只生成文字。助手下架、版本待确认、模型不可用或回报中断时，聊天保留各项结局和可用摘要，省略内部派工说明。主助手会收到派工摘要、执行者名称、结局和交付内容。平台分别提供提问批次、直接作答次数、转交次数和用户主动停止标记。回报材料不附答复原文或执行者的工具权限。
4. 回报触发消息保存在执行记录中。续聊和历史检索只继承助手答复，草稿恢复查找最近的用户请求。创建分支时，连续的前台回复各自保留状态。
5. [任务列表](../../apps/server/src/orchmesh/platform/activity.py)按回报编号统计未读，合并交付只计一次。回报在可见标签页进入视口后，客户端才为当前用户标记已读。打开任务列表本身不清除未读。

## 主助手与业务工作流如何互相调用

模型在某个案例上答得不好时，保留问题、工具实参、实际结果和回答，单独评估。修改通用执行逻辑要能复现独立于具体业务的故障，例如字段丢失或恢复后重复执行。

有派工权限的正式前台可以通过 `discover_workflows` 查找可用流程、版本和字段约束，再通过 `start_background_workflow` 创建独立后台根。流程不能再派独立后台根。智能体节点走原有委派机制，创建边归属于直接调用它的工作流任务。这样停止用户请求、停止工作流、停止一个节点分别作用于不同的任务树或子树。

- 主助手只收到本人有无发布记录的提示。主助手根据用户意图选择工具，平台不指定查询顺序。工作流名称、说明和字段通过发现工具按权限返回。
- [子流程](../../apps/server/src/orchmesh/platform/workflow_subflows.py)只接受已发布版本引用。受理时按账号逐层解析，核对端口、依赖和授权，固定完整计划。沿调用路径排除递归，最多 4 层、合计 64 个执行节点。急停检查包含尚未派出的依赖。下架阻止新受理，恢复和继续派工复查原授权。
- [工作流执行器](../../apps/server/src/orchmesh/platform/workflow_runtime.py)按任务和节点标识在同一事务中记下委派、子任务和等待。关联任务必须是本树内版本匹配的直接子任务。父节点取已结算的结构化结果，继续传递私有答复限制。子流程和助手共用任务预算、停止和恢复机制。只有最外层后台任务安排对话回报。
- [编排和试跑](../../apps/server/src/orchmesh/platform/workflow_studio.py)将个人草稿、候选版本与已发布快照分开。保存按修订号检查冲突。移动、折叠和便签只改变布局。试跑在独立对话里创建前台根任务，仍使用原有队列、停止与恢复。发布时核对本人当前候选、成功的整图试跑、可执行定义、固定依赖和授权。版本历史保留发布时的布局。
- [图编译](../../apps/server/src/orchmesh/platform/workflow_graph.py)从目标节点反向收集字段来源、执行顺序与条件依赖，验证引用、类型、分支和可达性。执行器只接受已知操作。单节点调试使用显式输入，局部调试包含上游，二者都不能用来发布。
- [目录与受理](../../apps/server/src/orchmesh/platform/workflow_catalog.py)只接收已发布的受控定义。工作流使用 `Task.workflow_version_id`，智能体沿用 `Task.version_id`，接口通过 `workflow_id` 区分。正式派工的 `kind` 为 `background`。同一次派工的操作回执、输入快照和入队在同一事务提交。
- [执行](../../apps/server/src/orchmesh/platform/workflow_runtime.py)由原有 `execute_task` 推进。纯规则节点在事务内计算。智能体节点创建独立 Task 并登记委派，等待任一完成时持久化 `workflow_steps`。唤醒后按确定顺序继续，读取已核实的交付。工作流自身没有模型循环、聊天分支和沙盒。
- [画布资源](../../apps/server/src/orchmesh/platform/workflow_resources.py)按草稿所属账号读取技能和工具摘要。只有作者能看到自己的已发布助手版本和草稿固定的旧发布版的资源明细。工具目录和连接配置须与绑定快照一致。摘要仅供选取，受理和执行仍独立核验。子任务按实际可用的技能和有成功回执的读取操作显示使用情况。
- [直接工具节点](../../apps/server/src/orchmesh/platform/workflow_tools.py)按账号、流程和候选或发布版本授权，逐个固定工具。同一参数只能绑定上游或固定值。两种来源合并后都参与类型校验和单次审批。根任务先在事务里记录节点输入，再在 DBOS 步骤中用[原有 MCP 调用路径](../../apps/server/src/orchmesh/platform/remote_tools.py)核对目录、审批、派发和回执。操作号绑定任务、版本与节点。每次只允许一笔未决调用，先处理已有审批与回执，再选择下一项。工具与模型分开限流，共用停止时的退出确认。
- [依赖检查](../../apps/server/src/orchmesh/platform/workflow_dependencies.py)允许已绑定节点在版本更新后使用旧版。版本和权限分开验证，个人连接按使用者、智能体和版本授权。普通下架拒绝新受理，紧急停用同时撤销历史版本并请求停止受影响的活动任务树。
- 新的通用流程使用版本 2 的交付格式，按定义输出字段。业务规则写在 Skill 及其随包脚本里。流程作者可以显式配置步骤和字段。执行器负责权限、输入输出、调度和恢复，不根据字段名、回答措辞或测试样例推断业务结论。
- 已提交的工作流结果留在任务详情。回到原对话时，允许展示的完整成功结果与普通助手交付一起由主助手组织回答。纯工作流批次也可能调用一次模型，整理期间禁用工具。失败、取消、超时、含私有答复或结果为空或超过 6,000 字符的流程直接追加原通知。模型整理失败时用原始结果兜底，不重跑业务。

[编排与发布](../development/workflow-studio.md) · [直接工具与授权](../development/workflow-tools.md) · [使用与验收](../development/workflows.md) · [双向调用架构图与引擎取舍](../research/workflow-20261229.md#双向调用的架构)

## 一项工作内部的委派怎样完成

假设用户说“查价格和库存，做一份报价表”。主助手交给后台报价助手。报价助手再分出价格和库存两项工作。库存助手问用户选哪个地区。用户这时离开，第二天在手机上打开对话，能看到原问题、已完成的价格和仍在等待的报价助手。回答后报价助手领取两份结果，运行脚本生成报价表。等用户说“改成含税价”，新任务会从上次成功的消息和工作文件继续。老报价表仍可原样下载。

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
  Tools -->|工作文件和命令| Workspace["Harness Workspace"]
  Workspace -->|私有 Unix socket| Runner["独立执行进程"]
  Runner -->|Docker · runsc| Guest["任务沙盒 · gVisor systrap"]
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
| 准备一轮 | [turn.py](../../apps/server/src/orchmesh/platform/turn.py) | 在事务中核对写权、读取历史、授权和按需 MCP 目录。只有未检测的个人全量连接需要在事务外列举远端工具。DBOS 的 `read_turn` 保存本轮指令、模型配置、内置能力开关、远端工具描述和压缩历史。连接凭证、客户端和进程对象留在本机 |
| 执行一轮 | [agent.py](../../apps/server/src/orchmesh/platform/agent.py) | 每次进入 `Agent.run` 都把当前服务和已记录的 `Turn` 作为 `RunDeps` 传入。模型解析、工具和流式预览通过 Pydantic AI 上下文取得依赖。重放时重新检查模型端点，配置不符就停止 |
| 交出本轮 | [lifecycle.py](../../apps/server/src/orchmesh/platform/lifecycle.py)、[pauses.py](../../apps/server/src/orchmesh/platform/pauses.py) | 模型退出即释放名额。封存文件并确认退出后，在同一个事务内保存消息和待办或结果。预览保留到提交结束。恢复时根据原会话的延迟调用组装答案，整批齐备才能继续 |
| 关闭应用 | [worker.py](../../apps/server/src/orchmesh/platform/worker.py)、[boxes.py](../../apps/server/src/orchmesh/platform/boxes.py) | 停止本进程的执行协程，释放 DBOS 注册和连接，请求暂停仍持有的任务沙盒，保留容器内的临时工作区。未完成的任务仍可由同版本服务接管 |

正常关机不会替用户取消工作。一个 Task 从受理到交付由一个 `execute_task` 工作流负责。每次需要模型时，它调用独立的 `run_agent_turn`，这样等待用户的时间不会消耗下一轮的执行时限。用户请求停止或紧急撤权时调度 `close_tasks`。三类工作流都使用 DBOS 原生调度。

### 直接复用什么

| 所有者 | 直接使用的能力 | 由 OrchMesh 决定 |
| --- | --- | --- |
| [DBOS 3.9.0](https://github.com/dbos-inc/dbos-transact-py/tree/3.9.0) | [事务入队、批量通知](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_client.py)、异步 SQLAlchemy 数据源、[持久接收](https://docs.dbos.dev/python/tutorials/workflow-communication)、取消与步骤重放 | 谁能发起或停止任务、哪些人在等、过期和结果的含义 |
| [Pydantic AI 2.83.0](https://github.com/pydantic/pydantic-ai/tree/v2.83.0) | Agent、模型适配、Capability、DynamicCapability、FunctionToolset、DynamicToolset、ToolSearch、延迟工具结果、用量限制和 [DBOSDurability](https://pydantic.dev/docs/ai/capabilities/durable_execution/dbos/) | 发布版本、冻结配置、调用授权、消息公开范围 |
| Harness 0.83.0 | [PostgresConversationStore](https://pydantic.dev/docs/ai/harness/conversation-store/)、AskUser、技能元数据、文件工具、DockerContainerBackend 命令执行 | 每项任务的分支、问答批次、工作文件恢复、可交付文件 |
| Docker + [gVisor systrap](https://gvisor.dev/docs/architecture_guide/platforms/#systrap) | 隔离执行、资源限制、进程状态和只读挂载 | 按任务分配名额、核对原实例、决定保存时机、确认旧写者退出 |
| FastAPI、PostgreSQL、SQLAlchemy | 账号、短事务、唯一约束、行锁、乐观并发和只读投影 | 版本、所有权、授权与收尾的业务规则 |

站内协作直接引用 Task。DSH 解码只用于只读旧记录和可选离线导入。DBOS 和 Pydantic AI 仍运行在同一个业务进程里。执行进程只接受有限的沙盒操作，不接管调度、模型、数据库或工具授权。开发时按需启动子进程，部署时由 [Compose](../../deploy/README.md) 单独运行。业务容器和任务沙盒都不挂载 Docker socket。

## 在默认对话里创建智能体

作者说“帮我做个报价助手”，默认助手按需加载 [agent-creator](../../apps/server/src/orchmesh/resources/default-skills/agent-creator-v13.json)。它可以用 Harness 的 `AskUser` 澄清计价规则，再用同一轮对话里的[两个草稿工具](../../apps/server/src/orchmesh/platform/author_tools.py)保存或展示方案。普通讨论和一次性任务无需存稿。平台没有单独的创建智能体或创建工作流。

| 用户意图 | 助手能做什么 | 平台负责什么 |
| --- | --- | --- |
| 新建 | 提交名称、职责和可选的试跑建议 | Pydantic AI 的 `FunctionToolset` 校验参数。新稿默认没有执行、网页和委派权限，样例不写进定义 |
| 修改 | `list_agent_drafts` 分页找摘要，指定 ID 读取一份草稿。用 `save_agent_draft` 提交 ID、预期修订和改动字段 | 在锁内合并后校验完整定义。省略字段保留原值，空列表清空绑定。修改、修订和操作回执同事务提交 |
| 试运行 | 存稿时提供 `example`，或用 `list_agent_drafts(id, action="trial", example=...)` 填好卡片 | 只在作者提交时运行。独立的根 Task 接收作者核对过的样例，使用候选版本。问题、审批、文件和停止操作都针对试跑本身 |
| 发布 | `list_agent_drafts(id, action="publish")` 展示发布入口 | [聊天卡](../../apps/web/src/features/platform/AgentDraftCard.tsx)与管理页共用确认框。普通聊天、模型和样例中的“同意”都不能代替作者选择并确认 |

**为什么用函数工具。** 存稿后，助手还需要读取回执、解释改动和继续问答。[结构化输出对照](../research/agent-authoring-pydantic-20261221.md)中，最终输出函数成功就会结束本轮。这里用 [Pydantic AI ToolReturn](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/messages.py) 分离两份内容。模型看到 ID、修订、变更字段、版本指针、发布范围、任务复用、当前候选是否有成功试跑和下一步。Harness 在工具结果的 metadata 中保存卡片，包含完整定义和样例。[聊天投影](../../apps/server/src/orchmesh/platform/transcript.py)只从指定工具的成功结果提取卡片。下一项任务只继承简短回执，按需重新读稿。

**发布范围与任务复用。** 草稿和试跑仅供作者使用。发布后所有平台用户都能使用，支持普通委派。关闭 `shareable` 只会关闭同一主任务内的任务复用。发布卡和发布事务共用 [successful_trials](../../apps/server/src/orchmesh/platform/publication.py) 的查询条件。只有候选版本但尚无成功试跑时，发布卡请求返回试跑卡。最终仍须核对作者选择、修订和资源绑定。

**上次任务失败但已经存稿。** 下一次同对话默认助手请求只从[已提交的操作回执](../../apps/server/src/orchmesh/platform/authoring.py)找回最近保存的草稿编号与当时的修订。作者匹配、草稿未归档且修订未变时可附带不超过 512 字符的原样例。它作为参考资料进入用户消息，不能授予执行许可。失败轮次的消息和工具链不进入后续历史，继续编辑前仍须读取最新原稿。

**两段对话怎样衔接。** 作者从卡片发送 `POST /agents/{id}/trials`，带上 `prompt`、`expected_revision`、`request_id` 和 `card_id`。[受理](../../apps/server/src/orchmesh/platform/admission.py)沿用 `create_task`。请求号重试时核对原始输入。新请求把私有对话、候选、任务和 DBOS 入队一起提交。试跑不继承编辑对话的消息、文件、个人记忆或创建权限。模型不会自动拿到试跑结果。作者点「对话修改」只将目标 ID 带回输入框，自行选择要反馈的内容。

`Conversation.trial_card_id` 只负责刷新后找到本卡最近的试跑。卡片编号不授予权限，服务端仍检查登录作者和修订。首次冻结候选会使修订加一，只有匹配本卡、智能体、修订和候选的试跑才能让原卡继续操作该版本。旧结果仍可查看。分支继承的卡片没有本对话的任务来源，只供查看，无法在分支回答或停止原对话的试跑。独立试运行页面保留给多轮试用、上传文件和完整任务详情。

## 智能体怎样从草稿变成线上版本

报价助手用三笔订单试跑。作者选中第二次结果发布，用户拿到的版本号应与第二次试跑完全相同。换价目表或工具权限后，必须用新配置再试一次。这里保证的是**完成验证的配置与发布的配置相同**，不同用户的输入、模型和实际结果仍可能不同。

| 对象 | 负责什么 | 何时写入 |
| --- | --- | --- |
| `AgentDefinition` | 稳定 ID、作者、草稿、修订号、候选与线上两个版本指针、归档标志 | 网页与默认助手共用 [save_draft](../../apps/server/src/orchmesh/platform/publication.py)。名称和描述直接从草稿读取。内容发生变化只清候选，线上不变 |
| `AgentVersion` | 一份冻结的指令、能力、共享范围和资源。第一次发布时记下作者选中的 `accepted_trial_task_id` 与 `published_at` | 第一条试跑消息受理时写入。相同候选可服务多个示例，发布只移动指针，正文保持原样 |
| `Conversation` | 智能体身份、试跑窗口的 `trial_revision`，以及试跑已固定或用户已同意的 `agent_version` | 开窗只检查修订。试跑首次受理时绑定候选。线上对话从当前版本开始，换版后需明确同意 |
| `Task` 与 `TaskInput` | 每次受理时的实际版本、用途、模型、平台指令、启用的技能、文件和连接授权 | [受理事务](../../apps/server/src/orchmesh/platform/admission.py)同时写候选、对话、Task 和 DBOS 入队。版本正文按 ID 读取，仅本次选择的技能可以不同 |

**编辑和确认。** 一条修订号保护编辑、生成新候选、发布、下架和归档。保存相同内容不会使候选失效，能力组顺序和重复项不影响比较。修改后再改回也不能沿用原试跑。手动触发的 Skill 没有在某次示例启用，不改变候选身份。试跑只能用已绑定的技能，独立会话不读写个人记忆。试跑会实际调用获准的工具，外部影响仍按审批规则处理。

[发布确认框](../../apps/web/src/features/platform/PublishAgentDialog.tsx)显示该候选最近 12 次成功试跑的输入与结果摘要、模型、成功返回的工具名及共享范围。非零退出码、失败和结果未知的调用单独提示。作者选择一条记录，提交 `trial_task_id` 和 `expected_revision`。服务端锁定智能体，核对作者、当前候选、成功根任务、试跑用途和资源。相同确认在本次发布后重发可返回原结果。并发编辑或另选一条试跑会收到 409。管理员可代编辑和批量归档，只有作者可以确认发布。

**资源。** 公开版本固定 Skill 修订、已选资料的公开副本、MCP 连接和工具目录修订。MCP 凭据只在连接配置端保存。使用者可能从模型回答中读到指令或资料，发布前应移除秘密。公开版本在广场只展示摘要和是否需要个人连接。

**换版和下架。** 已受理任务、回答追问和 DBOS 恢复都沿用原版。重复请求先找原任务。新委派核对指定的线上版本。旧对话和分支必须确认新版才能继续发送，网页同时提交当前看到的版本号。选“新建空白对话”会隔离旧消息、文件、工作区和输入草稿，并关闭该对话的记忆读写。普通下架清空两个版本指针，阻止新受理，保留草稿、在途任务和历史。其他用户对旧版授予的个人 MCP 权限随换版或下架失效。若线上版本绑定了 MCP，发布确认框会提醒作者，依赖旧授权的在途任务可能无法继续调用。即使草稿已移除连接，也应按原线上版本判断影响。再次上线须重新试跑。归档还关闭编辑、试跑、评论和后续 MCP 调用。已经交付给用户的文件不会被追回。

### 为什么不把发布正文直接交给 AgentSpec

[官方 AgentSpec](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/agent/spec.py)可声明模型、能力、模板等受信配置。[源码实验](../research/agent-publication-spec-20261221.md)表明，默认解析会忽略平台资源字段。指令中出现 `{{编号}}` 还会触发 [TemplateStr](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/template.py) 模板编译，可能要求额外依赖并接触运行时数据。平台用严格的 Pydantic 模型约束作者可写字段，向同一个 [Agent.run](../../apps/server/src/orchmesh/platform/agent.py) 传递字面量 `instructions`。能力、模型、Harness 工具与 DBOS 工作流仍由应用构造。试跑复用同一套执行、追问和恢复流程。

## 委派时谁能用什么

例如主助手委派库存助手查库存。库存助手拿到委派说明、交付要求和明确选中的商品清单。预算、客户底价和私聊记录不会自动带过去。委派文字和文件内容由发送方选择，平台无法自动识别其中的秘密。

| 资源 | 进入子任务的条件 | 后续限制 |
| --- | --- | --- |
| 对话与记忆 | 创建独立 Harness 会话，继承本次模型配置。只输入委派内容和子助手自身版本 | 不读取父任务历史、用户偏好、其他分支问答或工作区，也不能修改用户偏好。通过委派或复用关系领取正式成果 |
| MCP | 作者使用自己试跑过的连接。其他使用者在广场或对话中[确认个人连接](../../apps/web/src/features/platform/McpAccess.tsx)，同一授权适用于直接对话和被委派时 | 主助手启用开关只影响主助手。每次调用仍执行原有审批与回执策略。私有 Skill 试用不带入个人 MCP、私人资料检索和偏好 |
| Skill | 子任务只拿自身版本绑定且允许模型调用的公共包。个人选择和父任务私稿不继承 | 个人卸载影响新选择。公共包停用或私稿删除会阻断后续使用。默认助手可搜索私稿摘要，读正文须本次明确选择或由本次任务创建、更新 |
| 对话文件 | 用户每次发送时勾选允许转交的文件。主助手可用 `input_ids` 从中挑选子任务实际需要的文件 | 子任务只读，不能继续下传收到的编号。续聊和分支都需重新选择 |
| 本次领取的交付件 | 允许转交的交付件可直接交给下一位协作者。含私有回答的成果只沿原委派链交付 | 原始借用关系失效后，不能再领取、挂载或转交借用件。创建分支和固定输入快照不会延长授权 |

[受理](../../apps/server/src/orchmesh/platform/admission.py)时，根任务的 `execution_spec.grants` 固定可读取的文件清单，`request_body.input_ids` 固定本次可转交的子集。子任务的这两个字段只记录实际收到的文件。模型看到的 `can_delegate` 与服务端使用同一份选择。执行前仍核对归属、文件名、摘要和[原始领取关系](../../apps/server/src/orchmesh/platform/sharing.py)。平台控制文件编号与结果领取，无法追回已下载的副本或自动识别模型改写的内容。

[发布时的连接](../../apps/server/src/orchmesh/platform/mcp.py)是核对依据。使用者的同名连接还须匹配地址、传输、加载方式和完整工具目录。只在界面显示匹配的工具清单，不向使用者返回作者地址、连接编号或密钥。确认时重新核对发布指针、预览摘要和当前连接。每位使用者对每个智能体最多保留一行 `agent_mcp_access`，其中保存获准版本、个人连接修订和本次授权编号。撤销会清空绑定并更换编号，旧确认请求不能重放。重新授权只供新任务使用。

[运行时](../../apps/server/src/orchmesh/platform/mcp_grants.py)核对任务固定的授权编号和连接修订。Pydantic AI 负责工具发现、搜索、参数处理和审批恢复，Harness 负责会话与文件操作。平台在模型请求、派发、回执、工作区打开、结算和跨分支领取等环节按用途复核权限。没有单独的权限服务。已经提交的外部操作仍需按原操作号核实，普通撤权会阻止后续受保护的访问。它无法撤销外部动作，也不会主动中断已在运行的命令。

撤权还影响正在等待的任务。例如助手已拿到物流回执，随后暂停等用户补充城市。若用户在这段时间撤权，即使回答了问题，[恢复执行](../../apps/server/src/orchmesh/platform/turn.py)时也会停止，避免把回执再次发给模型。默认助手没有用过该连接的结果时，可以继续处理其他工作。跨分支借用报告也遵循同一原则，失效的共享关系会阻止借用方继续使用已领取的报告，创建方仍可访问自己的交付件。

[紧急撤权](../../apps/server/src/orchmesh/platform/revocation.py)额外停止受影响的活动任务组。撤销智能体的个人 MCP 授权匹配使用者、智能体和本次授权号。删除个人连接匹配使用者及任务实际绑定的连接 ID。管理员停用公共 Skill 时检查所有账号的该技能绑定，排除独立草稿。按绑定判断，无需证明模型已经调用过该工具。

同一组中已完成的子任务也可能把结果交给其他成员，所以检查整个活动组。新任务或对话分支若借用了已结束任务的文件，按[现有借用规则](../../apps/server/src/orchmesh/platform/sharing.py)核对文件编号、账号与来源。上传、创建方自己的交付件和相同内容的其他文件不沿此关系追溯。平台无法追回已发送的内容，也不扫描已提交的正文和快照猜测复制关系。

授权修改、撤销写权和 DBOS 停止入队共用数据库事务。受理和资源核验在相关授权上取共享锁。紧急操作先锁授权，按顺序尝试锁定相关根任务。若与正在更新的任务冲突，返回 409，事务整体回滚。回收沙盒在提交之后执行。

从旧备份还原会丢失备份后的撤权记录。没有独立的更新记录可供比对时，[离线恢复命令](../development/task-runtime-v2.md#离线还原后重置-mcp-授权)统一关闭主助手连接、清空个人授权并更新授权编号与连接修订。普通重启和原库故障接管不执行这一步。

## 工具怎样注册和执行

用户说“请库存助手在后台查一下上海的库存”时，有协作权限的正式主对话已能调用后台派工工具。模型调用 `load_capability(id="collaboration")` 后，下一次请求才包含协作指引和六个函数。用 `discover_agents(query="库存")` 查询候选，将准确的助手 ID 传给 `start_background_task`，本轮就可以回复。只有本轮必须等下级交付才能完成时，才用 `start_agent_task`。无协作权限的任务看不到这组说明，猜出函数名也不能调用。

1. [agent.py](../../apps/server/src/orchmesh/platform/agent.py) 在 DBOS 启动前注册同一个 Agent 的所有能力。[tools.py](../../apps/server/src/orchmesh/platform/tools.py) 通过 `DynamicToolset(per_run_step=False)` 组装基础工具和已授权的 MCP 工具，通过 `DynamicCapability` 按本轮授权返回 `Capability(defer_loading=True)` 或 `None`。不需要额外的分类模型。
2. 执行轮次只携带 [Turn](../../apps/server/src/orchmesh/platform/turn.py) 和压缩历史。进程只缓存本地函数签名和随应用提供的固定指引。函数签名、字段约束和文档由 `FunctionToolset` 生成参数定义、校验和分发。框架可以在本地构造函数，未展开的组不会在普通聊天中提交完整参数。官方 `DBOSDurability` 记录工具步骤。
3. [RunDeps](../../apps/server/src/orchmesh/platform/dependencies.py) 传入服务、任务和写入代次。能力加载不改变授权。执行和复用回执前都要在数据库中复核。单轮工具串行，独立子任务可并行。

| 模型可见范围 | 函数及关键约束 |
| --- | --- |
| 基础工具 | Harness 的提问工具、现有检索，按权限提供偏好保存、网页、`read`。有延迟能力时提供 `load_capability`。读取已绑定的 Skill 不申请沙盒。可继承历史的正式对话可用 `search_history`。存在适用的工具返回时才提供 `read_tool_result` |
| 主对话的[后台工具](../../apps/server/src/orchmesh/platform/collaboration_tools.py) | 有协作权限的正式主对话可直接使用 `start_background_task`、`list_background_tasks`、`answer_background_question` 和 `send_background_message`。试运行、回报和执行者不开放这四个入口。查询已发布助手仍按需加载 |
| [authoring](../../apps/server/src/orchmesh/platform/author_tools.py) | 查找和预览 Skill、列出 MCP 连接、查阅和保存智能体草稿。只供有作者权限的任务。编辑时省略字段保留原值，空列表清空，拒绝显式 `null` |
| [skill_authoring](../../apps/server/src/orchmesh/platform/author_tools.py) | 只含 `save_skill_draft`，另需执行权。先编写工作区目录，校验后保存私稿。发布仍由用户确认 |
| [collaboration](../../apps/server/src/orchmesh/platform/collaboration_tools.py) | 查询助手、查看分工、委派、加入、等待、领取。可直接等待交付。领取和转交材料都要核对任务关系 |
| [workspace](../../apps/server/src/orchmesh/platform/workspace_tools.py) | 只有 Skill 阅读权限时仅可在已绑定目录用 `glob`、`grep`。有执行权限时增加 `write`、`edit`、`run_command`、`present`。展开能力本身不分配沙盒 |

**系统提示与 Skill**　[默认指令](../../apps/server/src/orchmesh/prompts/platform.md)保留授权、核实和交付原则。工具操作步骤随组展开。智能体名单从常驻提示移除。查询助手、草稿和 MCP 连接默认每页 5 项，最多 20 项。Skill 查询默认 5 项，最多 50 项。长说明和文件列表可分段预览。文件名、普通 Skill 的描述和个人偏好只在模型请求的用户资料区出现。

技能包可在 SKILL.md 的 YAML 中用 `metadata.title` 提供展示名。缺省时显示稳定名称。描述只说明用途。`usage.json` 单独提供示例。

[Skill 选择](../../apps/server/src/orchmesh/platform/capabilities.py)把手输斜杠和菜单选择合并，每次最多显式选择 30 项。菜单批量取元数据。导入时通过 Harness `Skills.load` 解析。运行时仅向核准的默认助手提供[受信内置指引](../../apps/server/src/orchmesh/platform/skill_runtime.py)，需匹配系统目录记录和应用附带的整包修订。查不到被绑定版本的受信正文时，不提供相应的创建工具。短的 `agent-creator` 正文由 `SkillDefinition.render` 随创建组提供。较长的 `skill-creator` 按需读取。`read` 只返回指定行，工作区路径、脚本运行条件和存稿方式由 `skill_authoring` 加载时说明。显式选择前者通过 `before_run` 预开创建组，后者预开工作区和技能存稿组。普通绑定仅提供名称和前 200 个描述字符。私稿和第三方文件只当资料，不能触发内置指引。

**MCP**　[连接探测](../../apps/server/src/orchmesh/platform/mcp.py)将两种加载模式的工具声明和独立目录修订保存在原有探测记录中，API 仅返回名称和摘要。受理任务时固定连接、加载模式和目录修订。未探测的按需连接变更后仍可继续普通对话。[远端工具](../../apps/server/src/orchmesh/platform/remote_tools.py)按定义设置 `defer_loading`，交给官方 `ToolSearch`。本地搜索每次最多命中 5 项。先匹配带连接前缀的完整名称，再匹配独立查询中的工具短名。其他结果优先展示未展开的工具，再比较说明中命中的不同中文词数。搜索只在本轮已授权目录内排序。没有目录或修订不一致时不自动连接远端补齐。仅未检测的个人全量连接仍按轮列举。

真正调用任一 MCP 工具时，在同一 MCP 会话核对目标声明，复核当前任务、授权和修订，再登记操作并发送。变更或无法核实时拒发。平台拒绝外部 schema 引用，使用 Draft 2020-12 补足 `Tool.from_schema` 跳过的参数校验。凭据仅在平台端使用。支持原生搜索的模型接口可能接收附带延迟标记的定义，不能把模型当时可用的工具数量等同于网络字节数。

**错误与恢复**　参数无效时，模型收到字段位置和错误类别，可修正后重新请求。已知业务拒绝在持久步骤内转为 `ToolFailed`。已进入函数的内部数据错误不会被当作可重试的输入错误。结果未知的写入仍走核实流程。[时间线](../../apps/server/src/orchmesh/platform/transcript.py) 隐藏流式生成中、参数被拒和结果未知的调用参数，保留已确认的问答和等待信息。原始模型调用和 DBOS 记录仍可能含用户输入，应按对话数据保护。

### 工具如何避免重复执行

以“登记一张工单”为例。服务可能已经写入，助手却没有收到答复。重启时先按原操作号找回执。有可靠查证接口就只读核对，证据不足就请用户核实。即使查不到，原请求仍可能在途中。

**先区分三种判断。** [调用编号检查](../../apps/server/src/orchmesh/platform/agent.py)在同一条模型回复内完成。Pydantic AI 可能在输出工具处拆批，因此必须在任何一批开始前拒绝整条回复中重复的调用编号。下一条回复可复用编号。

| 需要判断 | 使用的依据 | 允许的动作 |
| --- | --- | --- |
| 是原来的调用吗 | 平台由任务及写入代次、模型步骤和调用号派生 `operation_id`。审批后沿用提案的原号 | 找到原来的登记 |
| 仍是同一个请求吗 | 同一任务内核对工具与完整规范化参数的 `request_ref`，包括命令超时与预期文件版本。授权另行复查 | 同号同请求才可读原回执。同号换参拒绝 |
| 可能重复写入吗 | `effect_ref` 比较实际影响。命令忽略超时，文件统一路径并忽略版本检查参数，MCP 保留全部参数 | 只拦截有风险的重发，不会把另一笔操作的成功回执交给调用者 |

**按工具实际影响选择路径。** [操作模块](../../apps/server/src/orchmesh/platform/operations.py)与现有任务锁、数据库事务、DBOS 步骤配合。每项任务最多有一笔未知悉且没有回执的操作。这时仍可读取状态和已领取的结果，首次领取、委派和新写入会被阻止。

| 工具 | 执行及恢复 |
| --- | --- |
| 读文件、查目录、找助手 | 复用 Pydantic AI 的动态工具步骤和 DBOS 已保存结果。普通读取不另存业务回执 |
| 偏好、草稿、委派、准备交付 | `apply_local` 在同一事务中核对原号、执行业务修改、保存回执。委派的 DBOS 入队也在此事务中。文件准备在锁外完成，提交时复核权限。正式交付仍须任务成功 |
| 文件修改、命令和外部 MCP | `begin_effect` 在锁内登记，提交后才派发。`record_evidence` 接收即时或迟到回执。无法确认的调用通过 `CallDeferred` 进入现有人工介入流程。已知悉的答复保持不变，迟到的事实单独保留 |

**失败后的处理。** Pydantic AI 的 `ModelRetry` 用于修正派发前的参数。业务拒绝交给 `ToolFailed` 或返回明确的未执行原因。Harness 校验待改文件，带版本条件的写入也不能重建已删除的目标。命令非零退出仍可能已修改文件，应先检查结果。没有为混合写工具启用统一重试，也不在工具步骤里再嵌套一层 DBOS 步骤。

**MCP 的授权和回执。** [MCP 适配器](../../apps/server/src/orchmesh/platform/remote_tools.py)复用官方客户端，关闭会自动再次提交 `tools/call` 的输入续交。请求在途时撤权，直调只留已收到答复的事实，查证结果不能代替有效授权。超过 1 MiB 或含数据库无法存储的空字符的答复只保留操作号、大小和摘要，不会用作原件。只有管理员[明确配置查证](../development/task-runtime-v2.md#配置-mcp-回执查证)的工具才传操作号并尝试只读查询。

## 六张表各记录哪件事

[ORM 和索引](../../apps/server/src/orchmesh/storage.py) · [数据库迁移](../../apps/server/migrations/platform_versions/r20261220_task_control.py) · [领取记录](../../apps/server/migrations/platform_versions/s20261220_collect_results.py)

| 表 | 保存的事实 | 最关键的约束 |
| --- | --- | --- |
| `task` | 身份、归属、版本、时间、当前暂停、写入代次和结局 | 同一对话只有一个未结束的前台任务。后台根任务单独记录派工来源和回报任务号。`is_report` 只能标记前台根任务。根任务请求号在账号内唯一。新子任务的 `request_key` 为空 |
| `task_input` | 原始请求与引用、执行配置、分支起点、重做来源 | 受理后保持不变。候选和已发布的完整定义由版本取回，仅保存本次技能选择差异。模型密钥与 MCP 凭据留在配置端 |
| `delegation` | 调用方、执行轮次、工具调用号、目标、是否复用、首次领取时间 | 同一目标可以被不同调用方复用。每方分别登记领取时间 |
| `pending_action` | 提问、单次审批、待核实、等任务和收尾，包含截止时间及已冻结的答复 | 主键为任务、暂停批次、调用号。一项待办最多答复一次 |
| `task_operation` | 操作号、代次、工具、请求与查重摘要、查证工具、回执及知悉时间 | 同一任务至多一笔待核实且未知悉的操作。外部请求发出前登记意图 |
| `sandbox_binding` | 创建名、代次、实例 ID、镜像和策略、检查点、退出证据 | 每任务至多一条未释放记录。未证实退出时保留占用 |

原有 Task 从 29 列变为 17 列。保留的字段可以按四组读。

- `id / owner_id / conversation_id / root_id / parent_id` 定位归属和创建树。
- `request_key / version_id` 确定本次请求和执行版本。
- `created_at / started_at / stop_requested_at / finished_at / admin_hidden_at` 分开记录发生时间。管理端隐藏不改变执行结果和去重。
- `pause_id / writer_epoch / revision / outcome / resolution` 控制续跑、并发与结果引用。完整消息、问题列表、运行配置、协议 ID、沙盒状态和清理进度已退出主表。

账号、对话、智能体版本、文件授权、DBOS 内部表和 Harness 会话表另计。按项目约定，业务表无外键。每次业务写入显式核对账号、对话、根任务和目标，先锁根行再锁具体成员。该锁保护同一协作的短事务，模型、沙盒和外部网络调用在锁外进行。


## 状态与事务边界

`Task.status` 由时间、`pause_id` 和 `outcome` 推导，Python 和 SQL 使用相同优先级。已经结算先看结局，随后依次检查停止请求、暂停、首次接手和受理。模型生成中、等沙盒名额、正在保存等信息只用于显示活动。

```mermaid
stateDiagram-v2
  [*] --> accepted: 受理并入队
  accepted --> running: 首次接手
  accepted --> cancelling: 启动前停止
  running --> running: 结算前有未读取的补充，沿用同一任务修订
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

### 运行诊断与状态归属

以“等待中”为例。用户还没回答时，执行工作流可以一直处于 `PENDING`，本机也没有占用模型名额。若工作流已经意外终止，业务记录仍可能是同一条“等待中”。[管理员诊断](../../apps/server/src/orchmesh/admin_runtime.py)保留这两份证据，给出核对建议。诊断结果只在本次请求中有效，不参与任务转移。

- [Task.status](../../apps/server/src/orchmesh/storage.py) 表示业务进展。[协作图和运行诊断](../../apps/server/src/orchmesh/platform/views.py)共用活动判断。模型名额、沙盒排队和临时预览只能解释本机这一刻在做什么。
- [DBOS 客户端](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_client.py#L1945)按本页任务号和可能的停止工作流号一次读取，明确应用与函数名，关闭输入和输出读取。空页跳过查询。业务连接在查询 DBOS 前释放，取回后再批量核对任务修订，期间有变化就提示刷新。无需新表、后台轮询或恢复队列。
- 停止范围沿创建树计算。发起者的工作流号为 `close/<发起任务>`，清理子流程使用 `close/<发起任务>/<当前任务>`。诊断优先查询对应子流程，尚未启动时看发起者。重叠停止分别显示。按同一账号、对话和根任务查找停止祖先，覆盖分页之外的发起者。不跟随复用关系。原执行流程可能先因失去写权正常返回，DBOS 会保留其 `SUCCESS`。任务是否取消仍以业务结算为准。
- Pydantic AI 的 [DBOSDurability](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L114) 记录每轮模型和工具步骤。[延迟调用](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/_deferred.py#L112)和 Harness 的 `ask_user_result` 负责续答校验。[Harness 会话](../../apps/server/src/orchmesh/platform/history.py)和待办共用事务，诊断只需查当前批次的待办种类、数量和期限。无需重建 Agent、读取会话正文或反序列化工作流异常。

[运维判断与验收](../development/task-runtime-v2.md#管理员运行诊断) · [原始调研](../research/task-workflow-agent-run-20261221.md#还缺哪项运行保障)

### 哪些写入必须一起提交

| 业务动作 | 同一 PostgreSQL 事务内 | 提交失败时 |
| --- | --- | --- |
| [提交请求](../../apps/server/src/orchmesh/platform/admission.py) | 锁定对话、核权和查重、冻结输入、写主任务、`enqueue_in_transaction` | 无孤立工作流。原请求号可重试。换参数复用同一号会冲突 |
| [安排工作](../../apps/server/src/orchmesh/platform/coordination.py) | 锁对话和根，查调用回执，核对版本与文件。创建才占用容量并入队，加入只登记关系 | 任务、委派、回执和入队同时回滚。提交后重放按调用号和参数摘要取原答复 |
| 首次接手 | 校验可接手、递增写入代次、按上次确认的锚点创建 Harness 分支 | 找不到原历史则明确失败，避免偷偷从空上下文回答 |
| [发布等待](../../apps/server/src/orchmesh/platform/pauses.py) | 保存本轮新增消息和待返回的调用、写暂停编号与本批全部待办、检查环与已完成目标 | 公开记录看不到半批提问。已完成的目标当场满足等待 |
| 回答、确认或晚到回执 | 校验归属、批次、调用号和期限，写结果、增加修订号，用 `send_bulk_in_transaction` 唤醒 | 完全相同的回答可重复提交，答案不同或来自已失效批次会被拒绝 |
| 继续 | 任务持有该暂停号且全部待办已解决，清除暂停、推进代次、返回原调用结果和状态 | 多次通知不会发起第二轮。未齐时继续用 DBOS 等待 |
| [成功或失败收尾](../../apps/server/src/orchmesh/platform/lifecycle.py) | 检查子树和沙盒已释放、写结局。成功才登记成果引用。满足条件的所有等待者同时冻结结果并发出通知 | 任一步失败整笔回滚。单独的失败事务只能处理原来的接手、轮次或暂停 |
| 请求停止 | 校验目标任务号和对话，逐项撤销该创建子树的写权，事务入队 `close_tasks` | 旧页面的停止按钮不能停止后续请求。实际取消和退出确认在锁外完成 |

[受理与模型配置](../../apps/server/src/orchmesh/model_registry.py)共用 PostgreSQL 事务级建议锁（advisory lock）。普通请求和试运行取共享锁，不同对话可以并行受理。同一对话仍由行锁串行处理。管理员保存配置时取排他锁，再核对配置修订和活动任务。如果刚受理的任务还在使用该模型，保存返回 409。配置文件仍由单个业务进程原子替换，文件写入不参与数据库回滚。

[dispatch.py](../../apps/server/src/orchmesh/platform/dispatch.py) 把调用者的 SQLAlchemy 连接传给 DBOS。工作流里的业务事务使用 `AsyncSQLAlchemyDatasource.transaction` 和同一业务引擎。Harness 借用该事务里的 asyncpg 连接。三者要指向**同一个 PostgreSQL 数据库**。不能把 DBOS 系统表移到另一个库后继续假设提交是原子的。

### 人工介入和恢复

假设助手问“选哪个仓库”，同时申请调用外部工具。用户可以先拒绝调用，再从手机上选仓库。重连时只看到还没答的问题。答齐后，助手在原任务里收到仓库选择和拒绝原因，可以继续准备草稿。

| 使用者要做什么 | 运行时如何处理 | 等不到答复时 |
| --- | --- | --- |
| 补充信息或确认事实 | Harness `AskUser` 和 `ask_user_result` 按原题校验。即便选项叫“同意发送”，回答本身也没有执行权限 | 默认 24 小时后结束任务 |
| 允许或拒绝一次外部调用 | [MCP 适配器](../../apps/server/src/orchmesh/platform/remote_tools.py)校验参数后抛出 Pydantic AI 的 `ApprovalRequired`。恢复时按原调用号交给 `ToolApproved` 或 `ToolDenied` | 默认 15 分钟后拒绝该次调用，其他工作可以继续。等其他回答期间批准也会过期 |
| 知悉操作结果未知 | [操作记录](../../apps/server/src/orchmesh/platform/operations.py)单独记 `acknowledged_at`。允许继续，保留未知结果和防重约束。真实回执晚到可消除提醒，已经返回的结果和任务结局保持不变 | 无自动知悉。用户可停止任务，提醒在停止和提问超时后仍保留 |
| 发布智能体或审核 Skill | 仍走对应的版本、归属和审核流程 | 维持原发布状态 |

**一次暂停，一批待办。** [暂停事务](../../apps/server/src/orchmesh/platform/pauses.py)保存本轮全部延迟调用。主任务和子任务共用[同一组答复类型](../../apps/server/src/orchmesh/platform/interactions.py)。用户只能答复自己任务中指定批次、指定调用的原类型，答复与 DBOS 通知同事务提交。重复提交相同答复可安全返回，冲突答复被拒绝。DBOS 负责持久等待、计时和重放。收到通知后[重查整批](../../apps/server/src/orchmesh/platform/lifecycle.py)，答齐才用 `DeferredToolRequests.build_results` 恢复。用户离开页面无需另行暂停，暂不提供任意时刻冻结进程的功能。

**批准只能消费一次。** 默认对外部 MCP 调用展示连接名、目标主机、工具和完整参数。无法完整展示时拒绝执行。平台将审批绑定到任务所有者、智能体版本、连接修订、工具定义、参数和操作编号。派发前重新核对授权和期限，使用原操作编号登记意图。相同提案在同批只问一次，拒绝或过期后同任务换调用号也不能重发。管理员可以对明确受信的工具免审批，详见[配置与验收](../development/task-runtime-v2.md#v215-人工介入验收)。

**停止有独立的收尾过程。** 提交停止会撤销执行资格、关闭待办。会话在清理期间显示正在停止，确认执行与沙盒退出后才显示已停止。恢复旧工作流不会让已停止的任务重新开始。已发出的外部请求仍可能生效。

### 创建、等待、领取是三种关系

库存助手和报价助手都想查华东仓的运费。库存助手先创建查询，报价助手发现它之后按编号加入。两者都能领取交付物，只有库存助手负责查询的收尾。

| 模型要做什么 | 工具 | 平台保证 |
| --- | --- | --- |
| 看现有分工 | `list_agent_tasks()` | 只看同一账号、对话、根任务内的状态和本人关系。符合授权才能看到共享说明。隐藏委派原文、问答、文件名、错误正文和结果 |
| 寻找协作者 | `discover_agents(query=...)` | 查询已发布版本的交付能力和 `shareable`。编辑草稿不会改变已经发布的版本 |
| 发起工作 | `start_agent_task(agent_id, task, delivery, ...)` | 默认独立创建。版本允许共享且委派方填写 `share_as` 时才开启复用。标题只描述可公开的工作范围 |
| 加入已有工作 | `reuse_agent_task(task_id)` | 复查版本、可用状态及调用方自己的输入授权。登记委派关系，保持原有创建者。不能加入自己或祖先 |
| 只等状态 | `wait_for_tasks(task_ids, mode)` | `any` 等任一项，`all` 等全部。按条件满足时的状态返回，失败、过期和确认取消都算结束 |
| 取交付物 | `get_task_result(task_id, ...)` | 只允许已委派或已加入的调用者。未完成时自动等待，按原定位参数恢复。第一次成功领取写入 `collected_at`，已发布的文件才可用作只读输入 |

**并发与重放。** 同一次调用由轮次、模型步骤和调用号标识。重放返回同一回执。换参数沿用调用号会冲突。两次独立的共享委派在根锁内按实际发布版本、任务原文、排序去重后的文件编号及其授权摘要、交付类型、结构化规则和重做来源严格比对。全部相同且可加入时自动复用，标题可以不同。任务原文不同就按新委派处理，即使标题相同。助手可先查分工，自行判断范围是否一致，再按编号加入。

**共享范围。** 发布者允许复用，委派方再填写共享说明。加入、跨分支领取及再次挂载文件时，分别核对当前发布版本、Skill 与 MCP 授权、原输入编号、文件名和摘要。版本下架或被替换后，其他分支无法继续领取，也不能再借旧领取关系挂载或转交文件。创建方仍可读取自己的成果。

**中途提问。** 例如报价助手和采购助手都在等同一份库存报告。库存助手追问配送地区，用户保留默认选择后，只有原委派方能领取报告。勾选允许共享，已加入和后来加入的获授权助手都可能从报告看到地区。原始回答只送回提问方。多次追问时每次单独选择，任何一次私有回答都会关闭共享。拒绝工具审批时填写的理由也按私有回答处理。

[回答事务](../../apps/server/src/orchmesh/platform/pauses.py)在根任务锁内保存决定，给提问任务和原委派链上所有非根祖先写入 `sharing_closed_at`，并用 DBOS 的 `send_bulk_in_transaction` 唤醒受影响的领取者。私有回答不会取消工作。其他分支仍可等待状态，未完成的领取会收到 `TASK_UNAVAILABLE`，之后也不能再加入。原委派方收到 `private_to_caller` 提示，相关文件不能直接向下转交。后续确认不能重开已关闭的共享。

**等待与恢复。** Pydantic AI 的 `FunctionToolset` 校验参数，`CallDeferred` 保存已校验目标和定位参数。[恢复时](../../apps/server/src/orchmesh/platform/agent.py)用 `DeferredToolRequests.build_results` 按原调用号配对，某项读取需要缩小范围时只给该调用返回 `ModelRetry`。Harness 负责会话分支。其 `SubAgentToolset` 按当前运行的后代管理工作，跨分支授权由平台记录。DBOS 在同一数据库事务中入队或通知，等待时释放执行名额。通知只触发复查，领取发生在调用方恢复的事务中。

[等待判定](../../apps/server/src/orchmesh/platform/pauses.py)把提问和可独立完成的工作视作可能的出口。假设当前调用者无法继续，逐轮找出仍能满足全部等待条件、且能等到直属子任务收尾的任务。若 A 等 B 或 C，B 等 A，只要 C 可独立结束，这批工作就能继续。若 A 必须等 B 和 C，B 再等 A 就会被拒绝。直接等自己或祖先始终拒绝。一个不成立的等待只影响对应的工具调用。

**停止与重做。** 停止只沿 `parent_id` 传播。停止报价助手，库存助手发起的查询继续。停止库存助手，其未完成的查询会一起停止，报价助手仍然运行，待确认退出后收到取消结果。已经提交的成果保留。分支停止确认框用当前任务图预览影响，最终范围取决于服务器处理请求时的活跃子树。只有创建方可用 `retry_of` 显式重做已失败、过期或取消的直属工作。发现未核实操作时向领取方告警，阻止可识别的重发。

### 子任务如何直接交付原件

父助手通过 [discover_agents](../../apps/server/src/orchmesh/platform/catalog.py) 查看已发布版本的 `deliveries`。调用 [start_agent_task](../../apps/server/src/orchmesh/platform/collaboration_tools.py) 时必须填写 `delivery`，没有默认类型。受理时再次检查版本能力，把选择写进子任务的 `TaskInput.request_body`，与委派关系和工作流入队一起提交。直接对话与草稿试运行没有此参数。只支持分析的版本在受理时拒绝原件请求。

| 委派要求 | 任务成功必须具备 | 父助手如何取用 |
| --- | --- | --- |
| `original` 原件 | 一份经过授权和校验的文件或成功 MCP 回执 | 下载完整文件，或用 `line`、`query`、`offset` 从原文定位。二进制只交文件 |
| `structured` 结构化数据 | 一份来源可核对、完整通过委派方 `result_schema` 校验的 JSON 对象或数组 | 小文档直接返回对象或数组。大文档先给结构或直接按 `json_path` 取值 |
| `report` 分析报告 | 非空文本。可以附带通过 `present` 提交的材料 | 领取正文、按需翻页和查阅附件。报告没有原件引用输出工具 |

例如父助手委派台账员取原始台账，设置 `delivery="original"`。子助手从它绑定的 MCP 获得回执，提交回执的 `ref`。父助手可以直接用 `get_task_result(task_id, line=15)` 领取第 15 行，以后再从同一份已授权的原件查第 19 行。委派 JSON 时，可以用 `json_path=["items", 14, "Serial"]` 直接取值。

**平台核对来源、交付类型和父助手声明的规则。** 父助手负责把用户要求写完整，子助手负责选择来源。平台不会擅自取最后一份回执，也无法证明上游报价真实或未声明的业务条件成立。沙盒自行生成的文件只保证与提交时的字节一致。报告质量需要单独评价。

1. [运行时](../../apps/server/src/orchmesh/platform/agent.py)按每轮冻结的要求选择 Pydantic AI 输出。原件与结构化只允许 `ToolOutput(deliver_result)` 成功。没有可用来源时，`ToolOutput(DeliveryFailure)` 以 `cannot_deliver` 结束本次工作，业务任务记为失败，不发文件。报告使用 `TextOutput(report)`。三种模式都支持 `DeferredToolRequests`。错误文本或无效引用由 Pydantic AI 在重试额度内纠正，耗尽后失败。恢复后使用原约束，迟到的确认回执也能保留原引用。
2. [原件选择](../../apps/server/src/orchmesh/platform/delivery.py)支持本任务成功的 MCP 结果、显式授权的输入、已用 `present` 提交的文件。后两种要求该任务有执行权限。Pydantic AI 的 `ToolReturn.metadata` 保存本地操作 ID，模型只需提交短引用或文件 ID。失败、超限、结果未知、私有指令和未提交的工作区文件不在可选范围内。
3. [结算事务](../../apps/server/src/orchmesh/platform/lifecycle.py)检查写入代次、任务终态、冻结的交付类型和授权。需要等待子树时，候选结果只存选择信息。最终成功才从原始操作、输入授权或已提交文件解析原件。MCP 再核对所属智能体、连接修订和目录。回复文本保存为 UTF-8，结构化值保存为 JSON。应用自行包装的同名业务字段在这里还原。保真基准为官方 MCP 客户端返回并被平台接收的值，不涉及协议封包、字段顺序或格式空白。
4. [文件存储](../../apps/server/src/orchmesh/platform/artifacts.py)复用现有不可变文件、下载接口和发布事务。输入交付生成独立副本，原输入归属不变。`present` 已提交的文件复用其 ID。原件和结构化任务只发布选中的一个文件。正文不写入任务摘要，任务保存名称、文件 ID、大小、来源种类和 SHA-256。磁盘文件可先于事务创建，回滚后没有可访问的数据库登记。重复结算使用相同标识。
5. [结果定位](../../apps/server/src/orchmesh/platform/result_pages.py)校验原件后，按一种方式取证。行号从 1 开始，显式行标签必须唯一，未编号文本按物理行读取。仅在传入 `line` 时按行领取。父任务中提及行号不会改变默认返回范围。`query` 按字面查找，`json_path` 用 Pydantic `AliasPath` 按键和从 0 开始的数组下标读取。区分字段不存在和字段值为 `null`，拒绝重复键、非有限浮点数、从 JSON 文本提取时会发生数值变化的浮点数和过大字段。为会话存档和重放保留嵌套空间，结构化深度上限为 64 层。二进制只交付文件。普通模型答复仍按报告文本读取。
6. [历史回读](../../apps/server/src/orchmesh/platform/evidence.py)只处理本分支原主任务已领取的报告。原件 ID、名称和摘要必须匹配当前文件授权。每次历史查询最多验证 32 份、合计 4 MiB 的原件，命中限制时显式检索标注范围。原件缺失、被替换或权限失效时不以模型摘要顶替。已经发布的文件有独立的文件授权，后续撤销 MCP 不会追溯删除已交付文件。

Harness 0.83.0 的 `TaskOutputPart` 封装子模型撰写的报告。现有 DBOS 工作流和 Harness 对话存储继续负责等待与记录。上面新增的应用逻辑处理来源授权、原件落盘和定位，无需另一套任务执行器。详见[原件交付实验](../development/live-delivery-20261222.md)和[强制交付类型的对照实验](../development/live-contracts-20261222.md)。

### 结构化数据怎样进入计算

例如用户要算一张采购单的人民币总额。父助手委派时传入下列两个参数，另传 `agent_id` 和 `task`。子任务交付后，父助手通过 `get_task_result` 领取文件。需要计算时，具备执行权限的助手可用 `run_command` 在沙盒运行脚本，直接读取 `input_path` 指向的完整文件。公式、计量单位和报表格式由助手或 Skill 决定。

```json
{
  "delivery": "structured",
  "result_schema": {
    "type": "object",
    "properties": {
      "rows": {
        "type": "array",
        "minItems": 1,
        "items": {
          "type": "object",
          "properties": {
            "sku": {"type": "string", "minLength": 1},
            "quantity": {"type": "integer", "minimum": 1},
            "unit_cents": {"type": "integer", "minimum": 0},
            "currency": {"type": "string", "const": "CNY"}
          }
        }
      }
    }
  }
}
```

1. [受理](../../apps/server/src/orchmesh/platform/admission.py)只允许 `structured` 携带规则，且必须提供。先校验声明，再冻结到委派请求。交付字段只作为这次子任务的参考数据传入，等待和任务列表不公布规则。子助手只交原件引用，无权更改要求。
2. [校验](../../apps/server/src/orchmesh/platform/result_schema.py)采用受限的 JSON Schema 写法。对象和数组可以嵌套。每个声明的属性都必填，明确写 `required` 时须列出全部属性。默认保留额外字段且不为其类型背书，`additionalProperties: false` 拒绝额外字段。数组默认至少一项，可以设 `minItems: 0`、`maxItems`，或用扩展 `uniqueBy` 指定一个必填的字符串或整数行键去重。
3. 标量支持 `string`、`boolean`、`integer`、`number` 和 `const` 或 `enum`。字符串可限制长度和 Rust 正则 `pattern`。数值可设 `minimum`、`maximum`、`exclusiveMinimum`、`exclusiveMaximum`、`multipleOf`。严格区分布尔、整数、小数和字符串。`"2"`、`2.0`、`true` 都不能当作整数 2。小数步长以读到的十进制值精确判断。计算金额优先用整数最小货币单位。
4. [交付](../../apps/server/src/orchmesh/platform/delivery.py)在成功结算事务内对选中的整份原件校验，迟到回执与等待子树后恢复沿用同一入口。MCP 以官方客户端交给平台的值为基准，存储前记录摘要，回读不一致即拒收。只在平台明确记录过包装的情况下才解开 `mcp_result`。校验器的输出不替换原始文件。成功后记录文件和声明各自的摘要，[领取](../../apps/server/src/orchmesh/platform/coordination.py)再次比对。
5. 任一行不合格，子任务失败，不发布文件、不记领取、不向父任务返回部分数据。错误只含声明的路径和错误类型，如 `$.rows[49].quantity (greater_than_equal)`。失败状态提示停止依赖这份数据的计算。父任务的其他独立工作仍可继续。上游操作回执保留，不能因校验失败自动重发。

声明上限为 8 KiB、8 层、每对象 64 个字段。未知关键字、引用、组合规则、无效模式等在入队前拒绝。没有给模型开放自定义代码校验、跨字段公式或外部查表。原始文件可用 `original` 转交，但不会取得业务校验标记。详见[源码取舍与采购单实测](../development/live-calculation-20261222.md)。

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
- **等待**。保存消息和待办后用 `DBOS.recv_async` 等待 `pause/<批次>`。超时从数据库截止时间计算。等待者不占模型名额、数据库连接或沙盒。共用队列不设置会被父任务占满的运行数上限。模型名额只在真正运行一轮时取得。
- **中断外部调用**。[操作记录](../../apps/server/src/orchmesh/platform/operations.py)以任务代次、模型步骤和调用号定位一次操作，并核对工具和操作内容的摘要。写文件、改脚本、执行命令和 MCP 先登记再派发。重放时有回执就复用，无回执就停下核实。确认未知后同一任务不会因超时参数改变而重发原命令。写入和编辑按工作区相对路径、内容和替换片段去重，变更校验条件也不会重发。同一任务尚有未决操作时，后续文件写入、命令、MCP 调用、偏好和草稿写入会返回未执行。已有回执仍可重放。
- **MCP 是否可以再发**。派发前的参数错误可以修正。派发后即使工具明确报错，也可能已经修改外部数据。平台通过 Pydantic AI 的 `CallDeferred` 进入已有核实流程。用户知悉后，结果仍为未知。在同一账号、同一对话中，按连接 ID、远端工具名和完整参数拦截未核实操作的重复派发，包括下一项任务。独立任务树并发时，PostgreSQL 事务锁按上述范围串行查重和登记，提交后才发出网络请求。仅改连接显示名无法绕过检查。超出 1 MiB 的回复保存大小和摘要，阻止同一任务树内因内容缺失重复调用。参数不同、连接不同或另一对话不在此保证内。
- **用户停止**。[事务](../../apps/server/src/orchmesh/platform/lifecycle.py)冻结创建树。[清理工作流](../../apps/server/src/orchmesh/platform/durable.py)用 [DBOS 批量取消](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_dbos.py#L3161)停止执行及其轮次。先按稳定顺序启动所有直接子任务的清理工作流，再回收自身沙盒，最后等所有子任务完成后结算。一个分支暂时拿不到退出证明时，通过 `DBOS.sleep_async` 退避重查，其他分支仍可释放名额。若本机工具仍在清理，通过退出事件等它结束，等待期间不占数据库事务。即使本机没有活跃轮次，也要独立确认旧沙盒已退出。收到停止请求不表示外部写入已经被撤销。无法确认退出时保持占用并退避重试。
- **能力边界**。已提交步骤可复用。模型服务在生成时进程死亡，若尚未保存响应且原截止时间仍有效，可能再次请求并计费。真正的外部扣款、发信等仍需提供方支持幂等键或可查询回执。平台没有跨系统恰好一次的承诺。

## 对话怎样延续

[history.py](../../apps/server/src/orchmesh/platform/history.py) 用账号作为 Harness 的 `scope`。每项任务有自己的 `session_key`。前台任务从上一次成功的 `source_session + head` 分支开始，后台任务和子任务从空历史开始。新任务重置模型请求预算，回答原问题保留原预算。失败、过期或取消的任务可查看已保存的片段，后续主任务继承它开始前的有效锚点。

### 每次实际发给模型什么

例如用户问“上次的物流单里，第 125 号包裹的交接码是什么”。平台先找该对话分支已保存的回执，把匹配位置附近的原文放进这次请求。模型可以沿引用翻页，也可以主动搜索。整个查阅过程不连接物流服务。用户仍能在原任务时间线里查看当时的结果。

| 数据 | 模型请求中的处理 | 原文及边界 |
| --- | --- | --- |
| 平台规则、助手指令 | 当前版本生效的指令，工具指南随能力展开 | 旧任务的系统提示、工具发现记录和授权不会转给新任务 |
| 旧问答 | 按完整用户轮次保留最近内容，以及确认问答、成果路径、草稿编号和已确认的未知操作警示 | [Harness 分支](../../apps/server/src/orchmesh/platform/history.py)仍保留原始条目。继承前缀剔除工具正文、保存偏好的参数和中间推理 |
| 较早的要求 | [主动召回](../../apps/server/src/orchmesh/platform/relevance.py)优先取窗口外的相关用户原话和最终答复。模型也可以用 [search_history](../../apps/server/src/orchmesh/platform/recall.py) 查短语或编号 | 从当前账号的 Harness 分支取最近 2,000 个条目，截到继承锚点，只查匹配成功主任务的问答。草稿试运行、子任务和只读旧历史均不开放 |
| 历史原件 | [证据来源](../../apps/server/src/orchmesh/platform/evidence.py)包括已确认的 MCP 回执、成功命令结果、主任务已领取的成功子报告。摘录附来源、引用和字符位置 | 限原智能体。检查连接授权、配置及目录修订，或执行权限、原技能版本和输入文件。子报告要求协作权限和领取记录。不能查子任务内部消息、文件正文或未领取结果 |
| 工具结果分页 | 最近两项长结果保留正文或首尾预览。用 [read_tool_result](../../apps/server/src/orchmesh/platform/outputs.py) 按原文字符位置或关键字定位。每页默认 1,000 字符，最多 1,600 | 当轮引用取自当前 RunContext。历史引用来自已授权回执或报告，每次回读重新检查。MCP 单个 JSON 回执上限 1 MiB，超限时不重发写操作 |
| 子任务报告 | [`get_task_result`](../../apps/server/src/orchmesh/platform/coordination.py) 可按行、关键字或 JSON 路径直接从交付件定位。未指定位置时短答直接返回。超过 1,400 字符的报告和普通原文先给首尾，结构化文档给出顶层键或数组长度。指定 `offset`、`limit` 取原文连续页，最多 4,096 字符。文件单独用 `file_offset`、`file_limit`，默认 5 件，上限 20 件 | 每页检查任务树、调用者和委派关系。首次领取成功结果时记录一次时间。后续翻页不重置领取状态。正式结果和文件归属不变 |
| 待答问题、等待和未知操作 | 同一任务的工具调用、对应的返回与加载状态继续保留。问题和等待不走通用结果分页 | 由 Pydantic AI 的 `DeferredToolRequests`、DBOS 等待和平台回执共同核对。摘要不能证明某个动作已经成功 |

[请求窗口](../../apps/server/src/orchmesh/platform/context.py)共用一套预算。DBOS 的 `read_turn` 先精简继承前缀，`prepare_model_request` 再用当步真正声明的工具核对。优先预留输出，剩余窗口再留 10% 的格式余量，减去工具声明估值。旧问答最多使用其余预算的一半且不超过约 8,192 token。通过 Harness `estimate_token_count` 估算，不能作为供应商收费依据。仍放不下时缩短预览，最后明确拒绝超限请求。不会静默截掉当前目标或伪造待答结果。

### 主动召回和显式查阅

1. [任务输入](../../apps/server/src/orchmesh/platform/turn.py)冻结 Harness 继承分支的响应条目 ID 和范围提示。分支决定能看到哪些任务。凭据、回执正文和当前授权状态不会随这些 ID 写入工作流快照。
2. 发送模型请求前按当前账号和任务重新查询权限。工具回执、子报告分别最多扫描 4 × 1,024² 字符，按时间从新到旧取完整记录。遇到超限或历史截断，显式检索会提示范围。切换智能体后保留对话可见问答，原智能体的专属回执不随之开放。对话中已经说出的内容仍属于历史问答。
3. 使用当前请求的中文短语、英文词、独立编号和行号定位原文，不用附件正文构造查询。长粘贴只看独立的简短首行。同分优先近期内容。自动附上至多 3 段原文，问答片段取至多 440 字符，结果片段取至多 620 字符，省略号另计。回指、行号或带编号的提问可以触发原件查找。没有证据时仍可能需要模型调用检索工具。
4. 模型主动搜索也最多得到 3 段。直接命中优先于同一请求下的关联回执。多次搜索只在模型请求中保留最近两次结果，预算紧张时保留一次。授权失效后，后续发送前会过滤带该引用的历史搜索和回读页。查阅本身不执行原操作，也不领取新的委派。
5. [发送适配](../../apps/server/src/orchmesh/platform/context_model.py)复用 Pydantic AI 的 `WrapperModel` 和 `DataCapabilityPart`。历史片段和偏好各有独立的数据标记与固定说明。两者都不能授权操作。渲染后再次核算预算，优先移除低排名的完整片段，保护本轮请求。自动附加内容只进入发送副本，显式工具调用仍按正常流程留痕。

原始条目与模型消息的数量可能不同。一个批次既读文件又提问，平台会先后保存两次返回，Pydantic AI 续聊时可能把两条请求合并。应用只对继承区调用 `repair_messages(..., repair_last_response=False)` 核对消息边界，并记录用户轮次到原始位置的对应关系。恢复时由 `build_results` 和 `remaining` 检查回答，按 `new_message_index` 追加本次新增部分。DBOS 工作流仍只返回本任务的压缩记录和可选最终文本。

### 哪些内容会被长期记住

[偏好条目](../../apps/server/src/orchmesh/platform/preferences.py)沿用同一个管理接口。只在正式直接对话中读写，委派、智能体草稿和 Skill 试运行均禁用。优先当前助手专属偏好，再补全局偏好，同范围内较新的优先。每条最多 1,024 字符，总计最多 20 条、2,048 字符。放不下的整条略过。旧超长条目仍可在管理页查看和精简。

[模型适配](../../apps/server/src/orchmesh/platform/context_model.py)使用 Pydantic AI 的 `WrapperModel`，在 DBOS 的模型步骤真正发出请求时复核开关和权限。使用 UserSource 标明已保存的用户偏好，当前要求优先。关闭或删除影响后续发送，已发给供应商的请求无法收回。用户原话、助手复述、原始工具参数和 DBOS 恢复数据仍有各自留存周期。时间线隐藏保存偏好的参数。修改设置不会删除用户聊天。

工具只应保存用户明确表达的稳定偏好，不扫描聊天自动提炼记忆。按账号序列化写入，同范围首尾去空白后完全相同的条目复用 ID。工具不能自动重开用户停用的条目。保存与操作回执在同一业务事务内完成。不同表述、语义冲突仍由用户在管理页修改。

[模型输入面板](../../apps/server/src/orchmesh/platform/transcript.py)按同一窗口和预览规则重建消息，标记原始前缀省略数、工具名、是否使用更短预览、附加资料和发送时的偏好及历史检查策略。消息 token 估值不含工具定义和发送时补入的偏好与历史片段。面板不复制这些自动附加的正文，也不展示私有推理或原始网络报文。

**复用范围**　Pydantic AI 2.83.0 的 `ConversationStore.load_entries` 提供带 ID 的分支条目，`Model.prepare_messages` 负责渲染附加的数据标记和提示仿冒标记。Harness 0.83.0 的 `ConversationSearchToolset` 复用官方的结果格式和问答 BM25 检索。中文连续短语和编号通过官方 `SearchableHistorySource` 补字面查找。工具调用前的片段排序、业务权限和原件定位由 OrchMesh 负责。旧工具回执在可丢弃的副本中处理。自动压缩会影响原始消息边界，默认外存工具要求额外的工作区。现有分支和正式回执已经有原文，不再创建另一套文件存储、后台摘要模型或记忆同步任务。知识库本轮维持原状。

[分支](../../apps/server/src/orchmesh/platform/session_forks.py)固定原消息锚点、检查点和当时获授权的输入。只读旧会话没有 Harness 锚点，只继承可展示的历史和授权文件。已结束主任务的旧下载不随下一轮编辑改变。

### 聊天与运行时同步

用户在电脑上提问，在另一页回答，两个页面都能看到同一份回复。聊天只保存当前页面的显示状态和草稿。页面关闭、刷新或失联都不会重新执行任务。

| 需要确认的事实 | 读取位置 |
| --- | --- |
| 谁发的，属于哪次任务 | [聊天视图](../../apps/server/src/orchmesh/platform/chat.py)按账号、对话和根任务读取。用户请求固定一条用户消息，最多一条助手消息。自动回报只显示助手消息，后台任务的内部指令不进入聊天。用户正文、引用与请求号来自受理记录。工具附加给模型的资料不能生成用户气泡 |
| 助手说了什么，工具是否返回 | [公开步骤](../../apps/server/src/orchmesh/platform/transcript.py)复用 Pydantic AI 的消息类型、流式事件和增量合并。执行中可使用本进程的预览，暂停或结束后按账号和任务分支读取 Harness 的 `load_entries`。同一条调用内联回执，按出现顺序配对。拒绝的参数、私有推理和未发布下载地址继续受显示规则保护 |
| 谁需要回答，能不能停止 | 前台用当前任务树的 `pending_actions`。后台与跨对话待办从 [GET /api/activity](../../apps/server/src/orchmesh/platform/activity.py) 读取。父任务执行中也能有子任务等待用户。历史提问卡只展示记录，提交仍要由服务端核对任务、暂停批次与调用号 |
| 另一页发起了什么 | 复用工作台共享的协作图发现新前台任务，再读聊天快照。工具时间线保留独立的调用和返回事件，供详情页查看每一步。聊天与详情共用鉴权、取消和重连逻辑 |

[对话详情](../../apps/web/src/features/observation/useConversationDetails.ts)用原生会话历史的第一页确定请求顺序。首次查看同一会话中状态吻合的根任务时，[执行轨迹](../../apps/web/src/features/observation/useSessionTrace.ts)直接使用这一页。目标记录在后面时按起点跳页。子任务、旧会话和已缓存窗口各自读取，避免错用其他任务的记录或旧边界。

[前端](../../apps/web/src/features/chat/store.ts)将生成的消息类型交给 assistant-ui 的 `useExternalStoreRuntime` 和 `ThreadMessageLike`。稳定消息 ID 用于渲染，`task_id` 用于导航与耗时，`request_id` 用于查证发送。工具参数文本、引用渲染、消息缓存、失败后恢复输入均复用官方能力。已删除 `@assistant-ui/react-pi` 和消息序号反查。新分支保留可见内容，去掉源任务和请求编号。旧导入记录只在归档读取处解析。

聊天使用独立的公开字段。Pydantic AI 的通用 UI 导出也涉及系统消息、模型元数据和工具审批状态。平台需要根据实际授权、回执和文件发布事务决定可见性，不能直接下发模型输入。预览可随重放变化，下载权只在成功提交后生效。没有增加消息表、消息代理或恢复队列。

[协议与验证](../development/task-runtime-v2.md#聊天同步与断线恢复)记录了断线、发送回执丢失和跨窗口取消的处理方式。

## 文件与命令在哪里运行

| 操作 | 执行位置 | 持久性 |
| --- | --- | --- |
| 纯对话、查阅所绑定 Skill 的 `read / glob / grep` | 平台按冻结版本读取获授权资料 | 不启动沙盒，不能借只读权限运行脚本 |
| `read / glob / grep / write / edit / run_command` 操作工作区 | 首次需要时自动分配本机沙盒，在该代内串行复用 | `/workspace` 保存普通文件和目录。进程、环境变量、临时目录、链接与特殊文件不会作为可续用状态 |
| 授权的材料和 Skill | 宿主专用只读目录经一次绑定挂载映射到 `/inputs`、`/skills`、`/seed` | 输入按 ID 和摘要核对。子任务不共享主任务的可写磁盘 |
| `present` | 读取受限大小的普通文件、校验、写成不可变副本 | 收到可公开的交付回执且 Task 成功才登记下载。每个文件上限 20 MiB |
| 网页和 MCP | 平台经独立授权的出站连接 | 不继承沙盒的网络权限。按需模式搜索探测目录，执行时才联系服务核实并调用 |

[分配和回收](../../apps/server/src/orchmesh/platform/sandboxes.py)先登记唯一创建名、容量和策略。[客户端](../../apps/server/src/orchmesh/platform/boxes.py)通过私有 Unix socket 调用[执行进程](../../apps/server/src/orchmesh/platform/runner.py)，只传任务标识、已冻结的策略和操作参数。[执行端](../../apps/server/src/orchmesh/platform/engine.py)用本地清单核对引擎和镜像，按固定规则构造挂载和启动参数。首次打开和接管前按当前授权核对目录，拒绝多余输入、Skill、初始归档、链接和内容不符的文件。专用副本可读，外层 `grants/` 仅所属账号可进入。

每个任务最多持有一个运行中的沙盒。只使用 `runsc`，非 root、只读根文件系统、移除 capabilities、禁止提权，默认 1 CPU、1 GiB、128 个进程。工作区与临时目录用 tmpfs。接管复核容器全 ID、启动时间、运行时、挂载、资源和网络，禁止 Harness 隐式启动已退出的容器。业务进程重启后可接管还在运行的原容器。仅当执行端核对原实例并确认退出，且有可用保存点时，才允许在同一执行轮次内回收旧实例、重新核验授权并创建新实例。沿用写入资格和原名额。容器消失但没有退出证明、身份异常或有操作待核实时，不自动重开或重发命令。

`write`、`edit` 和 `run_command` 共用[写入流程](../../apps/server/src/orchmesh/platform/workspace_tools.py)。文件修改或命令执行完毕后，[沙盒模块](../../apps/server/src/orchmesh/platform/sandboxes.py)先在事务外归档普通工作文件，核对绑定和写入代次后，才在[回执事务](../../apps/server/src/orchmesh/platform/operations.py)内更新草稿指针。提交失败时仍指向上一次已确认的草稿。命令返回非零也可能修改文件。明确拒绝的编辑跳过保存。若命令或保存中断，保留上一次已确认的版本，待使用者核实。恢复后挂载的初始版本在该实例存活期间固定，后续写入只推进私有草稿。草稿不能直接下载或让其他任务继承。

[保存](../../apps/server/src/orchmesh/platform/workfiles.py)在沙盒内归档，分块读取。平台校验文件名、条目、总量和完整性后按摘要安装，默认最多 64 MiB、10,000 个条目。持久等待或正常结束前先保存候选快照和关闭决定。执行端按 ID 停止，确认状态与 PID 为零，平台记录停用证据后才非强制删除。先前未完成绑定时，按原创建名和所属数据目录找回身份。未启动过的实例记录 `exited = null`。按名称和 ID 复查不存在并清理关联网络后才释放名额。

若沙盒已删除而释放事务未提交，接管时沿用原关闭决定和候选快照，重新核验退出，不为补做归档而启动空盘。仅仍有写权的执行者可以推进保存点。若停止请求先提交，即使归档已经准备好，释放也会丢弃该候选引用。取消的任务保留进入时的续聊位置和工作区，已完成任务与已发布交付件不变。文件系统与数据库无法原子提交，遗留文件可做[离线盘点](../development/task-runtime-v2.md#离线盘点工作区)。

默认 `--network none`。配置依赖源时，[执行端](../../apps/server/src/orchmesh/platform/egress.py)为该任务建立独立内部网络及单独的 gVisor [转发容器](../../deploy/egress.py)，固定获准域名的公网 IPv4，只按 TLS 握手中的明文 SNI 转发 443 端口请求。加密后的路径、请求头与上传内容不受过滤。

## 解释边界

这是**单机、单业务进程**的实现。`runtime.lock` 保护同一数据目录。执行进程持有高权限 Docker socket，属于受信任的主机管理组件。开发模式下同一用户可访问 Docker，不具备部署容器的权限隔离。同库多副本、跨主机接管、PostgreSQL 主备切换和针对恶意租户的完整隔离评估都不在当前验证范围。应用数据库和持久文件都需要备份。

继续设计请先看[验收和已知限制](../development/task-runtime-v2.md)。取舍过程见[领域模型](multi-agent-collaboration.md)、[字段与事务提案](task-data-and-transactions.md)和[开源方案对照](../research/task-open-source-alternatives-20261220.md)。

2026-12-21 的后续研究包含[技术栈与耦合审视](../research/v2-stack-coupling-20261221.md)、[Task、Workflow 和 Agent Run 的职责与对照实验](../research/task-workflow-agent-run-20261221.md)以及 [Harness 源码核对](../research/harness-task-evidence-20261221.md)。其中的删减方案只在隔离副本试验，本文描述当前运行路径。

协作专题见[创建、委派、等待、领取与停止](../research/collaboration-model-20261221.md)、[T3 Code 与 Orca 源码对照](../research/collaboration-peer-systems-20261221.md)和[隔离实验](../research/collaboration-experiments-20261221.md)。单项等待并领取、改进混合等待检查均为实验方案。

[共享任务的归属与停止范围](../research/shared-work-ownership-20261221.md)比较了由主助手或不同分支先创建同一工作的结果，包含重启验收和分支停止的交互建议。

[任务发现与按编号复用](../research/task-discovery-20261221.md)中的显式加入、严格相同请求复用和候选复查已在 v2.14 落地。v2.24 去掉强制排除候选的步骤。

[委派时的上下文与权限](../research/context-sharing-20261221.md)区分直接对话、委派和跨分支复用，记录了[双账号、故障恢复与 BoxLite 验收](../research/context-sharing-experiments-20261221.md)。当前运行时已关闭子任务的偏好读写。

[工具权限与资源授权](../research/resource-grants-20261221.md)整理 MCP、Skill、知识和文件在发布、委派及撤销时的边界。个人连接授权与委派边界见[当前实现](#委派时谁能用什么)。早期回执复查方案见[隔离实验](../research/resource-grants-experiments-20261221.md)。

[智能体发布与版本](../research/agent-publication-20261221.md)分析草稿、试运行、旧对话升级与下架。[隔离对照](../research/agent-publication-experiments-20261221.md)验证了让线上直接使用作者选中的试跑版本。v2.17 已实现[候选版本原地发布](#智能体怎样从草稿变成线上版本)。

[用默认助手创建智能体](../research/agent-authoring-20261221.md)梳理了自然语言改稿、试运行和作者确认。[服务对照](../research/agent-authoring-experiments-20261221.md)验证了聊天与网页并发编辑及独立试跑。v2.18 已支持[在聊天卡片试跑和发布](#在默认对话里创建智能体)。

[默认助手的能力模块与按需加载](../research/assistant-capabilities-20261221.md)区分授权、模型可见性和实际执行。[八组隔离实验](../research/assistant-capabilities-experiments-20261221.md)对比助手目录分页、按组加载指引与工具、统一搜索和 MCP 目录复用。按组加载、分页查询和本地搜索已在 v2.6 落地，见[服务验收](../development/task-runtime-v2.md#默认助手按需加载验收)。

[默认助手的上下文与记忆](../research/assistant-context-20261221.md)整理系统指令、历史、偏好、知识和子任务结果的取舍。[六组服务对照](../research/assistant-context-experiments-20261221.md)验证请求副本与证据分段，[压缩与恢复实验](../research/assistant-context-compaction-20261221.md)记录直接挂载自动压缩与现有历史下标的冲突。v2.8 支持跨任务回读与主动召回，见[真实模型对照](../development/live-recall-20261222.md)。

[用户交互与人工介入](../research/human-interaction-20261221.md)及[服务实验](../research/human-interaction-experiments-20261221.md)中的单次审批、答复并发和结束后的独立提醒已在 v2.15 落地。

[工具执行与副作用](../research/tool-effects-20261221.md)和[服务与 BoxLite 实验](../research/tool-effects-experiments-20261221.md)中的精确重放、按原号只读查证和迟到证据已纳入运行时。接收方幂等补发仍属实验，生产路径不会自动重发。

[智能体运行时整体设计](../research/runtime-architecture-20261221.md)串起受理、委派、模型运行、等待、交付和停止，按源码列出可复用和可删的部分。[隔离实验](../research/runtime-architecture-experiments-20261221.md)复现了同进程第二个应用启动失败时关闭原有工作流服务的问题，验证了启动互斥、显式依赖、缩小重放数据和跨任务文件继承。上述改动已进入 `orchmesh-v2.4`，见[本轮验收](../development/task-runtime-v2.md#2026-12-21-运行时重构验收)。[原生工具改造](../research/runtime-architecture-tools-20261221.md)已进入 `orchmesh-v2.5`，见[工具验收](../development/task-runtime-v2.md#2026-12-21-工具体系验收)。
