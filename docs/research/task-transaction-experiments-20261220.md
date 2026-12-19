# Task 事务与故障恢复实验

2026-12-20 · [设计与取舍](../architecture/task-data-and-transactions.md) · [PostgreSQL 表结构](../../.scratch/task-data-model/schema.sql) · [对照脚本](../../.scratch/task-data-model/task_controls.py) · [联合实验脚本](../../.scratch/task-data-model/task_transactions.py)

**最有价值的结果是可以少写一套消息投递和会话恢复代码。** 在一个 PostgreSQL 数据库中，采用 SQLAlchemy 的同一条已开启事务的连接，能让 Harness 会话、Task 结局、两份等待结果、两条 DBOS 通知与 DBOS 数据源步骤结果一起提交。工作流最外层的完成标记可以晚于业务提交。这个时间差不必由平台再建恢复队列处理。

## 1. 版本与范围

| 测试 | 组合 | 这次跑到的边界 |
| --- | --- | --- |
| 现有依赖对照 | Python 3.12、[DBOS 3.3.0](../../apps/server/pyproject.toml#L10)、PostgreSQL 16.10 | 新表约束、等待、竞争更新、工作流 ID、停止意图与取消工作流入队 |
| 候选依赖对照 | DBOS 3.9.0、SQLAlchemy 2.1.10、psycopg 3.3.10、同版本 PostgreSQL | 重跑相同脚本，全部断言通过 |
| 联合实验 | 上述候选组合加 Pydantic AI Slim 2.83.0、Harness 0.83.0、asyncpg 0.32.0 | 新建委派回滚、会话回滚与重试、两个等待者、强制退出与数据库重启 |

每个脚本使用[独立 PostgreSQL 容器](../../scripts/acceptance/platform_recovery.py#L34-L77)，随机凭据，映射到本机回环端口，结束后移除。容器只运行数据库。没有连接项目数据库，未运行沙盒，也没有请求付费模型。所有业务数据为临时构造。使用 [Agent + FunctionModel + DBOSDurability](../../.scratch/task-data-model/task_transactions.py#L309-L341)，真实执行框架、事务、排队和恢复，模型文本固定。

**可直接省掉一段答题校验。** [现有路由](../../apps/server/src/orchmesh/main.py#L632-L655)校验题号集合与字段形状，没有检查每个选项是否真的存在及单选的选项数。用 Harness 公共函数 [ask_user_result](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/ask_user/_toolset.py#L45-L78) 加载同一份服务端题面，[独立验证七种情况](../../.scratch/task-data-model/task_transactions.py#L398-L434)。正确选择、单独手填均成功。漏答、重复答同一题、选未提供项、单选勾两项、同时手填和勾选均被拒绝。其[答案检查](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/ask_user/_types.py#L311-L371)按题目标题匹配，现有接口按题号提交。可以由平台在已冻结的待办里做映射。题号、选项、原始调用号和发起人须以服务端为准，不能接受客户端自行声明的代理答题身份。这组直接测试库函数，未走 FastAPI。

## 2. 在两个 DBOS 版本上都成立

| 检查 | 观测结果 | 设计含义 |
| --- | --- | --- |
| [约束和过期写者](../../.scratch/task-data-model/task_controls.py#L37-L73) | 同一对话的第二个活动根被拒，隐藏后仍被拒。原根结束后允许新根。同根重复工作键拒绝，换根可复用键。旧代次提交零行，缺少结束时间及结论的成功被拒 | 约束只兜底结构。跨任务权限、结局不可覆盖和版本检查仍由写入函数负责 |
| [两个重叠批次加一个问题](../../.scratch/task-data-model/task_controls.py#L75-L135) | 删除旧暂停 A 后新暂停 A 仍在。成本完成时任一批次固定「成本成功、供货进行中」。供货完成时全部批次固定「成本成功、供货成功」。问题仍未解 | 同一对任务可以同时参加多个批次。对待办按三元组定位即可 |
| [停止和交付抢同一行](../../.scratch/task-data-model/task_controls.py#L137-L169) | 一方未提交时用第三条连接确认另一方确在等锁，分别让停止、交付先提交。另一方两次均更新零行。最终分别为停止中、成功 | 利用 [PostgreSQL 条件重检](https://www.postgresql.org/docs/16/transaction-iso.html) 裁决。这里测单行，未做全树高并发压测 |
| [同工作流号换输入](../../.scratch/task-data-model/task_controls.py#L230-L236) | 保持工作流名和 ID 不变，依次传入 `first`、`different`，两次返回 `first` | DBOS [默认选择已存在的工作流](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_enqueue_options.py#L42-L49)。参数冲突必须由平台拒绝 |
| [请求停止和安排取消](../../.scratch/task-data-model/task_controls.py#L182-L213) · [观察两种状态](../../.scratch/task-data-model/task_controls.py#L237-L294) | 回滚后仍在等待，控制工作流不存在。提交后控制工作流取消目标。DBOS 已是 `CANCELLED`，业务仍是 `cancelling`。明确核对无其他执行后才写 `cancelled` | 同事务提交的是请求和安排。实际取消在后续工作流发生。这里只取消一个等消息的工作流，无远端进程 |

## 3. 业务提交与恢复的分界

1. **受理时回滚。** [实验受理函数](../../.scratch/task-data-model/task_transactions.py#L64-L100)在同一连接写任务、冻结输入、委派和 `enqueue_in_transaction`，随后抛出异常。[检查](../../.scratch/task-data-model/task_transactions.py#L196-L217)确认三张表没有这次新增记录，DBOS 也不存在该工作流。
2. **交付前回滚。** [结算函数](../../.scratch/task-data-model/task_transactions.py#L130-L185)锁本根，在同一事务把两条新消息交给 Harness，尝试提交价格结论、解决两个待办并批量通知两个接收者，随后主动回滚。[重新查询](../../.scratch/task-data-model/task_transactions.py#L241-L265)确认没有会话、没有结局、没有待办被解决、没有通知。该对照直接调用事务函数以隔离数据库行为。
3. **重用内存对象的反例。** [第一次保存用提案的副本](../../.scratch/task-data-model/task_transactions.py#L218-L240)。回滚后，数据库仍空，传入对象的修订却已前进。再次传入同一对象得到 `ConversationConflict`。改用原提案的新副本又能执行到主动回滚点。验证了 [save 在返回前会改写对象](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/conversation_store.py#L387-L392)。这是显式重试，未制造死锁。
4. **提交后一瞬间崩溃。** 放行同一份工作，通过真正的 DBOS 工作流执行。给 SQLAlchemy 安装一次性 [after_commit 钩子](../../.scratch/task-data-model/task_transactions.py#L178-L193)，在业务事务提交后、Python 返回给工作流前以退出码 76 结束进程。父进程确认 Task 已成功，工作流仍为 `PENDING`，数据源已有该工作流的结果记录。随后[强制停止并重启这个临时 PostgreSQL](../../.scratch/task-data-model/task_transactions.py#L345-L395)，沿用同一数据卷、执行器标识和应用版本重新启动进程。
5. **恢复后核对。** [三项工作流均返回相同的会话末条 ID](../../.scratch/task-data-model/task_transactions.py#L271-L306)。三个 Task 都成功。两个待办的结论与价格结果一致。会话共两条，另一使用者的 scope 读不到。数据库之外的临时计数文件只写入一次模型调用和一次正式业务写入，主动回滚的对照未计入。文件仅用于测试观测。

运行末尾的关键输出如下。

```text
ask_user_result: accepted both valid cases and rejected all 5 invalid cases
rollback: no child, input, delegation or workflow
retry: stale object conflicted; fresh copy reached rollback again
rollback: no history, outcome, settled waits or notifications
after commit: business succeeded while workflow PENDING
replay: 1 model, 1 business write, 2 identical receipt references, 3 successes
```

[DBOS 数据源](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_datasource.py#L442-L523)把步骤返回值和业务变更一起提交。恢复时能按工作流与步骤位置取回这个结果。DBOS 内部表只用于上述断言。永久状态面板必须使用平台自己的 Task 和授权数据。

## 4. 复现

在仓库根目录运行，需要 Docker 能启动临时 PostgreSQL 16.10，以及已准备的项目 Python 3.12 虚拟环境。保留 Python 断言。第二条命令用 uv 的隔离环境，不更新项目锁文件。

```sh
PYTHONDONTWRITEBYTECODE=1 apps/server/.venv/bin/python .scratch/task-data-model/task_controls.py
```

```sh
export PYTHONDONTWRITEBYTECODE=1 PYDANTIC_AI_NO_BANNER=1 PYDANTIC_AI_NO_VERSION_CHECK=1
uv run --no-project --isolated --python apps/server/.venv/bin/python --no-build \
  --with 'pydantic-ai-slim[dbos]==2.83.0' --with 'pydantic-ai-harness==0.83.0' \
  --with 'dbos==3.9.0' --with 'asyncpg==0.32.0' --with 'sqlalchemy[asyncio]==2.1.10' \
  --with 'psycopg[binary]==3.3.10' --with pydantic-settings --with httpx \
  bash -e -c '
    python .scratch/task-data-model/task_controls.py
    python .scratch/task-data-model/task_transactions.py
  '
```

## 5. 证据边界

- 两个等待者是预先布置的测试数据，各自只等待价格。收到通知后直接做最小结算。通用多目标 `any / all` 单独在第一组 SQL 验证。正式流程还须验证参数身份、动态查环、逐项授权、所有暂停的截止时间、锁次序、多项结果交齐和等待者修订。
- 此前的[真实路由实验](collaboration-recovery-20261219.md#L7-L37)覆盖答题后丢通知、等待关系互相清除和投影失败。这里验证候选事务，尚未将这些改动接入正式应用。
- 故障点位于模型步骤已经记录、业务事务已经提交之后。不能据此推断任意崩溃时模型都只计费一次，或任意外部工具都只生效一次。外部操作和文件发布必须另验。没有测试不同执行器同时争抢、跨版本接管、主从切换、卷损坏或网络分区。对两版本分别运行同一测试无法证明从旧版到新版可在线升级。
