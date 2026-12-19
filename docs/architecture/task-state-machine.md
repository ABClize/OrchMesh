# OrchMesh 的 Task 状态机

2026-12-18 · 重构设计基线 · 对照 OrchMesh `475e08f`、DBOS Python `3.3.0`、DSH `0.3.0-rc.3`。第 1 至 4 节规定目标行为。第 5、6 节区分当前代码、隔离实验与尚未验收的部分。

**OrchMesh 独占业务状态的写入权。DBOS 决定何时运行和恢复工作流。DSH 决定一轮智能体执行怎样结束、怎样续接会话。** 这三件事可能同时得到不同的结果。

例如用户要求生成报表，Agent 先问“按含税还是未税计算”。DSH 这一轮可以已经完成，DBOS 工作流仍在等消息，用户的 Task 正在等回答。用户及时回答，沿用原 Task。等候期满且没有有效回答，本次请求到期。用户随后发“按含税”，由新 Task 沿用原对话和 Session。

## 1. 一个任务，八种互斥状态

| `Task.state` | 对用户的含义 | 能做什么 |
| --- | --- | --- |
| `accepted` | 已受理 | 任务和 DBOS 入队已经同时提交，可首次启动或请求停止。可能还没有 Turn |
| `running` | 执行中 | 正在准备、运行或提交结果。经核权可发工具请求 |
| `waiting` | 等待中 | 按具体原因等回答、依赖或核实证据。不能继续派发新的模型工作或有副作用的工具 |
| `cancelling` | 正在停止 | 停止请求已提交，只允许取消、取证、封存和回收。失联时显示“停止待确认” |
| `succeeded` | 已完成 | 结果及必要成果已提交，允许独立同步和回收 |
| `failed` | 已失败 | 已证实本次工作无法继续，保留失败原因和可用材料 |
| `cancelled` | 已停止 | 已确认从未派发，或相关执行已经结束。已发生的外部操作未必撤销 |
| `expired` | 提问已超时 | 原请求已结束，关闭原问题入口。用户可发新消息，不解释为同意、拒绝或系统故障 |

前四种仍占用本次请求的位置，后四种是不可逆的终态。**占用、能执行、能回答是三个不同的判断。** `cancelling` 仍占位，不能执行。只有有效且未过期的用户问题可回答。终态不保证旧写者已经失去所有访问能力，下一任务还须通过 Session 和工作区交接检查。

```mermaid
stateDiagram-v2
    direction LR
    state "已受理 accepted" as accepted
    state "执行中 running" as running
    state "等待中 waiting" as waiting
    state "正在停止 cancelling" as cancelling
    state "已完成 succeeded" as succeeded
    state "失败 failed" as failed
    state "提问超时 expired" as expired
    state "已停止 cancelled" as cancelled
    [*] --> accepted: 受理提交
    accepted --> running: 获准启动
    running --> waiting: 持久登记等待
    waiting --> running: 继续条件满足
    running --> succeeded: 结果已提交
    waiting --> expired: 问题到期并封存
    accepted --> failed: 确定无法启动
    running --> failed: 确定失败
    waiting --> failed: 确定无法继续
    accepted --> cancelling: 请求停止
    running --> cancelling: 请求停止
    waiting --> cancelling: 请求停止
    cancelling --> cancelled: 确认执行已结束
```

### 为什么需要这八种

- 受理是平台对用户的承诺。DBOS 在接管时会重新入队，不能据此把已经运行过的任务显示成刚收到请求。
- 停止一旦被接受，就永久关闭本次任务的执行权。`cancelling` 是唯一事实，`cancel_requested_at` 仅用于审计和告警，不能另设一个可矛盾的布尔开关。
- 提问到期与运行超时不同。前者保留原有的产品约定，首版沿用 300 秒。后者需核对执行结果，确定失败才进入 `failed`。删除容易误读的 `waiting_message`。
- 恢复、重试、准备沙盒、正在保存均为进度。回收失败与 A2A 同步失败单独显示。它们不改写已经提交的业务结论。没有恢复证据时只能显示“正在核实”。

## 2. 完整转换表

以下列出首次受理及全部 12 条跨状态边。未列出的跨状态转换拒绝。重复事件返回原裁决，同状态可以更新等待明细、执行者或收尾证据，不能重做已经结算的操作。

| 原状态 | 目标状态 | 触发事件 | 必须满足的条件 |
| --- | --- | --- | --- |
| 无 | `accepted` | 用户请求或 A2A 委派 | 授权、请求去重、冻结版本与输入、核实上次交接。Task 与 DBOS 入队同一事务提交 |
| `accepted` | `running` | 工作流首次开始 | 当前执行者有效，任务仍允许启动。原始输入投递前还须提交 Session 身份和起点 |
| `running` | `waiting` | 登记等待 | 保存问题及截止时间、依赖集合与模式、或未决操作和原因。仅发起并行委派不触发等待 |
| `waiting` | `running` | 等待条件满足 | 匹配当前 Task 和等待身份，回答已受理或依赖条件满足或风险已核清。没有其他阻止继续的条件，执行者有效 |
| `running` | `succeeded` | 提交结果 | 有效工作已完成，无未决问题、必要依赖或未知副作用。Session 终点及必要文件、成果已核实，在同一业务事务提交引用 |
| `waiting` | `expired` | 用户问题到期 | 没有在期限内受理的答案，旧答题入口已关闭，已处理相关工作并封存。仅用户提问可走此边 |
| `accepted` | `failed` | 无法启动 | 已确认无法执行，例如冻结版本被紧急撤销。临时排队、重启和网络故障均不构成此条件 |
| `running` | `failed` | 不可继续的执行失败 | 已排除可重试中断、未知副作用与已有成功结果，记录失败原因，结束相关执行 |
| `waiting` | `failed` | 确认无法继续 | 核实后缺失必要材料或依赖明确不可满足，已完成失败收尾。子任务失败不会自动判父任务失败 |
| `accepted` | `cancelling` | 收到停止 | 原根任务身份与所有人匹配，拒绝首次派发 |
| `running` | `cancelling` | 收到停止 | 关闭派发、提交与新委派入口，保留在途操作记录 |
| `waiting` | `cancelling` | 收到停止 | 关闭答题和自动唤醒入口，保留需要核实的事实 |
| `cancelling` | `cancelled` | 确认停止 | 证明从未派发，或相关子任务、本地写者、远端执行已结束。已开始的 Session 完成封存，未开始的无须制造日志 |

### 等待必须说清楚在等什么

| 原因 | 平台持久保存 | 可以解除的证据 |
| --- | --- | --- |
| `user` | 等待编号、原生调用号、问题内容、受理截止时间 | 当前问题完整有效的回答已写入，或按原截止时间裁决过期 |
| `dependency` | 这次等待的编号、子任务集合、`any / all` 和范围 | 从业务表复查，指定集合任一或全部已终态。需要实际结果时另查交付是否可读 |
| `verification` | 关联操作或资源、最后已确认进度、缺少的证据 | 取回可信结果、确认未执行，或确认已无法继续。仅时间流逝不能解除 |

首版同时最多有一批待回答的问题，一批可含多个问题。允许多个依赖及核实条件并存。某一条件满足只结算对应记录。仍有阻塞条件时保持 `waiting`。核实风险优先，必要时仍可记录有效答案。对话等待的内容来自有效记录，不能简单清空所有问题。普通工具失败允许模型原地修复，不必每次切状态。

### 同时发生时谁赢

1. **已提交终态优先。** 成功先提交，后到的停止、旧错误或 A2A 故障不得覆盖。停止先提交，迟到完成只能提交核实证据。重复提交不得增加业务修订号。
2. **停止不可反转。** 即使用户答案已入库或 DBOS 再次唤醒，也必须先核对状态。停止按原根任务 ID 处理，不能只传对话 ID，防止迟到请求误停下一项工作。未派发任务可以快速走完两步，入口仍按相同规则检查。
3. **副作用未知时暂停。** 进程失联、缺回执、工具超时都不能直接推导成功或失败。保留操作身份，禁止换一个调用号盲目重试。即使确认进程退出，也不能声称外部操作没有生效。
4. **答案和到期同锁裁决。** 锁住本次 Task 和等待记录后，以数据库当前时钟校验原截止时间。以锁内写入的受理时间为准，严格早于截止且事务提交成功才受理。回答先被受理，超时路径读取该答案。等于或晚于截止时拒绝新答案，即使计时器还没唤醒。相同答案重交只返回原受理结果，内容冲突拒绝。
5. **父子任务各自结算。** 显式等待满足后父级可以继续，但最终成功前重新核对尚在运行的直属子任务和必须等待的依赖。父级失败、取消或到期时，先处理仍归它管理的活动子任务。依赖关系不授予取消其他分支的权限。

## 3. 哪些交给 DBOS 和 DSH

| 责任 | 直接使用 | 平台要做的最少工作 |
| --- | --- | --- |
| 受理与执行 | [DBOS 事务入队](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L508-L543)、队列领取、[启动恢复](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_recovery.py#L14-L46) | 校验 owner、冻结任务、去重、设置稳定 `workflow_id = task_id`。保证服务被拉起，执行器身份和应用版本匹配 |
| 步骤重放 | [DBOS 读取步骤结果与异常](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_core.py#L2305-L2356) | 原工作流遇到未提交的整段执行仍可重进。每个实际派发或提交入口都重新检查状态、权限与代次，工具记录按原调用去重 |
| 长时间等待 | [DBOS.recv_async](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_dbos.py#L1788-L1811)、[wait_first_async](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_dbos.py#L1582-L1613)、工作流结果和持久计时 | 决定等谁、截止时间和接受哪条回答。唤醒后重查业务条件。将等待放在工作流层，禁止在 Worker 工具回调里直接调用工作流专用的 `recv_async` |
| 取消 | [DBOS 取消工作流](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_sys_db.py#L1203-L1246)、[可抢占异步步骤](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_core.py#L2142-L2202)、[DSH 取消当前活动](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/core/agent/src/runtime-types.ts#L198-L221) | 在动作前提交 `cancelling`，按业务根任务枚举 A2A 委派，阻止续跑，核实本地与远端退出。已取消的工作流不能是唯一收尾入口 |
| 模型执行与恢复 | DSH Agent Loop、inbox、[原生 Session 恢复](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/core/agent-loop/src/index.ts#L554-L612)、[未闭合轮次修复](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/session/session-data-persisted/src/index.ts#L73-L120) | 绑定原 Session 和区间，区分新输入和原任务恢复，确认单写者。冷读合成事件不能当成物理封存终点 |
| 判断本轮做了什么 | [DSH.foldConsumedWork](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/core/agent/src/consumed-work.ts#L71-L132)、[问题投影](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/interaction/user-questions/src/projection.ts#L222-L296)、[正式答复接口](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/interaction/user-questions/src/index.ts#L198-L242) | 仅使用本 Task 的原生区间和对应调用号，结合业务依赖、未决操作和成果决定是否完成 |
| 文件、沙盒、协议 | DSH 提供历史，DBOS 提供执行时机，A2A 官方存储管理协议状态 | 核实文件归属、发布和退出证据。A2A 同步、清理可单独重试，不能反写业务终态 |

### DBOS 只报告工作流事实

[DBOS 的七种状态](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_sys_db.py#L128-L156)没有业务提问状态。禁止用数据库触发器把 DBOS 状态直接复制到 Task。

| DBOS 状态 | 对 Task 的处理 |
| --- | --- |
| `ENQUEUED / DELAYED` | 初次受理可以仍是 `accepted`。恢复时重新入队不修改原业务状态 |
| `PENDING` | 可能还没进入执行段、正在跑模型、正在等待，甚至已经完成业务提交。不能据此覆盖任何 Task 状态 |
| `SUCCESS` | 只证明工作流正常返回。读取 Task 终态。若正常推进的 Task 意外仍未结束，检查缺失的提交，禁止补写成功 |
| `ERROR / MAX_RECOVERY_ATTEMPTS_EXCEEDED` | 保留已提交结论。非终态先核对原结果、未决副作用和执行者，仍有疑点则阻塞并告警，不能无条件新建工作流。未启动的 `accepted` 保留受理事实直到查清 |
| `CANCELLED` | 有停止记录时继续收尾。没有停止请求时按异常中断核实，禁止把它伪装成用户已停止 |

当前 [run_session](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L56-L65) 只对 `ChildProcessError` 配置最多三次尝试。步骤异常重试和进程崩溃后接管是两条路径。DBOS 对[执行器、应用和版本](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_sys_db.py#L2622-L2644)进行筛选，保留本机单实例保护。不逐条复制 DBOS 步骤，也不另建恢复队列。

### DSH 只报告本轮执行事实

[AgentStatus](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/core/agent/src/runtime-types.ts#L130-L136)只有 `idle / running`。[whenIdle](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/core/agent/src/runtime-types.ts#L215-L221)无法证明某个输入已得到处理。对照 [TurnEndReason](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/core/session/src/types.ts#L188-L233)，由 Node Worker 一次性解释原生记录，再把结构化证据交给 Python。

| DSH 信号 | 目标处理 |
| --- | --- |
| `completed` | 检查有效工作、`droppedUnrun`、待处理 inbox、待答问题、子任务和未决工具。仍有问题时是等待，全部满足后才有资格提交成功 |
| `blocked` | [进入步骤前被拒绝](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/core/agent-loop/src/agent.ts#L330-L346)，不等于等待用户。已确定且不可继续时按失败收尾 |
| `error / max-tokens` | 本轮失败或达到输出上限。沿用首版失败策略，记录具体原因。先核实外部操作，不因服务重启自动再发模型请求 |
| `aborted` | 区分用户、父级、钩子和销毁等来源。只有平台已有停止请求且实际执行结束才确认取消。其他中止先核实原因 |
| `interrupted` | 上一轮在崩溃后补闭合。优先检查有效问题和工具回执，再决定恢复原工作或等待。不能据此判失败 |
| `forked` | 分支种子中的历史边界，不是当前 Task 的结论 |
| 没有有效结束记录、丢弃了未运行输入或未知扩展值 | 用原输入 ID 与 inbox 对账。缺少证据时暂停核实，不默认成功，不无条件发送“继续” |

[DSH 自带的未决工具修复](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/core/session/src/repair.ts#L21-L36)会区分已记录开始和未记录开始。模型看到的修复提示不构成外部结果证明，平台仍负责阻止未知操作重发。

## 4. 重构后只保留一条等待路径

### 提问

```mermaid
sequenceDiagram
    participant W as DBOS 原工作流
    participant D as DSH Worker
    participant P as 平台与 PostgreSQL
    participant U as 用户
    W->>D: 运行原 Task 的一段
    D->>D: 原生问题 pending，结束当前 Turn 并 flush
    D-->>W: 问题身份和 Session 区间，Worker 退出
    W->>P: 登记 waiting 和原截止时间
    P-->>U: 展示可回答的问题
    W->>W: 持久等待，释放模型与 Worker
    U->>P: 提交本批回答
    P->>P: 同一事务写答案和 DBOS 消息
    P-->>W: 唤醒原工作流
    W->>P: 重查当前等待、答案与停止状态
    alt 当前回答有效
        W->>D: 恢复同一 Session，调用原生 answer
    else 通知过期或不匹配
        W->>W: 保留原截止时间，继续等待
    else 期限已到且无有效答案
        W->>P: 封存为 expired，不再唤醒模型
    end
```

1. 使用[官方定时提问](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/interaction/tool-ask-user/src/timed.ts#L196-L210)，将前台短等待与产品期限分开。原型前台只等 1 秒，收到 `pending` 时调用 [exec.concludeTurn()](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/core/tools/src/contracts.ts#L358-L366)，DSH [据此结束本轮](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/core/agent-loop/src/agent.ts#L569-L583)。用户的 300 秒从平台第一次成功登记可回答的问题开始，按稳定调用身份去重，重启不延长。前台等待时长仍可调整。
2. 在持久登记之前不开放答题入口。前台 `pending` 只表示转交等待。平台到期单独裁决，直接发出界面提示，禁止为等待或超时提醒反复调用模型。下一 Task 按自己的原生区间筛选问题，不复活前一项的问题。
3. 问题、答案和 DBOS 唤醒共用同一数据库。提交答案时使用 [send_in_transaction](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_client.py#L655-L684)，消息只带 Task、等待编号和调用号。采用按等待编号区分的 topic，已有答案先读取。即使收到旧通知，也要在启动 Worker 前过滤，再按原生当前问题号复查。答复已进入 DSH inbox 或历史时复用已有结果。
4. 保留一次答题一批的验证和去重。超时与回答按第 2 节同锁裁决。定时问题、重复通知和进程崩溃不能使答案再次消费。只在连续两批、即时回答、超时、提交后崩溃、取消竞争通过后删除原轮询。

### 委派、恢复和取消

- **子任务。** 平台授权并防止等待环。独立委派继续并行。显式等待和父任务完成前的兜底等待共用同一组等待规则。每次新登记分配独立的 `wait_id`，同一调用重放则复用原编号。DBOS 获得任一或全部工作流完成的信号后，重新读取业务终态。未满足条件不得删除等待关系，也不能对已结束的工作流忙等。长期等待交回工作流层，保留持久通知和定时复查。[独立实验](../research/durable-agent-patterns-20261218.md#L47-L71)已验证 DSH 可按等待编号续接，通过只读工具取结果。真实 A2A 联合验收仍待完成。
- **重启。** 保留业务状态。DBOS 恢复到需要执行的步骤。先读终态与停止意图，再核实旧执行者、权限、未决操作、原 Session 区间和有效等待。原等待没有满足时，禁止仅为恢复反复启动模型。已有原始输入不重投，已有发布不重做。新的外部请求前重新检查当前授权，不能相信上次 DBOS 检查点缓存的“允许”。
- **取消。** 改为按根任务 ID 的幂等命令。先在数据库里将相关非终态任务原子改为 `cancelling` 并关闭新委派，再取消各自工作流和本地、远端执行。确认前返回正在停止。启动与 DBOS 定时核对入口负责补收尾，无权自行启动 Agent。无需 Cube 的任务无需等虚拟机。停止失败保留证据并告警，明细见[资源回收方案](task-recovery-and-sandbox-state.md)。

## 5. 当前实现要删什么、留什么

| 当前位置 | 当前行为 | 重构决定 |
| --- | --- | --- |
| [Task 表](../../apps/server/src/orchmesh/storage.py#L202-L254)、[受理](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L508-L543) | 默认 `queued`，与 DBOS 入队同事务，owner 和 request ID 唯一 | 保留事务和身份约束。受理提交为 `accepted`，删除跟随队列状态变化的设想 |
| [执行段起点](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L610-L659) | 除已停止外都先写 `running`，随后才恢复依赖 | 删除无条件赋值。重进入口先按原状态决定是等待、继续、只收尾还是直接返回 |
| [Worker 结果](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-session.mjs#L316-L360)、[Python 二次判断](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L995-L1040) | 两处分别解释原生结束原因，对 `blocked` 的枚举不一致 | Node 只提交一次结构化判定和原始证据。Python 校验消息、所有权、业务条件，不再维护第二张 DSH 原因表。未知值禁止默认完成 |
| [输入确认](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L948-L968)、[会话持续化](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-session.mjs#L72-L103)、[退出后封存](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L572-L608) | 起点落库后才允许输入，Worker 退出后再读物理日志 | 保留。Task 记录同一 Session 的 `[start_seq,end_seq)`，不能拿只读视图中合成的事件长度封存 |
| [在线提问轮询](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1080-L1114)、[回答入口](../../apps/server/src/orchmesh/main.py#L602-L659)、[工作流等待](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L164-L189) | 在线每 0.2 秒读答案，离线从共用 topic 收消息。答案和通知分两次提交 | 只保留一种持久等待。消费当前等待编号，答案和通知同事务。删掉按任务无条件转发旧通知和一次清空全部问题 |
| [提问策略](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-questions.mjs#L76-L109)、[恢复入口](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-session.mjs#L260-L315) | 当前将原生 `pending` 计入产品超时。旧通知可能跳过继续等待的分支 | 将前台结束与产品到期分开。只在回答与当前问题匹配时继续，过期不再请求模型生成等待提示 |
| [依赖收集](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L342-L367)、[恢复](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L516-L551) | `any / all` 通过工作流等待，另有 TaskWait 边。恢复时可能把多组等待合到一个模式 | 保留归属、整批校验与防环。按等待编号保留每组模式，结算时复查业务状态，不能按工作流完成直接移除依赖 |
| [停止接口](../../apps/server/src/orchmesh/main.py#L547-L553)、[停止逻辑](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1116-L1155) | 按对话选活动任务，先写 `stopped` 再取消工作流 | 改为 `POST /api/tasks/{root_task_id}/cancel`，锁定授权根任务，首次接受返回 202 和 `cancelling`。重复请求返回当前状态，已终态时原样返回 |
| [publish 和 mark_failed](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L68-L174) | 已提交成功后同步失败仍可能改成失败。未识别阶段可能落入 waiting | 删除笼统的失败覆盖。先提交最终结果，A2A 同步与清理各自重试。没有具体等待条件的未知阶段不能假装在等用户 |
| [会话快照](../../apps/server/src/orchmesh/main.py#L462-L504)、[观察面板](../../apps/server/src/orchmesh/platform/observation.py#L329-L341)、[聊天订阅](../../apps/web/src/features/chat/Chat.tsx#L94-L168) | 快照把所有活动折成 running，面板结合内存状态推断原因 | 返回原始业务状态、等待明细、进度和可执行动作。订阅覆盖四种非终态，停止中禁用新发送和答题，断开浏览器不取消 |
| [A2A 投影](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L163-L220) | `waiting` 与 `waiting_message` 都投为 INPUT_REQUIRED | 仅待用户回答投 INPUT_REQUIRED。运行、内部等待和取消中保留 WORKING。成功、失败、已取消分别投 COMPLETED、FAILED、CANCELED。提问过期建议投 FAILED 并带 `question_expired` 原因，避免承诺原任务可答。属于平台映射选择，需用锁定 SDK 回归 |

### 模块与事务

- 业务模块只暴露受理、开始执行、登记等待、核实后继续、请求停止、确认停止、提交结果和裁决到期等操作。所有写入走同一转换函数。不要提供任意 `set_status`。删除跨模块复制的 [ACTIVE / SETTLED](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L45-L46) 和 [TERMINAL](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/task_workspace.py#L18)。
- 存储保留 Task 身份、版本、Session 区间、业务状态、修订号、当前控制者代次和终结原因。等待记录按 `task_id + wait_id` 标识，问题关联原生调用号，答案按原等待去重。执行记录与实例绑定独立。可以给同一 owner 和对话的非终态主任务增加部分唯一索引，子任务不参与。只检查终态不足以证明下次可以写入原会话。
- 变更时按固定顺序锁定相关对话、根任务、按 ID 排序的关联任务、等待和操作。核对 owner、原状态、控制者代次与预期修订号。长时间 I/O 在锁外执行，回来重新核对。条件冲突读取最新裁决，不无条件重试。终态、结束时间、冻结的会话范围、成果引用、关闭等待和待同步标记同事务提交。文件先独立封存，数据库只提交引用。
- 不为旧枚举做双写或长期兼容。开发环境可用新库、新工作流版本直接验证。正式切换前停止旧版本接单，核清旧执行者和外部资源。不能用新步骤顺序重放旧 DBOS 记录。清空业务表不会终止外部命令，也不会自动重置 DBOS、A2A、Session 或文件绑定。

## 6. 源码核对和实验

本机锁定版本与上游固定提交按 Git blob 对比。DSH 的 agent、agent-loop、session、session-data-persisted、session-query、user-questions、tool-ask-user 和 tools 包共 61 个 TypeScript 文件，DBOS 包根目录 36 个 Python 文件。仅比较所列源码范围。下列实验独立于重构后的八状态实现。

### DBOS 与现有业务状态

[工作流探针](../../.scratch/cube-sdk-execution/probes/task_state_observations.py)使用真实 PostgreSQL 16.10、DBOS、Engine.start、execute_task、publish 和 mark_failed。测试替换了 Engine.run，除问答交接外均为脚本化的执行段。异常用例故意抛错以验证 ERROR。

| 输入或观察时点 | 现有 Task.status | 实测 DBOS | 目标解释 |
| --- | --- | --- | --- |
| 执行段返回完成 | completed | SUCCESS | 正常提交后为 succeeded |
| 执行段返回业务失败 | failed | SUCCESS | 工作流成功记录了业务失败 |
| 执行段返回提问到期 | waiting_message | SUCCESS | 原任务 expired |
| 执行段抛出确定异常 | failed | ERROR | 本例确认失败，其他异常需要核实 |
| 业务成功提交后，首次 A2A 同步抛错 | completed → failed | ERROR | 应保留 succeeded，仅重试同步 |
| 等待问题答案 | waiting | PENDING | 原任务仍有效 |
| 仅调用 DBOS 取消，绕过业务停止入口 | waiting | CANCELLED | 业务状态没有被 DBOS 自动修正 |

同步故障用例用替身替换 `protocol.project`，通过独立数据库连接观察已提交的状态。第一次读到 `completed` 后抛出连接错误，工作流把异常交给 `mark_failed`，第二次读到 `failed`。这条路径运行了真实 DBOS 工作流。它说明必须把业务提交和对外同步的错误处理分开。此处没有测试真实 A2A 网络故障。

### 原生问答能否交给 DBOS 等待

[问答交接原型](../../.scratch/cube-sdk-execution/probes/question_handoff.py)在测试夹具临时副本中使用官方 DSH、真实 JSONL 和确定性模型。第一个 Node 进程提出问题，前台短等待结束后主动结束 Turn，返回 `reason=completed` 和 `phase=question`，只发起一次测试模型调用。进程退出后，DBOS 等待。用 `send_in_transaction` 故意回滚，答案和通知行数均为 0。重新提交后均为 1。另一个进程恢复同一 Session，调用原生 answer，再调用一次测试模型。最终历史只有一份原输入和一份正式答复。原型暂不使用生产的 300 秒到期逻辑，也没有验证 HTTP 入口、整机故障和真实服务商。

### 旧回答会不会误唤醒

两个独立实验定位同一条路径，未在生产系统发送消息。DBOS 探针往已有等待发出不同调用号的通知，原工作流将它交给执行段。另用[中断恢复探针](../../.scratch/cube-sdk-execution/probes/question_after_restart.py)在独立临时 Session 中打断正在提问的真实 DSH 进程，比较恢复输入。结果如下。

| 恢复输入 | 测试模型调用次数 | 当前问题 |
| --- | --- | --- |
| 没收到答案 | 0 | 继续等待 |
| 旧问题的答案 | 1 | 未被当作正式答复，但出现一次多余的 `orchmesh-continuation` |
| 在测试入口排除旧号 | 0 | 继续等待 |
| 当前问题的合法答案 | 1 | 原生问题结算，原任务完成 |

复现命令在仓库根目录执行。Docker 仅用于测试 PostgreSQL。没有运行真实 Cube、在线模型或浏览器。

```sh
PYTHONDONTWRITEBYTECODE=1 apps/server/.venv/bin/python .scratch/cube-sdk-execution/probes/task_state_observations.py
PYTHONDONTWRITEBYTECODE=1 apps/server/.venv/bin/python .scratch/cube-sdk-execution/probes/question_after_restart.py
```

**实施验收顺序**　先把 12 条边和拒绝路径做成正式回归。随后替换两条问答等待路径，覆盖连续问题、重复回答、截止竞争、故障后接管和停止优先。再测父子依赖、终态与 A2A 同步分离、停止后真实退出。现有七组测试通过 84 项，不等于上述新状态机已通过运行验收。
