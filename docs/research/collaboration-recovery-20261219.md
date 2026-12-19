# 协作故障实测与源码对照

2026-12-19 · [领域模型和实施顺序](../architecture/multi-agent-collaboration.md) · [之前的委派、会话、命令和 MCP 实验](agent-recovery-experiments-20261219.md)

**两组探针都在独立临时库复跑过。** 现行代码用仓库锁定的 DBOS 3.3.0。候选组合使用 Pydantic AI Slim 2.83.0、Harness 0.83.0、DBOS 3.9.0 和 PostgreSQL 16.10。下文区分故障复现和候选方案验证。发现的问题仍存在于应用中。

## 1. 在当前应用里制造四类故障

[实验脚本](../../.scratch/cube-sdk-execution/probes/om_collaboration_edges.py)运行实际 FastAPI 路由、授权、SQLAlchemy 业务表和 DBOS 工作流。使用合成账号、临时配置和本地 ASGI 请求。跳过应用启动引导，不启动 DSH、执行容器或真实模型。涉及并发的反例由测试显式安排先后顺序，不能据此估算线上发生频率。

### 答案写入后，唤醒消息发送失败

[当前接口](../../apps/server/src/orchmesh/main.py#L602-L659)先离开答案写入事务，再调用 `DBOS.send_async`。[实验](../../.scratch/cube-sdk-execution/probes/om_collaboration_edges.py#L58-L122)在发送处注入一次连接异常。

- 其他使用者提交返回 404，没有答案。本人提交遇到故障返回 500，数据库已有答案，等待的工作流仍为 PENDING。
- 改答案重发得到 409。同一答案重发返回 200，原等待者收到消息。这是一次可恢复的不一致。现有[超时发布逻辑](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L75-L97)也会复查答案，不能断言已永久丢失。
- 在另一个工作流里，用同一事务写答案和 [DBOS 3.3.0 的 send_in_transaction](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_client.py#L655-L684)。先回滚，再用同一去重键提交另一条标记。数据库无回滚答案，接收者只收到提交标记。正例验证的是事务接口，尚未接回正式路由。

### 旧等待误删新等待，循环直到收尾才发现

[实验](../../.scratch/cube-sdk-execution/probes/om_collaboration_edges.py#L125-L169)暂停在旧 `collect` 已读取结果、尚未清理时。真实的[等待登记](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/protocol.py#L299-L311)与[清理](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/protocol.py#L342-L367)都按等待者和目标识别。

| 顺序 | 预期活跃记录 | 实际观察 |
| --- | --- | --- |
| 登记第一批，等已完成的 D 或进行中的 L | D、L | D 和 L 都是 any |
| 第二批等 L 和 R 全部结束 | 两批各保留自己的 L | D 是 any，L 和 R 是 all。旧 L 已被改写 |
| 第一批开始清理 | 第二批仍等 L 和 R | 只剩 R |

这需要两个操作重叠。完全串行的调用不会触发这条时序。恢复期间迟到的清理也必须只按原等待编号生效。

另测父任务 L 创建叶子 C。先登记 C 等 R，再登记 R 等 L，两次都被允许。直到 L 需要等 C 收尾，系统才拒绝第三条边。证明了检查时机偏晚，未观察到永久死锁。建议在登记前加入实际的父子收尾义务，对已结束目标不再添加阻塞边。

### 业务提交成功后，展示同步失败

[真实 execute_task](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L132-L172)依次调用运行、发布、资源回收与协议投影。实验只替换模型运行结果、工作区回收和投影端点。第一次投影从另一个数据库会话读到 `completed`，随后主动抛错。异常处理将它改成了 `failed`，第二次投影从库中读到了失败。

[这项断言](../../.scratch/cube-sdk-execution/probes/om_collaboration_edges.py#L172-L213)说明故障发生在业务提交之后。将来即使删除 A2A，文件归档、通知或缓存更新也不能覆盖终态。新增正向回归应要求业务仍成功、成果只发布一次、仅同步可重试。

### 业务已显示停止，工作流仍在等待

[现行停止函数](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L1116-L1155)先写停止，再逐个通知 DBOS。实验在发出取消调用之前观察到 `Task=stopped`、`DBOS=PENDING`。随后放行真实取消，工作流变为 CANCELLED。[同一实验](../../.scratch/cube-sdk-execution/probes/om_collaboration_edges.py#L214-L240)尝试只允许仍运行且修订未变的任务提交，更新了零行。该条件更新是对照，尚未进入正式发布函数。

这里的工作流在等待消息。实验没有启动真实命令，也没有证明一个正在运行的远端进程会随 DBOS 取消退出。

## 2. 一次暂停中有三个待办项

[候选原型](../../.scratch/cube-sdk-execution/probes/pa_wait_batches.py)让脚本模型同时发出两个等待调用和一个 Harness 提问。两次等待的目标完全相同，分别要求任一与全部结束。价格失败是预置事实，库存由独立 DBOS 工作流完成。使用合成待办表，只覆盖本时序，没有实现通用协作服务。

1. [直接续跑对照](../../.scratch/cube-sdk-execution/probes/pa_wait_batches.py#L35-L128)只交回用户答案，Pydantic AI 抛出 `UserError`。其[调用号检查](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/_tool_execution.py#L900-L922)要求提供整组未解决的结果。这个结论限定于返回 `DeferredToolRequests` 后从外部恢复，不能推及运行中的所有处理器。
2. [正式实验路径](../../.scratch/cube-sdk-execution/probes/pa_wait_batches.py#L130-L210)在 DBOS 工作流内运行同一 Agent。先保存价格失败、库存处理中这一快照，用户回答 North。删除前一轮同调用号的旧记录，发送旧轮次通知。当前轮次的全部等待仍然存在。
3. [队列对照](../../.scratch/cube-sdk-execution/probes/pa_wait_batches.py#L257-L311)给共用队列设置一个并发名额。连续十次观察期间约 1.2 秒，主任务始终为 PENDING，库存始终为 ENQUEUED。工作进程直接退出后，测试驱动强停再启动原临时 PostgreSQL。新进程沿用执行器身份和应用版本，解除队列上限。
4. 库存提交成功与通知在同一事务完成。恢复后第一批仍为「价格失败、库存处理中」，第二批为「价格失败、库存成功」。主任务一次交回三个结果，结论明确缺失价格。记录到两次模型决策，分别为初次请求和材料齐备后的续跑。没有额外重复初次请求。

这里的重启与解除上限同时发生。单凭时间观测无法推断无限期阻塞。[队列中的 PENDING 筛选](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_sys_db.py#L5970-L5980)及[扣减并发预算的逻辑](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_sys_db.py#L6328-L6370)解释了依赖关系。项目[当前队列](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L207-L223)没有设置这个上限，实验是在防止今后的限流改动引入饥饿。

## 3. 源码与验证边界

通过 GitHub 对照对应标签或提交，核对了本地安装包中的十个相关文件，内容一致。重点还包括 [DBOS 3.9 事务发送的调用位置要求](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_client.py#L1288-L1321)、[DBOS 的取消写入](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_sys_db.py#L2053-L2112)、[Pydantic 的步骤注册与顺序设置](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L114-L195)和[会话回填检查](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/_agent_graph.py#L2259-L2304)。项目 3.3.0 与候选 3.9.0 分开运行。未做跨版本原地重放。

当前四组相关测试合计 **41 项通过**，覆盖现行行为。上面的故障对照故意要求能复现问题，因此通过这些脚本不代表产品已修复。正式改造后要把反例断言改成正向契约，再验收冲突重试、并发答题与超时、单支与整组停止、旧执行者迟到、断线重连、真实模型和自托管虚机。未做多机故障转移、真实用户数据测试或托管服务调用。

## 复现

在仓库根目录运行。需要已有的 Python 3.12 服务依赖、Node 运行时依赖、uv 以及可以启动临时 PostgreSQL 的 Docker。脚本仅对其创建的容器实施故障，不连接开发数据库。第一组会产生预期的 HTTP 500 和投影异常日志，应以退出码和最后的断言为准。

```sh
PYTHONDONTWRITEBYTECODE=1 apps/server/.venv/bin/python \
  .scratch/cube-sdk-execution/probes/om_collaboration_edges.py
```

```sh
PYTHONDONTWRITEBYTECODE=1 PYDANTIC_AI_NO_BANNER=1 PYDANTIC_AI_NO_VERSION_CHECK=1 \
uv run --no-project --isolated --python apps/server/.venv/bin/python --no-build \
  --with 'pydantic-ai-slim[dbos]==2.83.0' --with 'pydantic-ai-harness==0.83.0' \
  --with 'dbos==3.9.0' --with 'sqlalchemy[asyncio]==2.1.10' \
  --with 'psycopg[binary]' --with pydantic-settings --with httpx \
  python .scratch/cube-sdk-execution/probes/pa_wait_batches.py
```

现有测试可单独运行。

```sh
cd apps/server
.venv/bin/python -m pytest -q tests/test_async_collaboration.py tests/test_platform.py \
  tests/test_chat_questions.py tests/test_observation.py
```
