# Pydantic AI 的会话历史、分支和崩溃恢复

2026-12-18 · OrchMesh `475e08f` · Pydantic AI Slim 2.82.0、Harness 0.82.0、DBOS 3.8.0。以 [Pydantic AI 源码](https://github.com/pydantic/pydantic-ai/tree/faf7d73d3eef8e9a9859b720652c83002d86ed29)和 [DBOS 源码](https://github.com/dbos-inc/dbos-transact-py/tree/d4418f43ce306b8538d2f45772f19480c263977d)为准。已比对会话接口、PostgreSQL 会话后端、StepPersistence 与 DBOS 数据源四份源码，均与安装包 SHA-256 一致。

**新对话可以用 Harness 存历史，由 DBOS 单独负责恢复。** 已在隔离库验证共享历史前缀、同事务保存和提交后接管。最容易出错的是普通工具会被重放，以及底层数据库连接可能尚未开启事务。若需要保留旧 DSH 会话，可单独做只读归档。整体方案见[发布、会话与 A2A 协作设计](pydantic-orchmesh-design-20261218.md)。

## 实测

[原型](../../.scratch/cube-sdk-execution/probes/pa_conversation_store.py)用本机一次性 PostgreSQL 16.10、真实框架和确定性 FunctionModel。两次运行得到相同结果。模型、工具和会话提交函数各用独立连接记录实际执行次数，避免从框架日志倒推。

| 故障或操作 | 观察 |
| --- | --- |
| [同一版本发起两次并发保存](../../.scratch/cube-sdk-execution/probes/pa_conversation_store.py#L47-L76) | 一次追加两条，一次 `ConversationConflict`，表里共四条。不同 owner 的读取返回空，分支被拒。省略 scope 却能读到 |
| [分支后追加](../../.scratch/cube-sdk-execution/probes/pa_conversation_store.py#L77-L110) | 源会话六条，分支四条，前两条 ID 相同，源 revision 不变。源末尾构造了待处理请求和累计请求数 3。分支取到末尾时两者都继承，取到第二条时分别为空和 0 |
| [同事务与反例](../../.scratch/cube-sdk-execution/probes/pa_conversation_store.py#L136-L171) | 两组都在工作流外调用同一种数据源事务并故意抛错。[先通过 SQLAlchemy 发 SQL](../../.scratch/cube-sdk-execution/probes/pa_conversation_store.py#L213-L241)并核对两个视角的事务号，业务行与会话均回滚，但内存对象的 revision 已变。直接取底层连接先保存，业务行回滚，**会话已独立提交** |
| [提交后强制退出](../../.scratch/cube-sdk-execution/probes/pa_conversation_store.py#L288-L341) | 在 SQLAlchemy `after_commit` 执行 `os._exit(76)`。业务行与会话末条 ID 一致，工作流仍为 PENDING，`datasource_outputs` 已有第 20 步，`operation_outputs` 还没有这一步。同版本进程接管后 SUCCESS，会话提交函数只执行一次，库中主会话四条，返回末条 ID 相同 |
| [工具重放](../../.scratch/cube-sdk-execution/probes/pa_conversation_store.py#L113-L133) | 模型调用两次，均在首进程。普通 `lookup` 首次和接管各执行一次，内部 `@DBOS.step()` 保护的读取总计一次。[StepPersistence](../../.scratch/cube-sdk-execution/probes/pa_conversation_store.py#L246-L260) 只有一个 run，工具最终为 completed。按消息数依次看到 complete 1、interrupted 2、complete 3、complete 4 |

## 对 OrchMesh 的设计建议

1. **受理时固定起点。** 延续[每个主对话一份历史、每个子 Task 独立历史](../architecture/agent-platform-v1.md#L72)，一次 Task 可有多次 `agent.run`。在平台锁内校验 owner、授权、已冻结的智能体版本和写入者代次，为输入分配稳定 Task ID，记录会话 ID、起始 revision 和起始末条 ID。DBOS 步骤固定读取结果，禁止接管时重新读取最新历史并重投输入。每次都传服务端计算的 scope，[省略等于不限范围](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/conversation_store.py#L172-L174)。[revision 只比较相等](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/conversation.py#L109-L116)，无法充当消息序号，也无法阻止两个执行者先调用外部工具。
2. **写入时封存范围。** [保存完整 Conversation](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/conversation.py#L48-L70)，包含用量与待处理工具。每次正式等待交接或结算时，在短事务内重新锁定并检查任务和会话，把 [save 返回的新增 entry ID](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/conversation_store.py#L331-L372)、新 revision、run ID、等待或终态及已封存的文件引用一并提交。区间用“上次保存的末条之后，直到本次保存的末条（含）”，空区间沿用起点。另保留单调事件游标供[现有观察接口](../../apps/server/src/orchmesh/platform/observation.py#L470-L492)使用。冲突时核对已提交的任务结果，禁止换新 revision 盲写。回滚或事务重试时从冻结输入重新构造对象，禁止复用已被 save 改写的对象。
3. **从已封存的根任务分支。** 保留[原有权限及文件绑定](../../apps/server/src/orchmesh/platform/session_forks.py#L14-L107)，由平台解析末条 ID 并调用 [fork(from_entry=…, new_conversation_id=…, scope=…)](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/conversation_store.py#L558-L614)。空前缀显式用 `at=0`。禁用用户传入的任意 entry、跨 owner 覆盖和含未决工具的边界。分支用量由平台另记。[branch()](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/conversation_store.py#L493-L521) 会改源会话。旧 DSH 日志须先离线验证可保真导出的消息、工具配对及文件绑定。仅有展示消息时[保留只读展示并告知新上下文为空](../../apps/server/src/orchmesh/platform/session_forks.py#L115-L136)。
4. **把运行轨迹与跨任务历史分开。** [StepPersistence](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/step_persistence/_capability.py#L113-L138) 按 run 保存轨迹和工具状态，建议开启 `capture_frontier` 查失败现场。[PostgresStepStore](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/step_persistence/_postgres.py#L112-L145) 各次操作独立取连接，快照默认无上限，需要保留策略。只有 DBOS 接管任务，不同时调用 `continue_run`。中断快照、工具状态无法单独证明副作用。按[官方工具重放说明](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/docs/durable_execution/dbos.md#L173-L195)把有 I/O 的函数纳入步骤，外部写入另给稳定幂等键。操作生效而步骤未落库时，先核实回执。
5. **停止后保留证据。** [AgentRunError.conversation](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/exceptions.py#L365-L377) 可携带部分回复。按[官方取消说明](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/docs/durable_execution/dbos.md#L364-L366)，应在工作流内尝试通过 `RunCancelled.from_cancellation` 提取现场，外部调用者拿不到相同数据。进程硬退出时只能依靠此前持久化的信息。续聊前要核实文件和未决操作，[框架补出的 interrupted 工具结果](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/exceptions.py#L401-L406)不能证明外部命令已经停止。

## 同事务的具体接法

[当前项目](../../apps/server/pyproject.toml#L10-L21)锁 DBOS 3.3.0、使用 psycopg。本次在隔离环境升级到 3.8.0，保留系统库 psycopg，给 [AsyncSQLAlchemyDatasource 显式传入 asyncpg 引擎](../../.scratch/cube-sdk-execution/probes/pa_conversation_store.py#L183-L200)。仅换 URL 会被 [DBOS 默认引擎](https://github.com/dbos-inc/dbos-transact-py/blob/3.8.0/dbos/_pg_driver.py#L74-L81)改为 psycopg。

在 `@ds.transaction(isolation_level="READ COMMITTED")` 内先用 `ds.sql_session()` 执行锁定业务行的 SQL。[SQLAlchemy asyncpg 方言](https://github.com/sqlalchemy/sqlalchemy/blob/rel_2_1_10/lib/sqlalchemy/dialects/postgresql/asyncpg.py#L580-L593)执行时才启动底层事务。确认 `driver_connection.is_in_transaction()` 后把该连接交给 [PostgresConversationStore(connection=…)](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/conversation_store/_postgres.py#L58-L74)，同一连接串行操作。[DBOS 用同一 session 记录步骤结果](https://github.com/dbos-inc/dbos-transact-py/blob/3.8.0/dbos/_datasource.py#L462-L522)，重进先查结果。工作流结束后[会尝试清理数据源检查点](https://github.com/dbos-inc/dbos-transact-py/blob/3.8.0/dbos/_workflow_commands.py#L279-L301)，审计仍依赖平台记录。

[Harness 自建表包含内部外键](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/conversation_store/_postgres.py#L127-L172)，建议隔离到独立 schema，业务表沿用现有无外键约定。大媒体的回收、真实模型、停止及超时竞争、跨版本接管、DSH 历史迁移、真实权限及浏览器均未验收。此原型中的业务写入是模拟表，未修改项目依赖或业务库。

## 复现

仓库根目录运行，依赖本机 Docker 和项目 Python 3.12。脚本复用[临时数据库夹具](../../scripts/acceptance/platform_recovery.py#L35-L76)，退出后删除该容器及其卷。

```sh
PYTHONDONTWRITEBYTECODE=1 uv run --no-project --isolated --python apps/server/.venv/bin/python --no-build --with 'pydantic-ai-slim[dbos,mcp]==2.82.0' --with 'dbos==3.8.0' --with pydantic-settings --with 'psycopg[binary]' --with httpx --with 'sqlalchemy[asyncio]==2.1.10' --with 'pydantic-ai-harness==0.82.0' --with 'asyncpg==0.32.0' python .scratch/cube-sdk-execution/probes/pa_conversation_store.py
```
