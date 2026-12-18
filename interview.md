# OrchMesh 面试问答

## OrchMesh 解决什么问题？

OrchMesh 是一个多用户智能体协作平台。用户可以创建、试运行并发布智能体，别人可以调用已发布的能力，各自的会话和文件按账号隔离。比如做一份销售周报，主助手可以把异常分析派给专门的智能体，再把结果写进报告。FastAPI 管理权限和任务归属，A2A 负责智能体之间的任务交接，DSH 运行智能体，DBOS 调度、等待并恢复后台任务。

## DBOS 是什么？它存了什么？

DBOS 是 Python 持久化工作流库，OrchMesh 用 PostgreSQL 存储它的状态。任务 ID 同时是工作流 ID。`dbos.workflow_status` 记录运行状态，`dbos.workflow_input` 记录工作流入参，`dbos.operation_outputs` 记录步骤结果或错误，`dbos.workflow_output` 记录最终返回值或异常，`dbos.notifications` 记录发给工作流的消息。平台自己的 `public.task` 保存任务归属、智能体版本和业务状态，`public.task_wait` 保存等待关系。DSH Session 保存原生会话和工具记录。

## 长任务恢复是怎么设计的？

> 我用 DBOS 恢复工作流，用 DeepSeek Harness SDK 恢复智能体的执行上下文。受理请求时，业务任务和 DBOS 入队在同一个 PostgreSQL 事务里一起提交或回滚。服务重启后，DBOS 用原任务 ID 找回工作流，复用已保存的步骤结果，接回原有的等待。执行步骤中途被打断时，DBOS 可以重新进入这一步，DSH 根据已保存的 Session 继续处理。

已有本地验收记录显示，子任务执行 Shell 时强制终止 API 服务，重启后原有主任务和子任务都完成了，测试只观察到一次文件效果。外部操作如果已经成功、步骤结果却来不及保存，重跑仍可能重复执行，实际接入时需要按外部系统支持的方式做幂等。 [验收记录](docs/development/platform-acceptance.md#evidence)

## 重启时是谁触发恢复的？

1. 运维进程管理器或操作者先把 OrchMesh 服务拉起来。数据库和 DSH Session 文件需要保留。
2. FastAPI 的启动钩子 `lifespan` 调用 `manager.start()`，后者调用 `DBOS.launch()`。
3. DBOS 启动时从 `dbos.workflow_status` 查找属于当前应用、执行器和应用版本、仍为 `PENDING` 的工作流，把原工作流 ID 重新放回队列。尚未被领取的 `ENQUEUED` 任务由队列照常处理。
4. 队列领到恢复的任务后，用原来的 `task_id` 重新进入 `execute_task(task_id)`。执行到有检查点的步骤时取回已保存的结果，执行到尚无检查点的步骤时重新执行。比如助手已经问完「同比还是环比」，恢复后会继续走到等待答案的地方。

[FastAPI 启动钩子](apps/server/src/orchmesh/main.py#L120) · [DBOS 初始化](apps/server/src/orchmesh/platform/engine.py#L207) · [工作流入口](apps/server/src/orchmesh/platform/engine.py#L163) · [DBOS 恢复机制](https://docs.dbos.dev/production/workflow-recovery)

## 子任务派出去了，还没开始等就崩了，怎么避免再派一次？

派发受理时，平台已经保存了子任务记录和它所属的根任务。恢复后，主助手可以查询已经派出的任务。如果同一次委派需要重试，带上原来的 `work_key`，平台会找到并返回原子任务 ID。

## `work_key` 到底是什么？

它是主助手派活时给一项分工起的编号。比如让数据分析助手找出异常商品，可以传 `weekly-sales-anomaly`。平台根据 `a2a:{root_id}:{work_key}` 生成 `request_id`，与 `owner_id` 一起做唯一约束。相同编号在同一用户、同一个根任务下，用相同协作者和任务内容重试会复用原子任务。沿用编号时如果换了协作者或任务内容，平台返回冲突。重试时换一个新编号，平台会把它视为一项新委派。 [委派实现](apps/server/src/orchmesh/platform/protocol.py#L375) · [唯一约束](apps/server/src/orchmesh/storage.py#L202)

## 子任务 ID 返回给主助手，主助手拿它做什么？

`work_key` 让平台识别同一项委派，`task_id` 让主助手跟进已经受理的子任务。假设平台返回 `task-42`，主助手可以先做别的工作，需要分析结论时用 `wait_for_tasks(["task-42"])` 等状态，再用 `get_task_result("task-42")` 取结果写进周报。 [等待与取结果](apps/server/src/orchmesh/platform/tools.py#L110)
