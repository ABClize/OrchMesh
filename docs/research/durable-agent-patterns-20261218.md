# 多智能体持久执行选型与 OrchMesh 的重构边界

2026-12-18 · 技术调研与隔离实验 · 以本地 `475e08f`、[DSH 0.3.0-rc.3](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/package.json)、[DBOS Python 3.3.0、A2A 1.2.3](../../apps/server/pyproject.toml) 为基线。DBOS 3.8.0 仅用于独立对照。以下建议面向单机接管、对话持续、子任务按次创建、按 Task 隔离沙盒的首版。无旧库兼容要求。

**沿用现有运行时时，保留 DSH 和 DBOS，重写 OrchMesh 的任务执行与等待逻辑。** 已验证的路径需要修改的上游源码为零。若允许替换执行层，后续[纯 Python 原型](pydantic-ai-runtime-20261218.md)已验证独立子任务提问、恢复、跨任务历史与 MCP 回执复用，建议优先验证该路线。两者均保留平台的任务归属、交付条件、控制权限和外部操作记录。不另造 Agent 循环或恢复队列。

例如主助手派甲查价格、乙查库存。先拿到一份就可以写初稿，定稿要等两份。乙等待用户补充地区时平台重启。恢复后要知道甲的成果在哪里，乙在等哪道问题，主助手当前在写初稿还是可以定稿。如果乙已把采购请求发给外部系统却没有收到回执，还必须防止重复下单。这里有四类证据，任何一种都无法代表其余三种。

| 要回答的问题 | 唯一依据 | 不需要自己实现的能力 |
| --- | --- | --- |
| 用户交给谁、什么算交付、是否被停止 | OrchMesh 的 [Task 与等待记录](../architecture/task-state-machine.md#L57-L93) | 不在业务表复制工作流的每次排队和重试 |
| 重启后从哪次等待或哪一步继续 | [DBOS 记录的工作流、消息与步骤](https://docs.dbos.dev/python/tutorials/workflow-tutorial) | 不维护第二份可运行队列和定时器 |
| 模型已经看过什么、调用了什么 | [DSH 的原生 Session、inbox 与轮次](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-session.mjs#L72-L103) | 不从渲染后的聊天记录重建推理过程 |
| 采购请求是否生效、旧环境能否写、文件能否交付 | [操作回执、执行者与文件版本](../architecture/task-recovery-and-sandbox-state.md#L119-L158) | 能用外部系统的幂等键和查询接口就复用。证据不足时暂停核实 |

## 1. 有多大改动

| 层次 | 本次判断 | 需要动的地方 |
| --- | --- | --- |
| DSH 上游 | 暂无改内核的需要 | [官方工具注册与调用](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-worker.mjs#L156-L183)、[结束本轮](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/core/tools/src/contracts.ts#L358-L366)、恢复 Session、继续输入足以跑通下面的样例 |
| DBOS 上游 | 暂无改调度器的需要，样例在现有版本成立 | 复用[事务入队、事务发送](https://docs.dbos.dev/python/reference/client)、[消息](https://docs.dbos.dev/python/tutorials/workflow-communication)和[等待首个完成](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_dbos.py#L1582-L1613)。改变这些 API 的调用位置 |
| OrchMesh 的 Node 接入 | 局部重写 | [提问策略](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-questions.mjs)、[委派等待工具](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-worker.mjs#L158-L183)、[续接标识](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-session.mjs#L302-L306)。另行替换 SSH 工具装配，见[六工具分析](dsh-six-tools-cube-sdk-20261218.md) |
| OrchMesh 的 Python 执行层 | 主要重构量 | [Engine](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py)、[协作等待](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L342-L367)、[回答入口](../../apps/server/src/orchmesh/main.py#L602-L659)。分离受理、执行一段、等待、提交、收尾。调整业务表和接口，A2A 官方存储继续管协议 |
| 自研全部运行时 | 不建议 | 即使清空旧库，仍要重新解决已完成步骤重用、等待重启、并行分支对应、历史兼容、模型上下文、工具恢复。下面的实验显示现有库已经覆盖关键机制 |

**只用 DSH 是否可行。** [锁定版原生子代理](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/docs/subsystems/subagent.zh.md#L142-L157)支持本地子会话冷恢复、管理执行与消息。若仅需单个助手内部临时分工，可以用它。当前[公开智能体委派](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L90-L115)需要独立权限、冻结发布版本、A2A 身份、可查询任务和独立资源。再为同一份工作创建一棵 DSH 子代理树，会增加两个调度入口。首版保留公开委派这一条路径。

**只用 DBOS 是否可行。** DBOS 可以运行自己写的模型循环，或集成别的 Agent 框架。它没有现成的 DSH 历史解释器。项目现有 [DSH 组合](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-worker.mjs#L109-L155)还使用了原生工具、检查点、Skill、MCP、上下文压缩与提问。替换时这些都要重验。仅把 DBOS 换到 Node 进程也要重新解决 Python 业务受理和 Node 工作流之间的事务与授权交接。

## 2. 两个工作流实验与一个 DSH 实验

### 2.1 业务子任务能否交给 DBOS 自动取消

当前调用是 [A2A Executor](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L90-L115) 调 [Engine.admit](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L508-L543)，业务表写入 `root_id / parent_id`，同事务调用 `DBOSClient.enqueue_in_transaction`。DBOS 3.3.0 为这种[独立入队](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_enqueue_options.py#L191-L209)写入的工作流父 ID 为空。其[递归取消](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_sys_db.py#L1203-L1246)按 [DBOS 父 ID 查子级](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_sys_db.py#L5406-L5426)。

[对照实验](../../.scratch/cube-sdk-execution/probes/dbos_delegation.py)在临时 PostgreSQL 16.10 里运行真实 DBOS。建立两对工作流，同时取消两个父级，均设置 `cancel_children=True`。两版结果相同。

| 子级创建方式 | DBOS 记录父级 | 父工作流 | 子工作流 |
| --- | --- | --- | --- |
| 在父工作流内 `start_workflow_async` | 有 | CANCELLED | CANCELLED |
| 业务表登记父 ID，同事务经 Client 入队 | 无 | CANCELLED | PENDING，重启后仍在等待 |

该实验模拟入队方式，没有经过 HTTP 或 A2A。当前 [stop](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1116-L1155) 已逐项取消，不能据此声称已有停止接口漏停。**不要把它简化为只取消根工作流**。建议按 owner 和根任务锁定业务树，关闭新委派后批量取消其工作流，另查本地和 Cube 实际退出。依赖某个任务也不意味着拥有它的取消权。

如果改用原生子工作流，可以交出级联取消。代价是要重写委派受理，保证业务登记和子工作流创建之间的崩溃可补偿，并处理[按工作键复用同一任务](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L375-L425)时的归属。首版保留同库原子受理，禁止手填 DBOS 内部父 ID。

### 2.2 等待写在哪一层会改变恢复结果

当前 [run_session](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L56-L65) 是一个 DBOS step。执行段中 [Worker 回调](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L916-L934) 通过 [tools.invoke](../../apps/server/src/orchmesh/platform/tools.py#L362-L381) 进入 [collect](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L342-L367)。此时能等到结果，但在 step 内部调用的 `wait_first_async` 没有自己的恢复记录。DBOS [只在工作流上下文记录这个调用](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_sys_db.py#L4786-L4811)。[recv_async](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_dbos.py#L1788-L1811) 的约束更强，必须由工作流调用。

同一[实验](../../.scratch/cube-sdk-execution/probes/dbos_delegation.py#L47-L73)设置两个父工作流等待相同的甲乙。甲完成，两边各写一行测试记录，乙仍等待。确认拆开的一边已经提交写入步骤的结果后，强制终止测试进程。同一执行器和应用版本重启，再让乙完成。

| 写法 | 崩溃前父工作流中可见的关键记录 | 恢复后测试表累计写入 | 父工作流 |
| --- | --- | --- | --- |
| 等甲或乙、写一行、等乙，全包在一个 step | 整个 step 尚未提交 | 2 次 | SUCCESS |
| 工作流等甲或乙，写一行作为独立 step，再由工作流等乙 | 已有 `DBOS.waitFirst` 和写入步骤的结果 | 1 次 | SUCCESS |

**把长等待移出 DSH 执行段，单独保存需要复用的结果。** 该实验刻意没有给测试写入去重。它不说明现有模型一定会重复下单，也不证明拆小步骤就能保证外部操作只发生一次。若写入生效后、步骤结果提交前中断，仍须靠幂等键、同库事务或对账处理。[DBOS 并发执行边界](https://docs.dbos.dev/explanations/concurrent-executions)

### 2.3 同一对子任务，先等任一完成，再等全部完成

[DSH 实验](../../.scratch/cube-sdk-execution/probes/dsh_delegation.py)使用官方 Agent Loop、JSONL、项目的 [Session 驱动](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-session.mjs#L208-L354)及确定性测试模型。每组四个独立 Node 进程依次打开同一 Session。用测试工具代替真正的依赖服务。前两次 `wait_for_tasks` 调用返回“已登记”，调用 `exec.concludeTurn()` 结束本轮。达到条件时，用新的续接消息通知模型，再由只读工具取结果。旧工具调用不被篡改。

| 续接消息如何去重 | 首次登记 | 甲完成后 | 乙也完成后 | 重发第二次通知 |
| --- | --- | --- | --- | --- |
| 沿用当前任务 ID 加子任务集合摘要 | 登记等待任一 | 登记等待全部 | 续接被去重，未读取结果 | 无调用 |
| 临时改成任务 ID 加本次等待 ID | 登记等待任一 | 登记等待全部 | 读取一次结果并完成 | 无调用 |

当前 [dependencyKey](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-session.mjs#L162-L165) 只看排序后的 ID，两次都是甲、乙。实验仅在临时副本改变[续接键](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-session.mjs#L302-L306)，其余条件一致。两组测试模型调用次数分别为 `1 / 1 / 0 / 0` 和 `1 / 1 / 2 / 0`，最后一组的 2 次分别请求读取和生成最终回答。每组原始输入仅一份。**这个问题发生在尝试把两次等待都交回工作流的新接法下。** 现有在线工具通常直接阻塞等结果，不能从此例推断线上每次都漏答。

因此由平台首次登记时生成稳定的 `wait_id`。同一调用重放返回原编号，重新等待同一批也使用新编号。工作流通知和 DSH 续接都携带该编号，唤醒前重查条件。保留提问专用的 [DSH 原生回答路径](../architecture/task-state-machine.md#L139-L169)。等待依赖的通知只带身份与状态，实际成果需经授权读取。

## 3. 其他方案可以替代哪一层

下列方案仅查阅官方文档、源码和上游测试。没有做跨框架基准测试。对比重点是故障恢复的最小单位、子任务能否独立等待、替换后谁负责旧执行者和外部结果。

| 候选 | 承担的工作 | 对 OrchMesh 的取舍 |
| --- | --- | --- |
| 现有 DSH + DBOS | DSH 管一段原生执行，DBOS 管任务与段间等待 | 保留。先解决第 2 节验证的接入问题 |
| Pydantic AI + DBOS | 更深入地把 Python 模型请求和工具操作交给 DBOS | 准备整体改用 Python Agent 时优先原型。现阶段不同时运行两套 Agent Loop |
| LangGraph | 用持久图节点、子图和中断承载流程 | 若产品要求用户显式编辑工作图、分支回放，再验证替换。把整段 DSH 塞进单个节点仍保留内部恢复问题 |
| Temporal + DSH 或 OpenAI Agents SDK | 独立服务调度，子工作流与消息控制，或直接集成特定 Agent SDK | 对跨节点运维有硬要求时，先比较替换 DBOS 一层，保留 DSH 作为对照 |
| Restate | 以会话键串行处理，持久调用与回调 | 对话成为跨语言、长期寻址的服务时再评估。当前借鉴独立回调 ID |
| 全部自研 | 控制所有保存和重放规则 | 目前没有足以支撑这项成本的产品缺口 |

### LangGraph 如何保住甲的结果、接上乙的回答

用 [`Send`](https://docs.langchain.com/oss/python/langgraph/graph-api#send) 按运行时清单分派，父图配置数据库检查点，子图默认每次调用独立、沿用父图的保存机制。若要让同一子图跨轮保留记忆，需避免并行写入同一命名空间。[子图持久化](https://docs.langchain.com/oss/python/langgraph/use-subgraphs)

同一轮并行执行时，各节点完成就分别记录输出。即使乙失败，恢复时也能复用甲已落库的结果。[检查点机制](https://docs.langchain.com/oss/python/langgraph/checkpointers)与[恢复源码](https://github.com/langchain-ai/langgraph/blob/4748a0f968a89d49985f1a5fdada93897e687afe/libs/langgraph/langgraph/pregel/_loop.py#L699-L706)

乙调用 `interrupt()` 后，应用以相同 `thread_id` 和 `Command(resume=...)` 恢复。多个分支同时提问时按中断 ID 匹配回答。若父节点以函数方式调用子图，父调用节点和子图中断节点都会从头执行，派单、写文件等操作须防重。[中断与重放规则](https://docs.langchain.com/oss/python/langgraph/interrupts)

### Pydantic AI + DBOS 能否直接接手委派

当主助手与子助手都配置 `DBOSDurability` 时，[DynamicWorkflow](https://pydantic.dev/docs/ai/harness/dynamic-workflow/#running-under-other-durable-engines) 为并发调用各开一个工作流。[上游测试](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/tests/harness/dynamic_workflow/test_dbos.py#L84-L116)模拟先派的分支后完成，随后进程中断，检查恢复时没有重复调用模型和工具。另一条[异步工具委派路径](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L747-L794)按父工作流、运行 ID、步骤、工具调用 ID、执行次数生成子 ID，恢复时再核对历史位置，防止并行顺序变化导致甲乙拿错结果。

模型请求与 MCP 调用自动记为步骤，自定义函数工具的外部操作要显式包装并防重。等待应放在工作流层，每次提问生成独立键，再用 `recv_async` 收答。[集成约束](https://pydantic.dev/docs/ai/capabilities/durable_execution/dbos/)与[等待源码](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_external_events.py#L63-L98)

**乙能否独立提问是关键差异。** [SubAgents](https://pydantic.dev/docs/ai/harness/subagents/#task-control) 支持运行时创建代理，但其持久化任务控制模式下，子任务不能提问、收消息或单独续跑，[DBOS 上请求后台运行也会转为前台](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/docs/harness/subagents.md#L397-L404)。显式把委派工具设为[子工作流](https://pydantic.dev/docs/ai/harness/subagents/#delegates-as-child-workflows)又无法同时启用动态创建或任务控制。

此外，[v2.82.0 的依赖声明](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pyproject.toml#L193-L195)要求 DBOS ≥ 3.4.0，[本项目](../../apps/server/pyproject.toml)锁定 3.3.0。建议先在[现有执行流程](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py)验证每次委派和提问都有稳定标识、恢复能逐项匹配，再考虑换框架。无论选哪套，[平台](../architecture/agent-platform-v1.md)都要负责业务任务与 A2A 的映射、沙盒隔离和文件授权。

### Temporal 与 OpenAI Agents SDK

[官方集成](https://docs.temporal.io/develop/python/integrations/openai-agents)将 Agent 决策、交接放进 Workflow，模型请求变成 Activity。有外部 I/O 的自定义工具要显式用 Activity 或 Nexus。另一种接法是独立[子工作流](https://docs.temporal.io/child-workflows)，父级关闭时可选择终止、请求取消或保留子级。等待用户输入可以用 [Signal 或 Update](https://docs.temporal.io/develop/python/workflows/message-passing)。

这两种接法的区别对我们很重要。模型把工作交给另一位 Agent，并不自动产生具有独立生命周期的业务 Task。保留 Node DSH 时，可以把一段原生执行放进 Activity。Temporal 只掌握这一段的输入输出，内部 Session 仍由 DSH 恢复。普通远程 Activity 要通过[心跳接收取消](https://docs.temporal.io/develop/python/workflows/cancellation)，[MCP 副作用仍要求幂等](https://docs.temporal.io/develop/python/integrations/mcp)。换用 Temporal 还要部署或接入服务，重新处理 PostgreSQL 业务提交与远程启动之间的失败窗口。后两项是针对[当前同库受理](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L508-L543)的迁移判断。

### Restate

[Virtual Object](https://docs.restate.dev/ai/patterns/sessions) 以会话 ID 为键，同键一次执行一个写处理器。可以让[主助手动态计划和委派](https://docs.restate.dev/ai/patterns/workflow-orchestrator)，以[独立回调 ID](https://docs.restate.dev/ai/patterns/human-in-the-loop)等待外部答复，或把[远端 Agent](https://docs.restate.dev/ai/patterns/remote-agents)作为独立服务。值得借鉴的是按主对话控制并发、按独立任务并行、按等待编号唤醒。即使会话处理器串行，已经派给 Cube 的命令仍需单独证明结束。把所有子任务放进同一个串行处理器，还要防范父级占着位置等子级的死锁。

### 是否只要升级 DBOS

[3.8.0 引入 Durable Objects](https://github.com/dbos-inc/dbos-transact-py/releases/tag/3.8.0)。对象的键值放在 PostgreSQL，方法可作为持久工作流运行。[官方并发说明](https://docs.dbos.dev/python/tutorials/durable-objects)明确同一对象默认可并发调用，若需串行还要按对象 ID 分区并设并发为 1。它可以表达长期会话，但不能自动保护 DSH 日志或旧 VM 的写权限。不建议再复制一份对话历史到对象中。

上面两组 DBOS 实验在 3.3.0 和独立环境的 3.8.0 结果一致。[新版事务入队构造](https://github.com/dbos-inc/dbos-transact-py/blob/3.8.0/dbos/_enqueue_options.py#L232-L244)仍把父关系留空。可以单独评估库升级，不要求先升级才能重构。没有做现有业务数据库的版本迁移或全部兼容性验收。

## 4. 推荐的最小实现

```mermaid
flowchart TD
    A[按用户意图或 A2A 请求受理] -->|同一事务| B[写 Task 并入队]
    B --> C[DBOS 运行原 Task 工作流]
    C --> D[核权并让 DSH 执行一段]
    D -->|完成或确定失败| E[核实并提交业务结果]
    D -->|问题或依赖已登记| F[退出 Worker 并释放执行槽]
    D -->|外部操作结果未知| G[保留操作号 等待核实]
    F --> H[DBOS 持久等待]
    G --> H
    H -->|新消息或计时到期| I[重查当前等待与停止状态]
    I -->|尚未满足| H
    I -->|满足且允许继续| D
    I -->|到期或确定无法继续| E
    E --> J[独立同步与清理]
```

停止可在任一非终态被受理，详见[转换表](../architecture/task-state-machine.md#L57-L76)。图中省略停止路径。每次等待都要有独立编号，已提前完成的依赖先读业务记录。等待结束再开短事务复查，防止丢通知、旧通知和提前醒来。不要让业务判断依赖 DBOS 重放返回的旧授权。即使两个入口同时收到消息，也只允许同一执行者写入 Session。

1. **先拆执行段与等待。** 受理方式保持不变。根任务和每个独立子任务各一个工作流。执行段只返回这次出现的事实，禁止把长等待放回工具回调。对用户问题、子任务、外部回执复用等待记录的身份和复查规则，分别走对应的原生接口。DBOS 工作流按已保存的结果决定下一步。业务工作流之外的定时核实只补证据、通知和收尾。
2. **保留一处业务裁决。** [八状态表](../architecture/task-state-machine.md)只描述业务，编排调用现成库。状态改变和待同步标记同事务提交，后续协议同步出错不推翻交付。按根 Task 停止，提交 `cancelling` 后关闭入口，确认实际退出才提交 `cancelled`。
3. **把实际结果和任务通知分开。** 每个子任务独立交付并保留结果引用，父级唤醒只重新查证。已结算工具复用回执。未知操作不换调用号重试。执行者切换前校验原 Session、挂载、操作和保存点。只有这部分需要接入 [Cube 的退出与存储证据](../architecture/task-recovery-and-sandbox-state.md)。

[上一版调研](durable-execution-options.md)选择 DBOS 的单机、PostgreSQL 同库受理前提仍成立。若目标变成多节点自动接管，先把 [DBOS Conductor 和稳定执行器恢复](https://docs.dbos.dev/production/workflow-recovery)与 Temporal 放到同一个故障场景里测试。若目标变成每次模型请求都必须有编排层的独立检查点，则单独比较 Pydantic AI 与保留 DSH 的接法。两种需求可独立评估。

## 5. 复现与下一步验收

在仓库根目录运行。PostgreSQL 使用[临时容器](../../scripts/acceptance/platform_recovery.py#L33-L75)。每次数据库测试启动新的库，仅终止测试自己创建的进程。3.8.0 通过 uv 临时环境运行。DSH 测试不运行在线模型。两个脚本分别验证机制，未串成一次端到端运行。

```sh
PYTHONDONTWRITEBYTECODE=1 apps/server/.venv/bin/python .scratch/cube-sdk-execution/probes/dbos_delegation.py
PYTHONDONTWRITEBYTECODE=1 uv run --no-project --isolated --python apps/server/.venv/bin/python --no-build --with "dbos==3.8.0" --with httpx --with pydantic-settings --with "psycopg[binary]" --with sqlalchemy python .scratch/cube-sdk-execution/probes/dbos_delegation.py
PYTHONDONTWRITEBYTECODE=1 apps/server/.venv/bin/python .scratch/cube-sdk-execution/probes/dsh_delegation.py
```

**下一步先做一条完整回归。** 用真实 A2A 入口创建两个子任务，甲已交付、乙在提问。父级先等任一再等全部。令服务在等待登记后、回答提交后、子任务提交后但通知前分别崩溃，另测停止与最后一份回答同时到达。核对甲只提交一次、乙只消费一次回答、父级只采纳正确批次、等待时无 DSH Worker 占用、退出未确认时不交出写权限。然后再接真实 Cube 与实际模型做验收。当前没有改动生产实现、依赖锁或业务数据。
