# 智能体运行时应该留下哪些代码

2026-12-21 · 调研基线为 OrchMesh `b1f4b5f`

**实施进度**　启动、依赖注入、执行生命周期和重放数据已在 `orchmesh-v2.4` 中重构，见[现行实现](../architecture/agent-platform-v2.md#应用启动运行与退出)和[本轮验收](../development/task-runtime-v2.md#2026-12-21-运行时重构验收)。下文保留重构前的判断和实验数据。22 个本地工具已于 `orchmesh-v2.5` 切换到原生签名，见[工具验收](../development/task-runtime-v2.md#2026-12-21-工具体系验收)。

[服务对照与复现](runtime-architecture-experiments-20261221.md) · [Agent 和 Harness](runtime-architecture-harness-20261221.md) · [DBOS](runtime-architecture-dbos-20261221.md) · [工具迁移](runtime-architecture-tools-20261221.md) · [现行架构](../architecture/agent-platform-v2.md)

**建议保留一个服务进程、一个复用的 Pydantic AI Agent 和三种 DBOS 工作流。** 一个用户发布的助手对应一份版本配置。一个需要独立负责、等待或交付的工作对应一个 Task。每次从开始或恢复执行到交出回答、提出问题或要求等待，调用一次 `Agent.run`。一次调用可以向模型发出多次请求，使用多件工具。

最值得动的三处是启动时谁持有运行资源、一轮要交给 DBOS 多少数据、每个工具的规则要写几遍。先改这三处。让用户能找回成果、阻止旧进程覆盖新结果、处理外部操作结果未知的代码都要留。

## 用一次报价说明分工

用户说“按上传的价目表出报价，先找库存助手确认数量”。库存助手问发往哪个城市。关掉页面，第二天在手机上回答。主助手领回数量，运行脚本，交付文件。

| 发生的事 | 系统如何处理 | 此时还能恢复什么 |
| --- | --- | --- |
| 用户提交、网络重发 | 受理事务固定版本、输入和文件授权，写 Task，事务内入队 | 同一请求返回原任务，提交失败不会留下已入队的孤儿 |
| 主助手委派库存查询 | 主助手的工具调用站内委派。新建工作有自己的 Task 和工作流。复用已有工作只新增有权领取的关系 | 任务归属、等待对象、能看到的文件分开判断 |
| 主助手等待，库存助手提问 | 两次 `Agent.run` 都正常结束。各自保存会话和待办，释放模型名额，已用过的工作区封存并确认退出 | 两个 Task 可以都在等待。只给一个模型名额也能继续 |
| 用户第二天回答 | 事务记录答复并唤醒对应工作流。工作流复查整批待办，齐备后给新一轮写权限 | 续答带回原会话和累计用量，不重复发原提示，不用昨天的模型调用超时来限制今天的答复 |
| 库存任务结束 | 保存结果、唤醒等待者。主助手确认领取权限，取必要结果 | 其他复用者可独立领取。等待者不会自动读到库存助手的整个对话 |
| 主助手交文件 | 平台核对沙盒退出与文件快照，再同事务提交会话、任务结论、可下载文件记录和通知 | 页面刷新能重建历史。提交失败时不能把预览当成交付 |

因此同一层出现两种完成状态很正常。库存助手问完时，**本轮已完成，工作仍在等人**。用户点停止时，**调度已取消，虚拟机可能还在退出**。这两个区别决定了该保留哪些对象。

## 最小执行路径

```text
FastAPI 受理或站内委派
  └─ PostgreSQL 同一事务写 Task、输入、授权和 DBOS 入队记录
      └─ execute_task(task_id)                         负责等到工作结束
          ├─ 领取写权限，按需从旧历史分支
          ├─ run_agent_turn(claim, answers)            只负责一次定时运行
          │   ├─ read_turn 得到可重放的输入
          │   └─ Agent.run 使用本机依赖、会话、预算和授权工具
          │       └─ Pydantic AI 驱动模型与工具，DBOSDurability 记录持久步骤
          ├─ 释放模型名额，封存工作区并确认退出
          ├─ 同一事务提交历史及待办，或提交历史及交付结果
          └─ 仍有待办时复查，必要时 DBOS.recv，齐备再进新一轮

FastAPI 停止请求或上级决定停止
  └─ 同一事务撤销旧写权，按创建树选取范围，独立入队 close_tasks
      └─ DBOS 取消对应工作流及轮次，等本机执行退出，核实沙盒，逐项结算
```

**三种工作流不代表每次聊天都起三个进程。** 一次普通问答通常只有一个任务工作流和一个轮次工作流。一次等待后继续，会再有一个轮次。`close_tasks` 只在停止路径使用。业务子任务独立入队，每个都能执行同样的流程。无需引入另一个执行协调器、各助手独立 Worker、第二个 Agent 循环或恢复队列。

| 尝试继续合并 | 已观察的后果 | 决策 |
| --- | --- | --- |
| 用 DBOS 状态或 Agent Run 代替 Task | [同一次等待](task-workflow-agent-run-20261221.md)在业务层是 `waiting`，任务工作流是 `PENDING`，本轮是 `SUCCESS`。归属、领取与文件发布仍需业务记录 | 保留 Task，以开始、当前待办、停止请求、最终结论[推导状态](../../apps/server/src/orchmesh/storage.py#L338-L355)，不再维护平行状态机 |
| 把 `Agent.run` 直接放进长工作流 | [先前的故障对照](task-workflow-agent-run-20261221.md)在原期限过后重放，会重新进入已过期的一轮 | 保留轮次子工作流。已完成的轮次直接取结果，进行中的轮次仍受原期限约束。不要把整轮塞进一个普通 step |
| 用工作流父子关系表达所有委派和停止 | 复用者和创建者可不同。独立入队的协作者不在 DBOS 后代里。把清理挂在被取消的父工作流下面还会导致自取消被拒 | 平台选范围，DBOS 做调度与递归取消。[停止实测](runtime-architecture-dbos-20261221.md) |
| 用 Harness 的步骤日志恢复一切 | [首轮只提问](runtime-architecture-harness-20261221.md)时默认步骤日志有完成事件，却没有可继续的消息快照。单独保存会话还会在业务回滚后留下历史 | 用 Harness 存正式会话，让 DBOS 恢复执行。只为独立审计需求考虑步骤日志 |
| 直接使用成套 Coder、Researcher 或托管工作区 | 成套能力同时附带默认指引、工具和工作区假设。官方可持久化 BoxLite 引用对预注册和名称有约束 | 挑所需能力，保留本地 BoxLite 和低层适配。没有新的托管依赖 |

## 源码怎样改

### 重构后的代码放在哪里

| 使用者 | 它应该调用的入口 | 可以从这里拿走的职责 |
| --- | --- | --- |
| FastAPI | [tasks.py](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/tasks.py) 提供应用服务和受理入口。[dispatch.py](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/dispatch.py) 只做事务内入队和通知 | 让 lifespan 直接调用启动和关闭函数，去掉只为转发而延迟导入的 `Tasks.start/close`。保留并发受理时的冲突处理 |
| DBOS 工作流 | `durable.py` 只描述执行顺序和持久化边界。领取、停止、结算交给 `coordination.py` 和 `lifecycle.py` | 把 `prepare` 和 `read_turn` 的数据准备放进一个 `turn.py`，让程序能在不启动工作流时测试一次输入。原有 `context.py` 继续管窗口和裁剪 |
| Pydantic AI | `agent.py` 组装 Agent、解析模型、调用一次运行。按授权挑选工具，函数定义与业务实现放在各自模块 | 把 `actions` 的待办转换交给 `pauses.py` 的入口。它本来就定义了 `Action`。移走目录、参数翻译和名称分派后，`tools.py` 无需继续存在 |
| 展示和交付 | `transcript.py` 投影预览和历史，`history.py` 读写正式会话，`sandboxes.py` 管资源，`operations.py` 管副作用证据 | 展示代码不能影响执行资格。工作区目录、文件交付及操作证据不要塞进会话或 Agent 状态 |

判断拆分是否成功，可以用三个改动检验。新加一个本地工具只需改归属模块和它的测试。新发布一个助手只写版本数据。调整任务到期规则只改业务规则与测试。三件事都无需改写模型循环或另起工作流。上表是目标分工，隔离实验保留了部分原文件位置以控制变量。

### 启动一次，调用时只传这一轮需要的东西

[目前的启动](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/durable.py#L293-L331)用模块全局变量保存数据源、Agent 和五个事务函数。另一个 [runtime.py](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/runtime.py) 保存服务实例。模型解析、工具、预览随时通过 `current()` 找服务。读到一个函数的参数时，很难判断它会接触哪些资源。

建议由 FastAPI 的 lifespan 先取得进程互斥和数据目录锁。初始化数据库、HTTP 客户端、沙盒管理和模型容量。在 `DBOS.launch()` 前用一个注册函数绑定具名工作流、事务、步骤和带 [DBOSDurability](https://pydantic.dev/docs/ai/harness/dbos/) 的 Agent。启动后同步创建 DBOSClient，注册任务队列后再接流量。关闭时只由取得运行权的实例清理。所有入口都能重建时才清空 DBOS 注册表。

**删全局服务查找之前先移走互斥保护。** 当前[第二次启动](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/main.py#L123-L138)在 `bind` 抛错后仍进入 `manager.close()`。两个数据目录、同一进程的实测里，第二个应用没启动，第一个却无法再执行新工作。把锁放在会清理 DBOS 的 `try/finally` 之外，冲突者无权关闭已有实例。[复现与对照](runtime-architecture-experiments-20261221.md)

| 生命周期 | 保存的东西 | 禁止混入 |
| --- | --- | --- |
| 进程 | 已注册 Agent、数据库及 HTTP 客户端、并发名额、沙盒对象、临时预览 | 某个用户的默认路由、工具授权或对话 |
| Task | 助手版本、初始授权与输入、模型路由快照、预算策略、历史和文件起点、归属、结论 | 实时请求对象或进程句柄 |
| 一轮的可恢复输入 | `Claim`、冻结的指令和提示、上下文边界、内置能力选择、动态 MCP 描述、压缩的 Conversation | 密钥、连接、信号量、已装配的 Tool 实例 |
| 本次调用的 `RunDeps` | 本机服务引用和本轮输入，在进入 `Agent.run` 前组装 | DBOS 参数、步骤结果、会话正文。用拒绝序列化的探针检查 |
| 一轮交回的结果 | 压缩的本任务会话，外加最终文本或安全错误。待答请求从会话读取 | 重复的待答对象、继承自旧任务的整段历史、独立运行状态表 |

先用 [Pydantic AI 依赖注入](https://pydantic.dev/docs/ai/core-concepts/dependencies/) 表达 `RunDeps(app, turn)`。具体函数只接收它所需的部分。`Turn` 是按步骤保存的数据，`RunDeps` 只在进程里生效。避免把 `app` 直接放进 `Turn`。实验用的 `register` 仍然较长，正式代码应让内部函数只负责 DBOS 入口，输入组装、业务决定、会话读写继续用可单独测试的模块函数。

### agent.py 只保留框架装配和一次调用

| 现有代码 | 直接复用 | 平台还要负责 |
| --- | --- | --- |
| [build、resolve、run](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L250-L286) | 单个 Agent 固定逻辑模型名 `orchmesh:task`，用 `ResolveModelId` 与 `ctx.deps` 取路由。删除 `FunctionModel(unconfigured)` 和每轮拼接模型名 | 在[解析时](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L156-L164)检查固定别名和已受理的模型快照。端点变更时拒绝静默切换。需要不中断升级时保留仍获授权的原路由 |
| [prepare](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L74-L153) 和 [read_turn](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/durable.py#L39-L81) | 合成一次输入准备，由一个 DBOS step 调用。只把不可由相同代码重建的内容写入快照 | 数据库内读取授权和上下文，离开事务再访问远端。内置工具可按能力选择重建，外部描述和版本按本轮固定 |
| [InspectRequest](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L208-L247) 和 [stream](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/transcript.py#L223-L245) | 保留 Pydantic AI 的能力钩子与流事件。请求裁剪和展示分别交给上下文模块与投影模块 | 先限制持久输入，再按当次实际工具列表精算模型请求。完整历史保留。预览可以丢弃，不能用它判定任务是否在运行 |
| [actions 和续答](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L288-L336) | `AskUser` 解析问卷，工具用 `CallDeferred`，从原始待答批次 `build_results` | 将问题、等待或核实映射到站内待办，检查批次、权限、完整性。`build_results` 能挡住多余编号，平台仍要挡住缺答。未来审批走 `approvals` 单独通道 |

运行中的个性化用 `instructions`、`deps` 和预注册的动态入口。不要在每轮临时增加会改变工具或持久步骤的 Capability。[固定版本实测](runtime-architecture-harness-20261221.md)中，每次调用追加通用 Capability 和 StepPersistence 被拒，仅实现取指令的轻量能力可以运行。

### tools.py 拆到每件工具的归属模块

现在增加一个等待参数，要修改[手写声明](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/tools.py#L108-L134)、[通用校验和分派](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L167-L205)、[按名称再分派](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/tools.py#L431-L502)，最后还要让待办转换器重读模型原始参数。每处都可能对默认值有不同理解。

**本地工具直接用带类型的函数。** 启动时注册一个 `DynamicToolset`，每轮按授权组装 `FunctionToolset`。工具从 `ctx.deps` 取身份，参数只暴露模型可填写的内容。协作、作者、记忆、工作区和网页工具分别调用自己的业务函数。把 `definitions`、`object_schema`、本地通用 `**args` 转发、`COLLABORATION` 名单和总 `invoke` 分批删除。创建草稿、偏好写入和回执事务必须先有归属，再删外壳。

- 第一批改 `find_skill` 和 `wait_for_tasks`。[两件工具的实验](runtime-architecture-tools-20261221.md)保留了 DBOS 步骤。让等待工具把校验后的目标与默认模式放进 `CallDeferred.metadata`，恢复时无需再猜模型传参格式。
- 避免把所有工具直接挂成静态 `@agent.tool`。锁定版本的持久化包装会因工具集类型不同而变化。动态工具保留步骤记录，[静态工具重放](tool-effects-pydantic-20261221.md)可能再次进入函数。
- 类型校验仍需确定严格程度。用字段约束拒绝字符串页数和额外键。单个模型参数可能额外接受包裹格式。先处理重试消息回显、投影漏标和持久日志可见范围，再迁移带敏感参数的工具。
- MCP 的声明来自外部。`ToolSearch` 负责按需展示，`Tool.from_schema` 与外部参数校验留在 MCP 适配层。连接选择、撤权检查、操作号、回执和结果核实不能从模型能否看到工具推断。先保留顺序执行，独立 Task 可以并行。

### durable.py 只保留必须跨故障的顺序

| 阶段 | 留下的最小决定 | 可以删除或收拢 |
| --- | --- | --- |
| 领取 | 锁定工作树、核对写权限、按起点分支 | 直接在注册函数用 `@transaction`，去掉五个可变的全局函数别名 |
| 运行 | 一次定时子工作流。模型名额只覆盖本轮，放在 `finally` 释放 | `one_turn` 只管理预览生存期，可用局部上下文管理器与 `run_and_publish` 合并，保留直到提交的预览 |
| 返回 | 允许恢复时没有流事件，依靠任务本轮返回的会话重建预览 | `RunResult.output` 的待答分支、普通待办的 `payload.state`、`Next.state` 和跨轮字典合并。保留最终文字、历史游标、文件快照与 `join` 的候选结果 |
| 等待 | 读已提交的待办，未齐就 `recv_async`，醒后再核对。超时按业务期限判断 | `Next` 显式区分继续执行、仍需等待、结算前等待孩子。`join` 无需再跑模型 |
| 停止 | 先撤权，独立清理。确认本机不再执行，核实 VM 退出后才结算 | 删除 `cancel_workers`，直接调用 `DBOS.cancel_workflows_async`。本机退出事件可替代 `drained` 轮询，单进程条件和反例见[实验](runtime-architecture-dbos-20261221.md) |

`seal` 即使遇到失败也要能继续等待物理退出。`mark_failure` 在前一个事务回滚后，只能针对原开始、原写权或原待办处理失败。`NoLongerActive` 表示当前执行权失效，应安静退出。不要把它转成失败去覆盖已经取消或完成的任务。

## 哪些写入必须一起成功

按 [DBOS 事务与数据源](https://docs.dbos.dev/python/tutorials/transaction-tutorial)和[当前事务桥](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/dispatch.py)保留下列边界。用户请求用业务事务，工作流内用 DBOS 的数据源事务。模型请求、远端 MCP、等待和关机都放在数据库事务外。

| 触发 | 必须一起提交 | 重启时相信什么 |
| --- | --- | --- |
| [受理](../../apps/server/src/orchmesh/platform/admission.py#L195-L306)或[委派](../../apps/server/src/orchmesh/platform/coordination.py#L134-L241) | 新工作、输入、选中授权和入队记录。委派关系和查重在同一个受理决定中完成 | 已受理任务号和委派关系 |
| 首次领取 | [写权限](../../apps/server/src/orchmesh/platform/coordination.py#L27-L59)和[分支](../../apps/server/src/orchmesh/platform/history.py#L34-L51) | 已确定的账号、根、对话、代次和历史起点 |
| 本轮提问或等待 | 先封存文件并核实退出，再在同一连接上保存 Harness 历史、待答批次、可恢复的业务待办 | 会话记录模型协议和用量。待办记录谁可回答、何时到期和已经答了哪些 |
| 用户答复、子任务完成 | 记录决定或结果、更新相关待办，事务内通知。另一次恢复事务复查整批，更新写入代次 | [已提交的决定](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/pauses.py)，通知只用于唤醒 |
| 交付或转入收尾 | 会话增量与结论、文件可见性记录及等待通知一起提交。还有未完成的直属子任务时保存候选结论并等待 | [最终结算](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/lifecycle.py#L89-L163)才决定用户可见的正式成果 |
| 工具副作用 | 本地修改与回执同事务。远端先记操作意图，外部调用结束后另记证据 | [操作记录](../../apps/server/src/orchmesh/platform/operations.py#L116-L166)。无回执先核实。不能因重启、超时或用户知悉就自动重发 |
| 停止 | 根优先加锁，记录停止、撤销旧写权与独立清理入队。经过物理核实再单独结算 | 业务停止范围和[实际退出证据](../../apps/server/src/orchmesh/platform/sandboxes.py#L273-L316) |

[Harness ConversationStore](https://pydantic.dev/docs/ai/harness/conversation-store/) 已提供加载、分支、修订检查和保存。平台继续借用业务连接，向保存函数提交增量副本，避免外层回滚后对象的 revision 已经向前移动。DBOS 能复用已记录的步骤，无法替外部接收方证明某次写入有没有发生。上一轮发现的 [MCP 错误后重复写入](tool-effects-experiments-20261221.md)仍是独立问题，此次结构实验没有修复它。

## 和前面各项决策怎么合起来

| 已有研究 | 对运行时的要求 |
| --- | --- |
| [版本](agent-publication-20261221.md)与[创建](agent-authoring-20261221.md) | 默认助手、试跑和发布版本共用同一 Agent。发布指向已验证的版本。旧对话显式选择升级，当前任务不在恢复时改用新版本 |
| [协作](collaboration-model-20261221.md)、[共享归属](shared-work-ownership-20261221.md)、[发现](task-discovery-20261221.md) | 保留创建树、委派关系和等待条件。可按任务号申请复用，移除模型必填的 `work_key`。复用不改变取消归属，必要时由共同上级创建 |
| [上下文边界](context-sharing-20261221.md)与[资源授权](resource-grants-20261221.md) | 委派只给目标、必要事实和明确授权文件。子助手用自己的会话和工作区。执行前重查授权，冻结描述不能延长已撤销的权限 |
| [能力模块](assistant-capabilities-20261221.md)与[上下文](assistant-context-20261221.md) | 目录按需查询，工具和说明按组启用，偏好与证据有预算。暂缓内置知识库，后续通过 MCP 接入。实验保留旧工具用于等价对照 |
| [人工介入](human-interaction-20261221.md)与[工具副作用](tool-effects-20261221.md) | 提问、等待、风险审批和结果核实可共用待办通道，含义分别处理。发布确认走发布事务。一次审批只覆盖那次操作，停止不抹掉未决证据 |

## 建议实施顺序

1. **先修启动与停止。** 把进程互斥移到 lifespan，启动失败只能清理自己的资源。保留目录锁。取消改用 DBOS 原生调用。用竞争启动、重复启动、任务停止和真实 VM 退出作验收。
2. **把本轮输入、服务依赖和返回值分开。** 启动注册、固定模型别名、显式依赖、续答校验、取消跨轮的重复字段。让历史、待办和文件快照各自有唯一的写入点。跑故障接管、跨天继续、提交回滚和工作区继承。
3. **缩小重放数据。** 先复用会话压缩，再按同一执行版本从内置能力选择重建工具。把模型实际收到的工具声明纳入对照。动态 MCP 仍保存本轮描述。[这一组实验](runtime-architecture-experiments-20261221.md)的两类步骤输出合计减少约 67%，模型输入没有因此减少。
4. **从两个工具开始替换手写注册。** 先交付严格校验、等待元数据和错误脱敏，再按模块迁移其他本地工具。改造写工具前先处理未知结果和重复写入。最后移除中央工具目录与分派。
5. **重构后再决定是否优化轮询。** 单进程可用事件，跨进程需要可验证的执行归属和退出证明。首版保留单进程约束。暂缓自研调度层、外部协作协议和自动摘要。

执行版本与用户发布的助手版本分开。内部步骤序列、类型和工具定义发生变化时，按[执行版本切换规则](../development/task-runtime-v2.md#L85)安排新的 application version。没有兼容需求时可在无在途工作的新库验证，无需开发历史双读。实验全部从空库开始，没有让改版代码接管旧步骤，也没有改动现有数据库。
