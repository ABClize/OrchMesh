# DBOS 等到了消息，助手就能继续吗

2026-12-21 · [OrchMesh b1f4b5f](https://github.com/ABClize/OrchMesh/tree/b1f4b5f2c13c865261e9ebaed457e81fde42eecf) · [DBOS Python 3.9.0][release] · [隔离实验](../../.scratch/task-data-model/human_dbos.py) · [框架如何接回决定](human-interaction-pydantic-20261221.md)

**保留 `Task.pause_id` 和逐项的 `PendingAction`。让 DBOS 记住工作流等在哪里，让平台决定谁有权回答、答的是哪一项、何时能继续。** 目前的事务投递和按批次接收已经能处理离线回答与进程重启。没有必要再搭一个收件箱、扫表任务或恢复队列。

例如库存助手同时问“发往哪个城市”和“走哪个港口”。用户先答城市，关掉电脑，第二天在手机上继续。此时应只显示港口。用户重提完全相同的城市答案应当成功，改成另一个城市应当提示冲突。如果用户已经停止任务，港口答案不能放行下一轮。DBOS 能把消息送到指定工作流，以下几项实测决定了哪些事应留在平台。

| 试验 | 在一次性 PostgreSQL 上的结果 | 设计影响 |
| --- | --- | --- |
| 同一目标、同一幂等键，先发 A，后改内容、再换主题发 B | 后两次发送均正常返回，接收者只收到 A | 发送成功无法确认新答案获采纳，必须能比较已存答案 |
| 同一批两项，第一项唤醒已消费，再送第二项 | 共用批次键时第二次唤醒消失，分别带调用号时两次都收到 | 保留事件级幂等键，否则可能长时间等不到下一次重查 |
| 接收超时设为 2 秒，计时已落库，进程退出。过期后才发消息再重启 | 有消息的工作流读到迟到消息，空对照返回 `None` | 用业务截止时间判定，不能凭收到消息认定及时 |
| 取消等待，离线投递，再重启 | 仍为 `CANCELLED`。实验主动执行 `resume_workflow_async` 后才读到消息 | 用户回答无需调用工作流管理接口，已停止的任务须在业务入口拦截 |
| 一份答案和一次唤醒同事务写入 | 第二连接提交前看到 0/0，提交被拒或批内目标缺失后仍为 0/0，合法提交后为 1/1 | 沿用 `send_bulk_in_transaction`，答案正文保留在业务记录中 |

以上是 [DBOS 原语实验](#复现)。平台部分根据当前调用链分析。实验消息用合成值方便观察，OrchMesh 实际只发送批次号。

## 保存、唤醒、续跑分开判断

1. **保存问题。** [一轮运行返回后](../../apps/server/src/orchmesh/platform/durable.py#L147-L182)释放模型名额，随后[封存工作区并发布](../../apps/server/src/orchmesh/platform/durable.py#L197-L232)。[发布事务](../../apps/server/src/orchmesh/platform/durable.py#L84-L103)保存会话新增内容，再由 [pause](../../apps/server/src/orchmesh/platform/pauses.py#L83-L136)写当前批次和各项待办。一次问卷包含的多道题属于同一工具调用，不同调用可以分别结算。
2. **保存回答。** [答复接口](../../apps/server/src/orchmesh/main.py#L561-L572)取登录用户，[先锁根再锁成员](../../apps/server/src/orchmesh/platform/coordination.py#L61-L92)。[answer_action](../../apps/server/src/orchmesh/platform/pauses.py#L204-L240)按任务、批次、调用号定位，校验形式后比较已结算的答案。内容相同的重试可以在任务结束后返回成功，合法但不同的答案返回 409。新回答还须通过当前状态、批次和数据库时钟检查。操作结果未知时只能确认已知悉，迟到的[工具回执](../../apps/server/src/orchmesh/platform/operations.py#L166-L197)也可能先关闭该项。
3. **提交唤醒。** [Dispatch.wake](../../apps/server/src/orchmesh/platform/dispatch.py#L43-L63)借用同一数据库连接，写入主题 `pause/{pause_id}`，消息内容为批次号，幂等键包括任务、批次和事件。事件分为 `answer/{call_id}`、`receipt/{operation_id}` 和 [`ended/{task_id}`](../../apps/server/src/orchmesh/platform/pauses.py#L138-L164)。[官方接口][client-doc]由调用者掌握提交和回滚，要求与 DBOS 系统库在同一个数据库。异步连接通过 [run_sync][send-tx] 调用。普通 `client.send_async` 使用自己的事务，放在业务提交前后都存在一方成功、另一方失败的窗口。
4. **重查整批。** [execute_task](../../apps/server/src/orchmesh/platform/durable.py#L238-L271)先查再等，收到消息或接收超时都回到 [advance](../../apps/server/src/orchmesh/platform/lifecycle.py#L200-L241)。若答案先于接收提交，首次查库可能已满足条件，工作流可直接继续，通知甚至无需消费。若仍缺项则继续等待。只有全部齐备才交回按调用号归组的结果，收尾批次则直接结算。用户换设备时由[当前未决项](../../apps/server/src/orchmesh/platform/views.py#L9-L56)恢复界面，不能用未消费的消息数计算待办数。

这里有三个不同的原子操作。[回答与发信][send-tx]在调用方事务中完成。[接收消费和接收结果检查点][consume]在 DBOS 自己的事务里完成。[业务重查与其事务结果][ds]在另一笔事务里完成。若在接收后、业务重查前退出，恢复时可重放上次接收并继续重查。外部工具、虚拟机与 HTTP 响应都在这些数据库事务之外。

## 消息、通知与事件能各省掉什么

- [消息][communication]按目标和主题排队。`recv_async` 先查该步骤是否已有结果，再注册等待并检查未消费消息。[消费查询][consume]每次取一条，按创建毫秒时间升序选择，时间相同没有第二个排序键。业务应按调用号配对。消息接收顺序无法说明用户最终批准了哪个对象。
- [消息幂等键][keys]在本次无分片配置下拼为 `{key}::{destination}`，不含主题或内容。冲突写入跳过，旧行已消费也仍可命中。外部客户端两次无键投递同样内容，实测收到两条。分开发送到不同工作流可共用键，但[同一批发送][batch]要求显式非空键互异。只按批次去重的反例见[两次唤醒对照](../../.scratch/task-data-model/human_dbos.py#L268-L278)。
- [PostgreSQL 触发器][trigger]发出的 `NOTIFY` 只带目标和主题。[监听线程][listen]唤醒进程内等待者，消息仍在 `dbos.notifications` 中。监听开启时另有 [60 秒兜底复查][fallback]，离线恢复也能重新查到消息。这个间隔既非业务超时，也不保证恢复速度。
- [工作流事件][event]适合发布“最新进度”。同键连写 A、B，客户端两次读取均为 B。当前值可反复读取，DBOS 另留事件历史。它没有实现逐项归属、答复冲突和整批结算。Pydantic AI 的[外部事件等待器][ai]为每次等待创建主题，通过普通异步发送提交结果，公开入口没有接受调用方事务连接的参数。单靠令牌也无法取代登录身份和当前权限检查。

## 过期边界有两个中断点

[业务截止时间](../../apps/server/src/orchmesh/platform/pauses.py#L37-L40)按 PostgreSQL `clock_timestamp()` 计算。新回答在持锁时遇到 `deadline <= now` 会被拒绝。[推进事务](../../apps/server/src/orchmesh/platform/lifecycle.py#L204-L230)只检查仍未解决问题的截止时间，因此及时提交的最后一项在工作流晚醒时依然有效。若一项问题已超时且仍未答，该批未决项一起关闭，任务走过期收尾。没有问题期限时，执行层的 86,400 秒只是一次重查间隔，核实未知操作不会因此自动批准或到期。

| 强停位置 | 恢复时发生什么 | 影响 |
| --- | --- | --- |
| 接收已写下 `DBOS.sleep`，尚未消费 | [计时器][timer]复用原唤醒时刻。即使剩余值已经为零，[接收逻辑][receive]也会执行最终消费，查询没有按消息创建时间与截止时间比较 | 在进程离线时迟到的消息仍可能被消费。新答复的受理校验必须先于投递 |
| 事务已返回“剩余 2 秒”，尚未进入接收 | [实验](../../.scratch/task-data-model/human_dbos.py#L109-L123)用 `AsyncSQLAlchemyDatasource`、`READ COMMITTED` 和数据库时钟模拟这个间隙。恢复时重放了剩余秒数，首次登记计时器又等了 2 秒。本次新计时终点比原业务截止晚约 4 秒 | [当前调用顺序](../../apps/server/src/orchmesh/platform/durable.py#L244-L269)也传递相对秒数，存在已不能答题但任务仍显示等待的窗口。本实验没有在真实 OrchMesh 服务中注入此中断点 |

区分“能否再答”和“何时显示已过期”。如果产品需要缩短恢复后的结算延迟，可先对问题设置单次接收时长上限，仍由原循环在锁内重查。代价是长等待产生更多持久步骤和数据库读取。应先在服务级实验中对比中断恢复与额外写入，再决定上限。该方案无法缩短停机时间，也不适用于承诺严格的实时截止。

## 暂停、取消和恢复分别意味着什么

**业务暂停。** [Task.status](../../apps/server/src/orchmesh/storage.py#L339-L359)据 `pause_id` 推导等待，结局和停止请求优先。[待办](../../apps/server/src/orchmesh/storage.py#L403-L438)可为用户问题、等待协作、核实或收尾。工作流仅显示 `PENDING` 时无法判断由谁处理。即便最后一份答案已提交，直到 `advance` 清空 `pause_id` 前，这一批仍待推进。直接查询是否还存在未答项会漏掉这个阶段。

**执行暂停。** 官网[收消息示例][communication]中的 `suspend=True` 要结合[企业扩展说明][suspend-doc]看。[3.9.0 接收入口][recv-api]会调用[扩展检查][requires]。普通配置实测抛出含 `Transact Enterprise` 的错误。未运行付费扩展。普通异步接收仍有协程和内存等待对象，等待期间无需一直持有业务数据库连接。把试验队列[全局并发限制][capacity]设为 1，第一个等待中的工作流持续为 `PENDING`，第二个提前有消息仍为 `ENQUEUED`。第一个获答后两者依次完成。[当前 OrchMesh 队列](../../apps/server/src/orchmesh/platform/durable.py#L296-L319)没有配置该上限，模型名额另管。不要把限制模型调用数直接改成限制长寿命工作流数量。

**进程重启。** 无 Conductor 的本地 [launch][launch] 查同一执行器和应用版本的待恢复工作流，[重新入队][recovery]后复用已记录步骤。实验中首条消息已消费，第二条离线投递。恢复后取回两个正确值，已完成的计数步骤只执行一次。上一批另一个新键的迟到消息仍未消费，未混入下一批。实验同时观察到 `dbos.datasource_outputs` 中对应事务检查点在等待时有一行，结束后为零。[工作流收尾][cleanup]会尝试清理这类记录，普通步骤检查点另存。业务审计与答案重试不应依赖 DBOS 内部表的保留周期。

**用户停止。** [官方管理接口][management]的取消会使后续步骤不能照常开始。实验让普通异步步骤先进入屏障，取消后状态已是 `CANCELLED`，放开屏障后该步骤仍执行到末尾。已发出的操作仍可能生效。[取消与显式恢复源码][cancel]显示恢复可把已取消的工作流重新入队并清空工作流级期限。它与业务问题的截止时间分别管理。[平台先撤销写权](../../apps/server/src/orchmesh/platform/lifecycle.py#L52-L80)，再[取消工作流、等待活动轮次退出并回收工作区](../../apps/server/src/orchmesh/platform/durable.py#L273-L292)，最后[检查并结算](../../apps/server/src/orchmesh/platform/lifecycle.py#L90-L131)。用户点击答题或继续时，不应借用管理员的恢复命令。

## 可以收简的地方

1. **只保留一个提交入口和一种唤醒方式。** 保留逐项主键、批次、业务截止时间、已结算的内容及结果。HTTP 返回“已受理”表示本次回答已保存或命中原回答，界面再从任务快照判断是否仍有待办。无需为用户问题、知悉、未来的审批各建一条 DBOS 工作流。现有[适配器](../../apps/server/src/orchmesh/platform/agent.py#L288-L330)尚未接入事前审批，不能把已有知悉记录当作许可。
2. **优先减少同批重复数据。** 目前[每项 payload 都复制 state](../../apps/server/src/orchmesh/platform/pauses.py#L99-L111)，恢复时[只读第一项](../../apps/server/src/orchmesh/platform/lifecycle.py#L219-L241)。可先试让发布事务一次返回批次号和续跑所需的历史游标、工作区引用，交给外层工作流随步骤恢复。各项保留显示与校验所需的内容，收尾候选结果仍由业务事务保存。该建议尚未在应用实现，须验证混合待办、跨多批次强停恢复、工作区续接、过期和收尾，且遵守[工作流版本切换要求](../development/task-runtime-v2.md#L85)。
3. **继续按事件投递。** 只有当所有写入方都能在同一把锁下证明“这次恰好使整批满足条件”，才值得评估每批只发一次通知。这样会把推进条件复制进答题、回执、协作者结束等多条路径。现阶段保留单点重查更简单。

## 复现

仓库根目录执行下方命令。依赖项目 Python 3.12 环境、Docker 和 `postgres:16.10`。脚本复用[一次性 PostgreSQL 辅助程序](../../scripts/acceptance/postgres.py)，仅绑定本机随机端口，使用临时工作目录。它不读取应用的数据库配置，不连接现有服务，不调用模型。

```sh
apps/server/.venv/bin/python .scratch/task-data-model/human_dbos.py
```

- [事务与投递](../../.scratch/task-data-model/human_dbos.py#L153-L246)用延迟唯一约束让提交失败，再验证缺失目标导致批量发送失败。每次都从独立连接读答案行和通知行。
- [等待与取消](../../.scratch/task-data-model/human_dbos.py#L249-L312)故意取消进行中的步骤，预期日志可出现 `DBOSAwaitedWorkflowCancelledError`。第一进程以 `os._exit(77)` 模拟崩溃。
- [离线投递和重启](../../.scratch/task-data-model/human_dbos.py#L315-L460)先确认原接收计时器已过期，再投递消息并启动同版本第二进程。父进程核对各阶段退出码和最终数据，最后回收容器。以全部 `PASS` 和父进程退出码 0 为准。此处验证的是 DBOS 和一次性数据库，未使用真实业务账号、浏览器、KVM、模型或高可用部署。

源码链接均指向 [3.9.0 标签](https://github.com/dbos-inc/dbos-transact-py/tree/3.9.0)解析出的提交 [685f5122][release]。本机对照了 `_client.py`、`_dbos.py`、`_sys_db.py`、`_sys_db_postgres.py`、`_core.py`、`_recovery.py`、`_migration.py`、`_enterprise.py`、`_datasource.py`、`_workflow_commands.py`、`_dbos_config.py`，均与固定提交逐字节相同。Pydantic AI 2.83.0 的[外部事件实现][ai]亦做了相同比对。

[release]: https://github.com/dbos-inc/dbos-transact-py/tree/685f5122431859a7440c8b77645224522d55deb8
[client-doc]: https://docs.dbos.dev/python/reference/client#send_bulk_in_transaction
[communication]: https://docs.dbos.dev/python/tutorials/workflow-communication#workflow-messaging-and-notifications
[suspend-doc]: https://docs.dbos.dev/python/tutorials/workflow-tutorial#suspending-workflows
[management]: https://docs.dbos.dev/python/tutorials/workflow-management#cancelling-workflows
[ai]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_external_events.py#L58-L167
[send-tx]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_client.py#L1376-L1406
[consume]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L4929-L5016
[ds]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_datasource.py#L463-L518
[keys]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L4793-L4841
[batch]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L4744-L4754
[trigger]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_migration.py#L407-L424
[listen]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db_postgres.py#L483-L508
[fallback]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L5018-L5060
[event]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L5358-L5420
[timer]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L5305-L5356
[receive]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L5152-L5194
[recv-api]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_dbos.py#L2600-L2637
[requires]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_core.py#L3457-L3464
[capacity]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L6355-L6371
[launch]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_dbos.py#L1227-L1241
[recovery]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_recovery.py#L14-L48
[cleanup]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_core.py#L934-L963
[cancel]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L2053-L2178
