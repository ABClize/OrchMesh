# DBOS 能替工具省掉哪一份回执

2026-12-21 · [OrchMesh b1f4b5f](https://github.com/ABClize/OrchMesh/tree/b1f4b5f2c13c865261e9ebaed457e81fde42eecf) · [DBOS Python 3.9.0][release] · [Pydantic AI 的工具调用路径](tool-effects-pydantic-20261221.md) · [PostgreSQL 实验](../../.scratch/task-data-model/effects_dbos.py)

**建议保留当前动态工具的业务回执。** 如果工作流能直接调用一个纯 SQL 事务，并且只有工作流恢复时才需要原结果，就可以让 DBOS 记这份结果。把同一个事务函数放进已有的工具步骤，恢复时却可能写两遍。

以“保存一份草稿”为例。草稿已经提交，进程还没向 DBOS 报告结果就被强停。第二个进程接手同一个工作流。下面用一行有自增 ID 的数据代表一次新建，按最终可见行数计数。

| 调用路径 | 强停后可见的记录 | 自动恢复后的累计写入 |
| --- | --- | --- |
| 工作流直接调 `ds.transaction`，在提交前强停 | 全部回滚 | 1 次，重新执行后提交 |
| 工作流直接调 `ds.transaction`，在提交后强停 | 业务行和 `datasource_outputs`，尚无 `operation_outputs` | 1 次，返回原 ID |
| 工作流先进入 `DBOS.step`，再调同一个 `ds.transaction`，提交后强停 | 只有业务行 | **2 次，返回第二个 ID** |
| 同上，同时在业务事务中按操作号保存首次结果 | 业务行和业务回执 | 1 次，返回原 ID |

实验用了真实 PostgreSQL 和 DBOS，工具、草稿和外部系统用[最小函数](../../.scratch/task-data-model/effects_dbos.py#L51-L129)模拟。**第二次写入出现在拿掉业务保护的对照组**。现有 OrchMesh 的[草稿和偏好保存](../../apps/server/src/orchmesh/platform/tools.py#L490-L502)已经把业务回执与写操作一起提交。

## 写到哪里才算完成

[官方事务示例][tx-doc]从工作流函数直接调用数据源事务。实查本机 DBOS Python 3.9.0，事务装饰器是 [`AsyncSQLAlchemyDatasource.transaction`][decorator]，`DBOS` 类上没有 `transaction` 方法。异步实现分三步。

1. **决定是否单独记结果。** [`run_tx_step_async`][enter] 用 [`ctx.is_workflow()`][ctx] 判断调用者。它要求有工作流且当前不在步骤里。条件成立时[分配一个步骤号][wrap]，先查系统步骤记录，缺失时再查数据源记录。进入已有步骤后这个条件为假，此时仍开启 SQL 事务，也仍会处理可重试的数据库错误，但不单独保存或复用事务结果。再套一层 [`@DBOS.step`][nested] 也会直接调用内部函数。
2. **一起提交。** 在直接调用路径，业务函数用 `ds.sql_session()` 读写。[DBOS 在同一事务里][atomic] 刷新 ORM 变更、序列化返回值、插入 [`datasource_outputs(workflow_id, step_id)`][ds-table] 并核对工作流执行权。若另一执行已提交同键记录，[本次事务回滚][conflict]，仍持有执行权才[重读已存结果][wrap]。因此同一事务的业务变化和成功结果共同生效。普通异常先回滚业务事务，异常结果[另开事务记录][ds-error]。
3. **补齐系统步骤。** 数据源事务返回后，外层[普通步骤][result]把结果写到 [`operation_outputs(workflow_uuid, function_id)`][system-table]。即使两张表在同一个库，也存在前者已提交、后者还没写的间隔。上表第二行正好停在这里。[工作流收尾][cleanup]会尝试清理已用数据源的临时结果，实测自动恢复完成后这张表为零行。业务上仍须查询的交付清单或核实凭据不能寄存在这里。

[项目启动代码](../../apps/server/src/orchmesh/platform/durable.py#L293-L316)把领取、发布、推进等待、停止结算、失败处理注册为数据源事务，隔离级别显式设为 `READ COMMITTED`。例如[发布一轮结果](../../apps/server/src/orchmesh/platform/durable.py#L84-L115)直接借用 `ds.sql_session()`。这些地方已经复用了上述能力。

**工具走另一条路径。** [OrchMesh](../../apps/server/src/orchmesh/platform/agent.py#L257-L284)把工具装进 `DynamicToolset`。Pydantic AI 2.83.0 [把工具配置交给 DBOS 后端][ai-config]，[把动态调用适配为步骤函数][ai-dynamic]，再[注册为 `DBOS.step`][ai-step]。[工具实测](../../.scratch/task-data-model/effects_ai.py)也观察到了动态调用里的非空 `step_id`。在该路径的 [`invoke`](../../apps/server/src/orchmesh/platform/agent.py#L167-L205) 里将 `service.db.sessions.begin()` 换成 `ds.transaction` 仍落在第三行。为省一份结果而改造整条工具注册路径，收益有限。

### 事务函数可能运行不止一次

[可重试错误][retryable]包括连接池超时、[部分连接故障][connection]、[序列化冲突和死锁][states]。数据源内部[退避后重新执行函数体][atomic]，这条路径独立于普通步骤的 `retries_allowed`。保证范围是同一事务的**提交效果**。即使数据库相同，另开连接提交的写入也在范围外。

[反例](../../.scratch/task-data-model/effects_dbos.py#L88-L124)先在当前事务插入一行，借独立事务模拟发送，再让 PostgreSQL 第一次抛出 `40001`。进程尚未强停时，主事务只留下 **1 行**，独立发送已有 **2 行**。试验主动构造错误码，没有制造真实并发冲突。把 HTTP、命令或文件写入移进 `ds.transaction` 会把它们暴露给数据库重试。

## 步骤号能识别哪一次调用

[`DBOS.workflow_id` 和 `DBOS.step_id`][id-doc] 能定位一次执行中的步骤。[步骤号按调用顺序分配][position]，不能从业务参数推出。系统库[检查工作流状态、位置和已存函数名][lookup]。名称不符会抛 `DBOSUnexpectedStepError`，相同名字下不比较这一次实参。写记录时还会[核对当前工作流执行权][owner]。该检查保护 DBOS 的记录，不能让远端撤回一笔已经接收的请求。

[实验](../../.scratch/task-data-model/effects_dbos.py#L221-L274)刻意违反[工作流确定性要求][determinism]，先完成 `send("saved", "A")`，强停后在相同位置调用相同函数并传入 B。工作流拿到 A，服务端仍只有 A 那一次。另一个步骤在独立提交后抛出可序列化的异常。工作流捕获它才强停，恢复时再次捕获原异常，服务端仍有一条已生效的记录。**已存异常说明调用者看到了失败，不能证明对方没有执行。**

OrchMesh 有三种需要分别判断的重复。

| 问题 | 可用的依据 | 限制 |
| --- | --- | --- |
| 工作流是否走回原步骤 | 工作流 ID、步骤位置与名称 | 依赖确定的流程。调整步骤顺序或持久重试配置要处理[版本切换](../development/task-runtime-v2.md#L85) |
| 是否同一次工具调用 | [任务、执行代次](../../apps/server/src/orchmesh/platform/coordination.py#L26-L47)、[模型步骤和调用号](../../apps/server/src/orchmesh/platform/agent.py#L171-L188)，命中时[核对工具和输入摘要](../../apps/server/src/orchmesh/platform/operations.py#L21-L50) | 已有系统检查点时工具函数可被跳过，业务检查保护实际重新进入函数的调用 |
| 新调用是否在重复一件结果未知的事 | [同任务已知悉的未知结果和同根 MCP 冲突](../../apps/server/src/orchmesh/platform/operations.py#L66-L155) | 按规定的范围和参数比较，只能发现一部分。成功后再发同样内容有可能是用户的第二次要求，不能一律去重 |

## 设置最多两次，为什么能发出四次

[步骤的异常重试][step-doc]、进程退出后的[工作流接管][recovery]和数据库内部重试相互独立。普通步骤默认不重试异常，但只要效果已经提交、[步骤结果尚未记录][result]，恢复后仍可能再运行。实验的 `ordinary` 关闭了异常重试，强停前后累计生效 **2 次**。

下面四组都设 `max_attempts=2`。第一次对方已接受，调用者故意抛出超时。第二次对方又接受，此时强停，DBOS 尚未记下第二次结果。括号里是 `(step_id, current_attempt)`，尝试号从零开始。服务端用独立事务分别统计收到的请求和生效的写入。

| 方式 | 强停前 | 接管后新增 | 总请求 | 总生效 |
| --- | --- | --- | ---: | ---: |
| 普通内存重试，无去重 | (1,0) (1,1) | (1,0) (1,1) | 4 | **4** |
| 持久重试，无去重 | (1,0) (3,1) | (3,1) | 3 | **3** |
| 持久重试，服务端按工作流 ID 和步骤号去重 | (1,0) (3,1) | (3,1) | 3 | **2** |
| 持久重试，服务端按稳定订单号去重 | (1,0) (3,1) | (3,1) | 3 | **1** |

普通重试[在内存里循环][ordinary]，只记最终结果。[持久重试][durable-doc]为每次尝试和退避[预留独立编号][reserve]。第 i 次尝试占 `base + 2i`，[失败与等待一起提交][sleep]。本例[接管后][durable]复用步骤 1 的失败记录和步骤 2 的等待截止时间，重做没有记录的步骤 3。若使用 `workflow_id/step_id` 作为服务端幂等键，第一次和第二次尝试已经是两个键。

最后一行依赖[模拟服务端](../../.scratch/task-data-model/effects_dbos.py#L51-L85)把唯一键和效果一起提交，重复请求取回原结果并校验输入。这个订单号只是例子。若依赖提供方的幂等键自动重试，须确认它的适用范围、有效期和冲突规则。当前 [MCP 调用](../../apps/server/src/orchmesh/platform/remote_tools.py#L167-L198)传入工具名与业务参数，没有通用的服务端去重承诺。即使提供方支持查单，也应先按原号核实。

## 没有回执时能推断什么

[两条工作流](../../.scratch/task-data-model/effects_dbos.py#L132-L156)都先提交意图，第一条在发送前停住，第二条在对方已提交、尚未记回执时停住。自动恢复后，两条都看到已有意图、结果为空，均返回 `unknown`，均未再发。真实效果分别是 **0 次和 1 次**。自动重发会重复第二条，宣称成功会误报第一条。多写一个“正在发送”状态也没有消除跨系统的间隔。

当前平台用[唯一索引](../../apps/server/src/orchmesh/storage.py#L440-L459)限制每个任务至多一条空回执，[同号重入会延期](../../apps/server/src/orchmesh/platform/operations.py#L116-L163)。[生成核实待办时](../../apps/server/src/orchmesh/platform/pauses.py#L111-L116)会重读已有回执。[晚到回执](../../apps/server/src/orchmesh/platform/operations.py#L166-L197)可按原操作的代次关掉尚未解决的核实项并唤醒任务。[用户先确认知悉](../../apps/server/src/orchmesh/platform/pauses.py#L204-L240)则会把未知结果写入同一字段，之后 `record` 命中已有结果会直接返回，**不会保存晚到的真实结果**。如果要支持事后对账，应让待办记录保留“人已知悉”，让操作记录能另存后来的事实。对已经交回模型的历史结果和已结束任务不做追改。

还有三种容易误用的[管理操作][management]。

- **取消后显式恢复。** [抢占式步骤](../../.scratch/task-data-model/effects_dbos.py#L179-L218)先完成独立写入再等待。取消后协程收到取消信号，操作已生效 1 次，步骤记录为零。实验主动调用 `resume_workflow_async` 后累计生效 2 次。DBOS [取消协程并等待清理][preempt]，[跳过被抢占步骤的结果保存][result]。OrchMesh 的[用户停止](../../apps/server/src/orchmesh/platform/lifecycle.py#L52-L78)另有撤销写权和清理流程，不能把管理恢复当作继续按钮。
- **回退后重做。** [`rewind_workflow_async`][rewind]保留工作流 ID 且丢弃指定位置起的记录。开头直接调用事务的工作流成功后，[实验主动回退到步骤 1](../../.scratch/task-data-model/effects_dbos.py#L275-L280)，累计出现第二行。带业务回执的对照仍只有原来一行。前面的正常恢复计数均在这次操作之前取得。
- **从步骤分叉。** 官方说明新工作流有新 ID，复制起点前的记录。按工作流 ID 生成的键会改变。此项只核对文档，没有实测分叉。

## 从头设计时，按结果的使用者删减

1. **只为工作流重放服务的纯 SQL 写入**，优先由工作流直接调 `ds.transaction` 或 `run_tx_step_async`。把授权、业务变更与所需返回值放进同一 `ds.sql_session()`。如果没有跨工作流重试、人工重做、独立查证或向其他业务流程提供凭证的要求，可以省掉专用操作行。保留[任务锁和授权](../../apps/server/src/orchmesh/platform/coordination.py#L60-L101)。
2. **当前动态工具中的纯 SQL 写入**，优先保留一次业务事务。可把读回执、核对输入、执行业务函数、保存结果收进一个共用函数。若已有不可变业务行按操作号唯一、能校验原输入并返回原结果，可直接用它充当凭证。[委派记录](../../apps/server/src/orchmesh/platform/coordination.py#L157-L239)已承担类似职责。仅靠[偏好的确定 ID](../../apps/server/src/orchmesh/platform/tools.py#L402-L428)遇到重复插入会产生冲突，读取[可继续编辑的草稿](../../apps/server/src/orchmesh/platform/tools.py#L384-L399)也未必找得回首次返回值。
3. **文件、命令和远程写入**，保留派发前意图与派发后事实。只在已证明可重试的操作上开启自动重试。[`present`](../../apps/server/src/orchmesh/platform/workspace_tools.py#L273-L305)另有语义，文件先落盘，[成功结算](../../apps/server/src/orchmesh/platform/lifecycle.py#L107-L123)才按[回执清单登记交付](../../apps/server/src/orchmesh/platform/artifacts.py#L36-L89)。若要合并记录，候选文件与已获下载权的区别仍需保留。不需要为此另建步骤日志或恢复队列。

以上为设计建议。本次没有替换平台实现。

## 复现

在仓库根目录，使用项目 Python 3.12 环境和 Docker 运行。

```sh
apps/server/.venv/bin/python -B .scratch/task-data-model/effects_dbos.py
```

[父进程](../../.scratch/task-data-model/effects_dbos.py#L370-L413)复用[临时数据库辅助程序](../../scripts/acceptance/postgres.py)，仅访问本机随机端口的一次性 PostgreSQL 16.10。第一个工作进程让 14 个工作流到达[指定停点](../../.scratch/task-data-model/effects_dbos.py#L35-L48)后向自身发送 `SIGKILL`，父进程核对退出码、待恢复状态、两张 DBOS 表与业务数据。[第二个工作进程](../../.scratch/task-data-model/effects_dbos.py#L251-L315)用相同执行器 ID 和应用版本启动，无 Conductor，靠 [`DBOS.launch()`][launch] 接管。自动恢复断言通过后才进行显式回退、取消及恢复。[最终计数](../../.scratch/task-data-model/effects_dbos.py#L318-L367)由父进程另查。取消测试可能打印预期的 `DBOSAwaitedWorkflowCancelledError`，以全部断言和父进程退出码 0 为准。

本次连续三次通过上述 DBOS 原语实验。独立提交用同一库的另一条连接模拟，未调用真实 MCP、模型、浏览器、KVM 或现有用户服务。源码链接固定到 [DBOS 3.9.0][release] 和 [Pydantic AI 2.83.0][ai-release] 的提交，文中引用的这两套 Python 源文件均与本地安装内容逐字节比对。在线手册可能随版本更新。

[release]: https://github.com/dbos-inc/dbos-transact-py/tree/685f5122431859a7440c8b77645224522d55deb8
[ai-release]: https://github.com/pydantic/pydantic-ai/tree/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7
[tx-doc]: https://docs.dbos.dev/python/tutorials/transaction-tutorial#how-datasource-transactions-work
[id-doc]: https://docs.dbos.dev/python/reference/contexts#step_id
[step-doc]: https://docs.dbos.dev/python/reference/decorators#step
[durable-doc]: https://docs.dbos.dev/python/tutorials/step-tutorial#durable-retries
[determinism]: https://docs.dbos.dev/python/tutorials/workflow-tutorial#determinism
[management]: https://docs.dbos.dev/python/tutorials/workflow-management#cancelling-workflows
[ai-config]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L228-L235
[ai-dynamic]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_operation_backend.py#L482-L513
[ai-step]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_operation_backend.py#L178-L210
[decorator]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_datasource.py#L591-L634
[enter]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_datasource.py#L442-L473
[ctx]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_context.py#L342-L349
[wrap]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_datasource.py#L560-L589
[nested]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_core.py#L3266-L3296
[atomic]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_datasource.py#L479-L559
[ds-table]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_schemas/datasource_database.py#L14-L30
[conflict]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_datasource.py#L398-L440
[ds-error]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_datasource.py#L383-L396
[result]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_core.py#L3003-L3067
[system-table]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_schemas/system_database.py#L117-L135
[cleanup]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_core.py#L934-L963
[retryable]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_datasource.py#L82-L94
[connection]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_utils.py#L220-L259
[states]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_datasource_postgres.py#L18-L27
[position]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_context.py#L244-L263
[lookup]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L4447-L4540
[owner]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L4214-L4240
[recovery]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_recovery.py#L14-L48
[ordinary]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_outcome.py#L312-L340
[reserve]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_core.py#L2665-L2701
[sleep]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L4290-L4320
[durable]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_core.py#L2867-L2916
[preempt]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_core.py#L2586-L2645
[rewind]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_dbos.py#L3674-L3708
[launch]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_dbos.py#L1227-L1241
