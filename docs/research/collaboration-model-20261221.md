# 多智能体协作应该保留哪些关系

2026-12-21 · [上篇，Task 的职责](task-workflow-agent-run-20261221.md) · [现行 V2](../architecture/agent-platform-v2.md) · [实验与复现](collaboration-experiments-20261221.md) · [T3 Code 和 Orca](collaboration-peer-systems-20261221.md)

**建议只保存三种协作关系，分别记录谁创建了工作、谁委派了工作、谁在等待什么。** 创建树决定谁负责收尾。委派记录决定谁有资格领取。等待决定何时可以继续。复用在委派时处理，领取记在调用方名下，停止沿创建树传播。这五件事只需要三种业务记录，沿用现有 Task、Delegation、PendingAction 即可。

站内委派继续交给平台管理。DBOS 负责可靠启动、等待、重放和中止执行，Pydantic AI 与 Harness 负责每轮运行、工具请求和会话。**最有价值的精简，是让助手一次说清“等到这份结果出来就交给我”。** 用户仍能单独查看进度。

本文是新设计建议。以下标为“原型”的行为只在隔离副本验证过。

## 一份报价单，两个助手共用库存结果

用户要一份报价单。主助手 R 请采购助手 A 查进货价，请核价助手 B 算总价。两者都需要库存助手 C 核对库存。C 需要用户先回答所在城市。

```mermaid
flowchart TD
    R["R 主助手"] -->|创建| A["A 采购"]
    R -->|创建| B["B 核价"]
    A -->|首次委派并创建| C["C 查库存"]
    B -.->|复用已有工作| C
    C -->|提问| Q["等待用户选城市"]
```

| 发生的事 | 应当看到的结果 | 依据 |
| --- | --- | --- |
| 两个助手同时委派同一份库存核对 | 只启动一个 C，A 和 B 各有自己的调用记录 | 同根工作键、相同请求和各自的输入授权 |
| B 只在列表看见 C | 可查状态。未获委派关系时不能读结果或转交文件 | 同一协作范围内可观察，不等于拥有材料 |
| B 等 C，用户还没答题 | A、B、C 都能持久等待。服务重启后用户只需回答 C 的原题 | 各自的等待批次与原工具调用号 |
| A 已领到库存表，B 还没有领取 | A 可使用已授权成果，B 仍要自己领 | 读取权跟随调用方，不能共用一个全局“已读” |
| 用户停止 B | 只停止 B 和它创建的活动子树，C 继续 | 复用不会转移创建关系 |
| 用户停止 A，C 尚未完成 | 现行策略同时停止 C。B 仍可继续，并收到 C 已停止的结局 | 创建树决定范围，等待关系只接收结果 |
| C 先交付，用户再停止 A | C 已提交的结果不回滚，B 仍可领取 | 先提交的终局受到保护 |

需求来自[已确认的自主协作和同根复用范围](../product/agent-platform-discovery.md#L53-L73)、[中断与恢复场景](../product/agent-platform-discovery.md#L110-L119)。同一发布版本可以同时为多项工作服务。共享限于同一用户、对话和根任务。用户历史、子助手的完整上下文和授权凭据都不随领取开放。早期文档中的 A2A 接入已由 V2 站内调用取代。

## 从空库设计，保留三种事实

| 保存在哪里 | 最少需要回答的问题 | 可以省什么 |
| --- | --- | --- |
| [Task 与冻结输入](../../apps/server/src/orchmesh/storage.py#L234-L388) | 谁是唯一创建方，属于哪次协作，做什么，用哪版，能否再写，交付了什么 | 创建边由 `parent_id` 得到。根任务本身就是本次协作的起点。不再建父子边表、团队表或另一套运行状态 |
| [Delegation](../../apps/server/src/orchmesh/storage.py#L390-L400) | 谁通过哪次调用获得了哪个目标，是新建还是复用，何时首次领取成功结果 | 同一次委派兼作回执与领取依据。复用不复制目标，不单设订阅、已读和结果副本表 |
| [PendingAction](../../apps/server/src/orchmesh/storage.py#L403-L438) | 哪个暂停批次缺哪项结果，等谁，等任一或全部，条件何时满足，当时各目标是什么状态 | 现有问答、等待、结果核实和收尾共用待办。等待图可在锁内临时构造，无须额外持久化一份图 |

`task_operation`、文件授权和沙盒绑定仍分别处理外部影响、材料和资源安全。上表只计算协作关系。一个 Task 对应一项可独立停止和交付的工作，不为查状态、发通知、工具调用或恢复再建业务任务。

**为什么还需要委派记录？** A 和 B 各自调用一次指向 C，加上 A 对同一目标的再次调用，共有三条记录、两个调用方、一个执行目标。只存 `C.parent_id` 会漏掉 B。只保留 `(调用方, 目标)` 又丢失某次调用重放应返回的原始回执。[当前领取逻辑](../../apps/server/src/orchmesh/platform/coordination.py#L251-L289)优先复用已领取的记录。建议查询接口按调用方与目标汇总，底层继续按调用留痕。

## 委派时分别判断重放、复用与重做

| 情况 | 处理方式 |
| --- | --- |
| 同一次工具调用在故障后重放 | 用原操作号找回原回执，连同首次返回的 `reused` 一起返回。对同一调用改目标要报冲突 |
| 不同调用请求同一工作 | 同根、同工作键，核对智能体、任务内容、材料、版本约束和重做来源。允许复用时只登记关系，重新检查调用方自己的输入权限 |
| 工作已经成功 | 可直接申请复用并领取已发布结果。同一结果可多次读取，首次领取时间不反复改写 |
| 已失败、停止或过期 | 原工作键仍指向原结局。要重做需新键和 `retry_of`，先检查重做权限及未确认的外部操作。现行仅允许原创建方重做自己已失败、停止或过期的直属工作 |
| 文字相似、授权不同，或新提交包含补充要求 | 不自动合并，也不修改运行中的任务指令。先判断原结果能否复用，剩余需求另派。运行中自由追加消息留待有明确产品场景再做 |

[工具入口](../../apps/server/src/orchmesh/platform/agent.py#L167-L196)已根据执行代次、模型步骤和原工具调用号产生操作号。[受理逻辑](../../apps/server/src/orchmesh/platform/coordination.py#L134-L239)在同一事务先锁对话和根任务，先查原调用与已有目标，再决定是否占用新名额。新任务、输入、调用关系、DBOS 入队同提交。锁外执行模型、MCP 和沙盒工作。

### 当前复用有两个容易忽视的限制

1. **实际采用的版本相同也可能冲突。** 实测首次用默认版本，第二次显式指定第一次实际选中的版本，返回 409。[现有比较](../../apps/server/src/orchmesh/platform/admission.py#L79-L85)看原请求整体。建议保留原始请求用于重放核对。新调用申请复用时，显式版本与目标的冻结版本比。未指定版本表示接受原工作绑定的版本，回执必须展示实际版本。若明确要求最新版本，重新核验发布状态，新建不同工作键。版本和授权是两次检查。
2. **工作键需要协商。** 只改变任务标点会冲突。相同文字换新键又可产生第二项工作。[现有列表](../../apps/server/src/orchmesh/platform/coordination.py#L121-L131)只公开名称、工作键、版本、归属和状态。分支看不到他人的完整提示词，难以保证逐字复述。建议主助手为已知公共工作直接委派一次，向分支提供可使用的成果。分支自主去重时使用约定的工作键和任务描述。不要为了复用开放私有提示词。以后如确需凭目标号直接加入，先定义哪个调用方能加入以及需要哪些材料授权，单凭编号无法证明资格。

## 等待和领取，可以合并哪一步

建议保留五个模型工具，各自回答一个问题。工具数量不变，常见的单项委派少一次来回。

| 工具 | 模型想知道什么 | 建议行为 |
| --- | --- | --- |
| `discover_agents` | 可以找谁做 | 查最新已发布目录。已有目录时无需每轮刷新 |
| `list_agent_tasks` | 大家已经在做什么 | 查看本根的工作概况。补充“由我创建”“我有领取资格”“我已领取”，不返回他人正文 |
| `start_agent_task` | 谁来完成这份工作 | 受理后立即返回任务号、实际版本和新建或复用。独立工作先一起发出 |
| `get_task_result` | 我需要这项工作的结果 | **原型**。先查领取资格，已结束就返回。未结束则把该调用转为持久等待，满足后重新验权并按原调用号返回结果。无需先调用 `wait_for_tasks` |
| `wait_for_tasks` | 哪些工作已经结束 | 保留 `any/all` 与纯状态快照。可以等有权观察但无权领取的工作。不得自动授予文件访问权 |

例如“请先找三家报价，我要收到第一家就开始比较”适合 `any`。若三份报告都要读，可以同一轮发出三次 `get_task_result`。本轮所有待办都要满足才会续跑。把 `any` 和 `all` 放进同一轮只能得到两张不同时间的快照，不能让模型在第一张形成时就先跑。

[现有实现](../../apps/server/src/orchmesh/platform/tools.py#L431-L466)中，读取活动目标只返回状态。原型让已授权读取在目标未完成时产生 [Pydantic AI 延迟工具请求](https://pydantic.dev/docs/ai/tools-toolsets/deferred-tools/)，沿用 `PendingAction(kind="wait")`，无需新增等待类型。真正续跑时用[原领取逻辑](../../apps/server/src/orchmesh/platform/coordination.py#L251-L289)在同一事务核对调用方、成功成果和首次领取记录。如果此时调用方已停止，不再授权。授权代表可访问，不保证模型已读完或采纳成果。

### 等待不能只看图里有没有环

假设 A 等 B 或 D 任一结束，B 等 A，D 无需等待别人。可能的结束顺序是 **D → A → B**。当前 [wait_graph](../../apps/server/src/orchmesh/platform/pauses.py#L63-L136) 把 A 的两个候选都视为必须先完成的依赖，导致判成死锁。反过来，如果 D 也要等 A，就真的没有出口。

建议保留 `any`，用一次小范围计算代替逐项把所有边交给拓扑排序。

1. 在根任务锁内先验证整个调用的目标集合。冻结已满足的等待，范围不合法则给该调用返回错误。
2. 暂时假设正在申请等待的 X 不能先结束。从已有终局开始，反复找出所有在此条件下仍然有办法结束的任务。每个任务必须满足其所有未决等待，单组按 `any` 或 `all` 计算，还必须等自己创建的活动子任务结束。
3. 当集合不再增长，就能逐个判断 X 提出的新等待。`any` 至少有一个可能先结束的对象，`all` 则需要全部在集合内。某项不成立时只拒绝这次调用，保留同轮其他合法待办。
4. 这只判断**有没有可能**，真正唤醒仍等数据库里**确实发生**的结局。用户没有回答、服务超时、VM 尚未退出仍各走原规则。

该推理要求原状态结构上可解，新等待都来自 X，暂不引入未来的新依赖。把外部答复看作可能到达。已撤权任务忽略旧的显式等待，仍要等其子树退出。建议把工具文案中的“不能等待自己或祖先”明确成独立参数校验。当前代码和实验算法都不能替代这条产品选择，不能把含自身的 `any` 一概解释为死锁。

## 停止谁，留下什么

后续[共享任务所有权专题](shared-work-ownership-20261221.md)对照了三种创建顺序，也验证了主助手提前委派的代价和临时改挂父任务的风险。

**建议保留单一创建方负责收尾，公共工作尽量由根任务创建。** 创建关系是稳定事实，其他分支是否在等待会不断变化。用户点停止前应能看到受影响的工作与仍在等待的调用方。

| 设计 | 停止先创建 C 的 A 时 | 代价 |
| --- | --- | --- |
| 维持创建树，公共工作由 R 提前创建 | A 创建的活动 C 随 A 停。R 创建的 C 在停止 A 时保留 | 规则可预测。两个分支自主竞争时，受理顺序仍会决定创建方，界面要显示影响 |
| 复用后自动改挂根任务 | C 留下 | 用户停止分支后仍可能继续耗费预算和执行外部操作，原分支的收尾关系被改写 |
| 最后一个使用者离开才停止 | 取决于是否还有使用者 | 必须区分订阅、临时等待、已读和退出，处理跨分支存活、授权撤销和孤立任务。当前需求不足以支持该成本 |

若 R 知道是公共材料，可先创建并领取 C，再通过 `input_ids` 显式交给 A 和 B，代价是两者要晚些拿到文件。只知道编号的分支可以观察进度，仍不能直接读。若 A、B 必须先并行开工，可按共同约定的委派内容申请复用。不要自动把所有分支都变成材料读者。

### 停止分三步

1. [登记停止](../../apps/server/src/orchmesh/platform/lifecycle.py#L52-L88)。先锁根和目标，沿创建树枚举尚未结束的分支，记录停止请求、撤销写权、入队清理，在同一事务完成。按创建树传播，不沿等待或复用关系传播。
2. [取消和清理](../../apps/server/src/orchmesh/platform/durable.py#L273-L292)。DBOS 取消这些任务的执行工作流和技术子工作流，逐项从叶到根等待本机运行结束、核对 VM 退出。无法证实则保留占用并继续清理。
3. [发布终局](../../apps/server/src/orchmesh/platform/lifecycle.py#L90-L168)。子树和资源均收完才结算 `cancelled`，同事务冻结等待者的快照并通知。正常结束有未完成的直属工作时保存候选结论并等收尾。失败或提问过期会先请求停止仍活动的直属子树。子任务失败不替主任务决定最终结论。

### 优先修复的缺口

**取消成功不证明外部操作没有发生。** 实验在 C 调用本地 MCP 服务后、保存回执前杀掉应用。恢复后停止 A，C 的核实待办关闭，远端调用只发生一次，重复委派被拦住。但 B 领取 C 时只见 `cancelled`、空错误和空文件，看不见那次未核实的操作。

建议把“有未确认的外部影响”作为结局旁的独立提示，从[操作记录](../../apps/server/src/orchmesh/platform/operations.py#L66-L114)推导，覆盖无回执和已知悉但仍未知两种情况。让有权的用户和调用方看到风险及“不自动重发”提示。禁止把原始参数、凭据或其他分支的私有内容写入状态摘要。保留迟到回执的证据，不能复活旧写者或改写已发布结局。若上游不能核实，明确保留未知。本轮只验证问题，尚未改线上行为。

## 源码核对与取舍

| 实现 | 可直接复用 | 需要平台保留或说明的边界 |
| --- | --- | --- |
| Pydantic AI 2.83.0 | [延迟结果配对](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_deferred.py#L112-L183)、动态工具、每轮模型与工具执行、DBOS 步骤记录 | 模型发出的多个调用各有 ID。收到部分结果时 `build_results` 允许缺项，需结合 `remaining` 和平台整批待办核对 |
| Harness 0.83.0 | [AskUser、会话分支和历史存储](harness-task-evidence-20261221.md)。仅需本轮返回文本的助手可考虑 [SubAgents](https://pydantic.dev/docs/ai/harness/subagents/) | 真实 DBOS 对照中后台委派转为前台，[官方测试也明确检查](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/tests/harness/sub_agents/test_dbos.py#L190-L228)。下一轮即使带相同会话号和历史，[新建管理器](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_capability.py#L849-L868)也查不到上轮任务。不同调用号会[另建任务](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L631-L641)，并[传递父级依赖](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L2122-L2138)。直接复用平台的父级 `Turn` 会混淆独立授权 |
| DBOS 3.9.0 | [事务入队](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_client.py#L807-L833)、[事务批量通知](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_client.py#L1376-L1406)、[按主题持久等待](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_dbos.py#L2600-L2638)、取消及重放 | 事务入队[不接受冲突时返回已有对象的选项](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_client.py#L722-L745)，队列去重号[完成后会清空](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_sys_db.py#L1855-L1864)。`wait_first` [查到任一个已结束工作流就返回](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_sys_db.py#L3534-L3585)，多个已结束时没有按完成时间排序，也无权给文件授权。递归取消查的是 [DBOS 父工作流号](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_sys_db.py#L7844-L7855) |
| T3 Code | 借鉴[按父线程校验委派](https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L2163-L2214)、[读取终态时确认送达](https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L2397-L2421)的交互 | [提问或审批也可能让等待返回](https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L716-L721)。OrchMesh 将提问单独展示，任务等待以交付结局为准。确认送达不代替文件授权 |
| Orca | 借鉴[任务、派工、工作者及回报分开记录](https://orca.dev/docs/cli/orchestration)和按创建关系停止 | [依赖全部成功才就绪](https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/orchestration/db/tasks/task-store.ts#L215-L240)，[工作者停止后任务可阻塞](https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/orchestration/db/dispatch-context/task-dispatch-reconciliation.ts#L32-L57)。我们的失败、停止、过期也能触发等待，无需增加一套终端派工状态 |

**为什么不用框架的子工作流直接委派？** Pydantic AI 可以把工具设成 DBOS 子工作流，但实际[仍等待子调用返回](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L764-L788)。[当前平台](../../apps/server/src/orchmesh/platform/durable.py#L146-L183)在整个 Run 期间持有模型名额。如果父助手拿着唯一名额等待另一个也要取得名额的助手，后者就无法开工。平台目前独立派发、交出待办后释放名额，单名额即能完成四任务协作。技术上的子工作流仍用于隔离各轮重放。

## 哪些可以合并或砍掉

| 建议 | 具体变化 | 证据状态 |
| --- | --- | --- |
| 合并单项目标的等待和领取 | 已委派的目标直接 `get_task_result`，状态查询维持只读。批量比较仍用 `wait_for_tasks` | 已在副本通过双重接管和多项领取。脚本链路少一次模型请求 |
| 替换等待查环 | 保留 `any/all` 的原始条件，临时计算哪些任务可以先结束，去掉扁平查环。持久 `join` 仍保存候选结局 | 穷举与隔离验收通过，尚需明确自指、祖先参数规则 |
| 去掉重复的表示 | 模型侧状态里的 `id` 和 `task_id` [都来自同一值](../../apps/server/src/orchmesh/platform/coordination.py#L121-L131)，新契约选一个。`pause` 的公共状态可只保留一份 | 源码候选。需同步调用者和展示测试 |
| 不增加另一套委派和恢复 | 保留现有动态工具入口和 DBOS 工作流。暂不引入第二个子任务管理器、轮询结果的常驻服务、用户可见的 Dispatch 表或按等待人数动态转移创建权 | 现有规则已有对应执行路径 |
| 暂缓压缩调用主键 | 工具入口的摘要已含 `turn_id`，但[委派记录](../../apps/server/src/orchmesh/storage.py#L390-L400)仍用它追溯来源。只有统一所有入口的稳定操作号并保留可追溯性后，再评估移出复合主键 | 未做删列试验 |

### 建议实施顺序

1. **先让停止可解释。** 给用户显示停止将波及哪些任务。对有资格的领取方增加外部操作未知提示。验证迟到回执、重复停止和旧工作者不能恢复写权。
2. **统一领取路径。** 采用单项等待并领取。保留先派发、后领取，确保不会把并行任务意外串行化。补充文件读取与转授权、收尾中取消、混合待办过期测试，更新提示词和界面。
3. **改等待判断。** 在锁内替换查环逻辑，先验证两种登记顺序、所有出口关闭、任一失败、强制停止和跨根拒绝。不要把“结构上有可能结束”显示为已完成。
4. **统一复用判定。** 对照冻结版本和已授权输入，区分原调用重放和新调用复用。保留显式重做、未知结果拦截与调用记录。最后用真实模型复测发现已有工作、工作键选择、并行派发与按需领取。

上述四步都是建议。测试使用本地模型替身，尚未测真实模型的选择质量和实际费用。方法、观察值和复现脚本见[实验记录](collaboration-experiments-20261221.md)。
