# T3 Code 与 Orca 怎样管理一次委派

2026-12-21 · [OrchMesh V2](../architecture/agent-platform-v2.md#创建等待领取是三种关系) · [T3 Code](https://t3.codes/) [`c18d2ab`](https://github.com/pingdotgg/t3code/tree/c18d2abb1fe3241e29e8f509ab5b574b04f752ff) · [Orca](https://orca.dev/) [`a959b7b`](https://github.com/stablyai/orca/tree/a959b7bba0f7e923c8c22d4228ad947fde4796f1)

**建议简化调用方式，保留创建、等待与领取各自的规则。** 两个项目都允许智能体派工。T3 Code 最值得借鉴的是让发起者用一个编号跟踪工作。Orca 分开记录谁派了工作、开工前有哪些依赖，以及哪次派工有权回报结果。

本次用 `gh` 读取固定提交的源码归档，核对 T3 Code 的 MCP 委派和 Orca 的受监督工作者。下文是静态核对，未运行客户端或上游测试。Orca 的[官方文档][o-entry]将这组命令列为实验能力，本文不判断安装版本的默认开关。

## 怎样看出程序真的在派工

| 场景 | T3 Code | Orca |
| --- | --- | --- |
| 人同时开几项工作 | 用户选多个模型可为同一提示开多个线程和工作目录。普通线程也能共用目录。[侧栏操作][t-ui] | 用户能看多个工作区。单向发消息无需 Run 或 Task，也能单独启动智能体。[入口说明][o-entry] |
| 智能体交办工作 | `create_threads` 开顶层线程。`delegate_task` 记录父线程、父轮次和子任务，返回任务编号。由模型提供方自行创建的子智能体另有处理路径。[顶层线程][t-create]、[委派处理][t-delegate]、[两类子智能体][t-children] | Run 提供范围与收件箱，Task 描述工作，Dispatch 标识一次派工。`worker-start` 可选择当前目录或新 Git worktree。[操作说明][o-flow]、[派工记录][o-schema] |

工作目录决定改动落在哪里。单看界面有几个窗口、Git 有几个分支，都无法推断谁在等结果或谁可以停止谁。

## T3 Code 如何把结果送回发起线程

- **等一项工作。** 调用方可立即返回或等子任务。等待先记事件序号、再读现状、再从该序号接收事件。子任务提问或请求审批也能结束本次等待。未拿到终态便退出等待时，服务尝试改为完成后唤醒父线程。[等待实现][t-watch]、[返回条件][t-condition]、[唤醒策略][t-wake]
- **读结果。** `task_status` 只查发起线程自己的委派。读取终态会确认结果已送达。子线程一轮结束，若仍有下级工作，可显示 `waiting_for_children`。[归属校验][t-owner]、[收尾判断][t-join]、[状态查询入口][t-status]、[终态确认][t-ack]
- **停止和重试。** `task_cancel` 会请求停止子线程及其下级，活动任务可以先返回 `cancel_requested`。同一请求可按命令号查回执，命令号包含请求命名空间、操作和请求键。这里处理的是发起方重试，未见另一个线程凭相同工作内容加入原任务。[停止][t-stop]、[返回值][t-requested]、[命令号][t-key]、[回执查找][t-retry]
- **重启。** 应用委派的记录留给子线程结算。原提供方的实时回调无法继续执行，满足条件的问题可改用新消息回答，其他未恢复请求可能过期。[恢复筛选][t-recover]、[请求处理][t-expire]

## Orca 如何区分任务和一次派工

- **依赖。** Task 分开保存父任务和依赖列表。多项工作可以引用同一个前置任务。自动从 `pending` 转为 `ready` 要求全部依赖均为 `completed`，其中一项失败便不满足这个条件。进入就绪状态后还需派工。[创建校验][o-create]、[就绪条件][o-ready]、[启动检查][o-claim]
- **回报和收件。** 工作者发 `worker_done`，服务核对 Task 与 Dispatch，识别重复结算和冲突尝试。回报送给仍活跃的创建者，否则送到 Run 收件箱。收件时还会核对接收方的代次。完成检查并发现缺陷也能报成功，协调者仍要看结论。[结算][o-report]、[收件人][o-route]、[收件确认][o-ack]、[完成含义][o-done]
- **取消。** 停止沿 `creator_dispatch_id` 递归处理助手。用户要求保持开启的助手及其下级可保留。若最后一次活动派工停止，原本执行中的 Task 可转为 `blocked`。所以不能用工作者已停来推断任务已取消。[创建关系][o-lineage]、[递归与例外][o-stop]、[派工停止][o-stopped]、[任务状态][o-blocked]
- **复用和恢复。** 后续派工可继续用终端，失败重试可沿用工作区。对满足条件的本机终端会话，可先持久登记一次恢复机会，再重新绑定终端并重投未确认消息。这些路径未显示多个调用者按工作键共享一次计算、再独立取得文件权限。[后续派工][o-done]、[恢复资格][o-resume]、[重新投递][o-redeliver]

## 对 OrchMesh 最有用的反例

采购助手 A 创建查价任务 C，核价助手 B 用相同工作键和等价输入复用 C。[当前委派逻辑][m-delegate]只需创建一个 C，并为 A 和 B [分别记下委派][m-assignment]。如果只存 A 创建了 C 这个事实，以下三种情况就无法同时处理。

| 问题 | 应保持的行为 |
| --- | --- |
| B 退出，C 要停吗 | 停 B 不牵连 C，停 A 会停止仍活跃的 C。[停止范围][m-stop] |
| B 同时等价格和库存，先收到查价失败怎么办 | `any` 可以立即返回，并保存当时库存的状态。套用 Orca 的前置任务全部成功规则，会错过这个时刻。[等待结算][m-wait] |
| A 已领取报价文件，B 只看过完成状态，能直接用吗 | B 还要自己领取。只在 C 上记一个全局“已读”，会丢失是哪位调用者领过的事实。[领取校验][m-collect]、[只读输入][m-input] |

**可先试的简化**是给单项委派提供“等到结束并取回结果”的便捷用法，内部沿用[已有的等待和领取校验][m-tools]。多项并行仍可先等任一项结束，再选择要领取的结果。普通状态查询保持只读，避免刷新进度就改变文件权限。沿用现有调度器和业务表即可。

[t-ui]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/docs/user/thread-sidebar.md#L3-L29
[t-children]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/docs/user/subagents.md#L3-L19
[t-create]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/toolkits/orchestrator/tools.ts#L231-L240
[t-delegate]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L3496-L3557
[t-watch]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L2584-L2635
[t-condition]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L716-L721
[t-wake]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L2451-L2494
[t-owner]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L2163-L2214
[t-join]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L2233-L2261
[t-status]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L3560-L3566
[t-ack]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L2397-L2421
[t-stop]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L3634-L3656
[t-requested]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L3744-L3782
[t-key]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L929-L945
[t-retry]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L3368-L3396
[t-recover]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/orchestration-v2/ProviderRuntimeRecoveryService.ts#L301-L332
[t-expire]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/orchestration-v2/ProviderRuntimeRecoveryService.ts#L692-L719
[o-entry]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/docs/site/content/docs/cli/orchestration.mdx#L8-L24
[o-flow]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/docs/site/content/docs/cli/orchestration.mdx#L30-L62
[o-done]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/docs/site/content/docs/cli/orchestration.mdx#L68-L96
[o-schema]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/orchestration/db/schema/create-graph-tables-sql.ts#L152-L200
[o-create]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/orchestration/db/tasks/task-store.ts#L32-L72
[o-ready]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/orchestration/db/tasks/task-store.ts#L215-L240
[o-claim]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/orchestration/db/tasks/task-start-claim.ts#L80-L115
[o-report]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/orchestration/db/dispatch-context/worker-report-settlement.ts#L75-L153
[o-route]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/orchestration/workers/reports/dispatch-report-mailbox.ts#L39-L46
[o-ack]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/orchestration/db/messages/mailbox-delivery-finalization.ts#L19-L62
[o-lineage]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/orchestration/db/worker-dispatch/worker-dispatch-stop.ts#L54-L60
[o-stop]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/rpc/methods/orchestration/worker/worker-stop.ts#L59-L105
[o-stopped]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/orchestration/db/worker-dispatch/worker-dispatch-stop.ts#L131-L161
[o-blocked]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/orchestration/db/dispatch-context/task-dispatch-reconciliation.ts#L32-L57
[o-resume]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/orchestration/db/worker-dispatch/worker-restart-resume.ts#L30-L122
[o-redeliver]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/orchestration/db/worker-dispatch/worker-restart-resume.ts#L264-L271
[m-delegate]: ../../apps/server/src/orchmesh/platform/coordination.py#L157-L177
[m-assignment]: ../../apps/server/src/orchmesh/platform/coordination.py#L226-L239
[m-stop]: ../../apps/server/src/orchmesh/platform/lifecycle.py#L52-L78
[m-wait]: ../../apps/server/src/orchmesh/platform/pauses.py#L50-L60
[m-collect]: ../../apps/server/src/orchmesh/platform/coordination.py#L251-L288
[m-input]: ../../apps/server/src/orchmesh/platform/artifacts.py#L16-L33
[m-tools]: ../../apps/server/src/orchmesh/platform/tools.py#L109-L148
