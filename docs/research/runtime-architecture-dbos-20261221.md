# 智能体运行时可以省掉哪些 DBOS 包装

2026-12-21 · [运行架构](../architecture/agent-platform-v2.md) · [独立探针](../../.scratch/task-data-model/runtime_dbos.py) · 基线 [OrchMesh b1f4b5f](https://github.com/ABClize/OrchMesh/tree/b1f4b5f2c13c865261e9ebaed457e81fde42eecf)

**保留三种工作流，删掉两层包装和应用的全局服务查找。** 每项任务有一个 `execute_task`，其中每轮 `run_agent_turn` 可以包含多次模型请求和工具调用。用户要求停止时单独入队一个 `close_tasks`。最值得先删的是 `cancel_workers`。少包一层，取消和步骤结果反而能一起提交。

可以用一次停止来理解这三个职责。用户点停止，平台马上撤销本次任务的写权。DBOS 随后取消相应程序。这时模型可能还在关闭网络连接，虚拟机也可能还活着。等本机轮次退出、核实虚拟机释放后，平台才将任务记为已取消。[本次实验](../../.scratch/task-data-model/runtime_dbos.py#L234-L270)特意让模型停在退出途中，观察到了这个时间差。

| 现有位置 | 从空库设计时的选择 | 必须保留的能力 |
| --- | --- | --- |
| [启动时赋值的七个全局变量](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/durable.py#L22-L28)和 [runtime.py](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/runtime.py) | 启动时用一个注册函数绑定本进程的服务、数据源和 Agent | 保证一个进程只有一个运行实例。恢复时重新注册相同名字 |
| [任务与轮次](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/durable.py#L146-L209) | 保留两个工作流。预览的设置、清除可并入普通的轮次发布函数 | 让已完成的模型轮次可以直接重放返回值。模型名额在保存工作区之前归还 |
| [停止流程](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/durable.py#L273-L290) | 保留独立清理工作流，直接调用 DBOS 批量取消。单进程可把 `drained` 的轮询并入 `seal_once` | 取消范围、轮次退出、虚拟机释放和业务结算分别核实 |
| [开始、发布、读取待办和结束事务](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/durable.py#L293-L305) | 将装饰器直接放在注册函数内的异步函数上，省去第二套函数别名 | 每笔事务仍独立提交。等待、模型调用、虚拟机操作在事务外 |

[上一轮实验](task-workflow-agent-run-20261221.md#L162-L181)已经证明了内联超时轮次会破坏跨天恢复。[人工介入](human-interaction-dbos-20261221.md#L46-L54)验证了普通步骤收到取消后仍可继续，[工具回执](tool-effects-dbos-20261221.md#L67-L77)验证了抢占无法撤销外部写入。下面只补上启动、退出和接管的缺口。

## 启动时绑定一次，恢复时重新绑定

[现有启动代码](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/durable.py#L293-L331)先把 `Tasks` 放进全局变量，再把数据源、模型和五个事务函数写回模块。DBOS 恢复时需要在当前进程的注册表里[找到同名函数][lookup]。因此可以在启动时定义少量有名字的异步入口，让它们直接引用本进程的对象。业务函数继续留在原模块，避免把整个运行时塞进一个嵌套函数。

1. 在 [FastAPI lifespan](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/main.py#L123-L138) 持有数据目录锁，初始化历史库和 HTTP 客户端。用现有业务引擎创建 `AsyncSQLAlchemyDatasource`。DBOS [拒绝在启动后注册数据源][registry]。
2. 构造 DBOS 实例，调用一次 `register(service, ds)`。在里面构造带 `DBOSDurability` 的 Agent，注册事务、步骤和工作流。把服务直接传给模型解析、工具和[流式预览](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/transcript.py#L223-L245)回调。工作流参数只带任务号、写权凭据、答复等可恢复数据。不要把连接、信号量或 HTTP 客户端塞进轮次快照。[Pydantic AI 手册][ai-doc]和[绑定源码][ai-bind]说明了构造 Agent 时注册持久操作的原因。
3. 在服务所在的事件循环里调用 `DBOS.launch()`。按现有顺序同步创建客户端，再等待队列注册。DBOS [在启动时选定事件循环][loop]，出队时把[异步工作流提交到该循环][async]。不要顺手把启动挪到线程池，探针会核对模型和启动代码使用同一个循环。
4. 仅已取得运行权的实例负责关闭 DBOS 和本机资源。若所有装饰器都在启动时重建，可在关闭时用 `destroy_registry=True`。探针在同一进程、同一循环里完整销毁并重建成功。尚有只在模块首次导入时执行的装饰器时，清空注册表会一并丢掉那些入口。[官方生命周期][launch]和[销毁源码][destroy]都说明默认保留注册表。

### 哪种注册方式可用

| 做法 | 结果 |
| --- | --- |
| 工厂内的 `@DBOS.workflow(name="execute_task") async def ...` | [实测通过](../../.scratch/task-data-model/runtime_dbos.py#L90-L190)。用现有形式的[按名字事务入队](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/dispatch.py#L21-L41)，重启重新创建闭包，已提交的结果沿用旧记录，未完成的步骤使用新进程的资源 |
| 直接把绑定方法交给 `DBOS.workflow(name=...)(worker.run)` | 实测装饰时抛 `AttributeError`。[包装器][wrapper]会给目标函数写入 `__orig_func`，普通绑定方法不接受这个属性 |
| 使用 [DBOSConfiguredInstance][configured] | 官方支持。需在启动前创建命名实例，事务入队要带 [class_name 和 instance_name][instance-args]，恢复时[按类名和实例名查找][instance]。当前只有一套服务，闭包无需这些额外参数 |
| 工厂里省略注册名 | [工作流][name]和[数据源事务][tx-name]默认取 `__qualname__`，会带上外层函数和 `<locals>`。移动函数会改变名字。显式命名可以让重构与执行协议分开处理 |

还要保留 `bind` 原来承担的进程互斥。DBOS [本身是进程单例][destroy]，同一模块[重复注册同名工作流会警告并覆盖][registry]。建议在 lifespan 入口用进程内非阻塞互斥锁，持有者负责启动和关闭，启动失败也要释放。现有目录锁保护同一个数据目录，两个不同目录不能靠它互斥。这个选择只解决实例所有权，不能让多进程安全共享同一套 VM。

## 为什么应在工作流中直接调用批量取消

[平台停止事务](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/lifecycle.py#L52-L78)沿创建树撤销写入代次，再用同一连接把 `close/<task_id>` 入队，传入叶子优先的任务列表。DBOS 的[级联查询][children]只追踪工作流父子关系。独立委派的 Task 还要由平台选出，`cancel_children=True` 才能继续覆盖各 Task 正在跑的轮次。

**清理不能挂在被取消的任务下面。** [反例](../../.scratch/task-data-model/runtime_dbos.py#L182-L189)让父工作流调用清理子工作流，子工作流递归取消父工作流，DBOS 抛出 `ValueError`。级联最终会取消调用者自己，[源码明确拒绝这种情况][self]。被取消工作流的 `finally` 也不能保证运行新的持久步骤，DBOS [检查步骤时会先判断取消状态][check]。进程被强杀更没有机会执行本地清理。

**可以删除 `@DBOS.step() cancel_workers`。** 在 `close_tasks` 工作流体内直接调用 `await DBOS.cancel_workflows_async(tids, cancel_children=True)`。对当前未分片的 PostgreSQL，[取消接口][cancel]会调用[内置步骤包装][write]，把[级联更新][cascade]和[步骤记录][atomic]放在同一事务中。已经在一个步骤内部时，这次管理调用走独立事务，外层步骤稍后再保存结果。

| [事务对照](../../.scratch/task-data-model/runtime_dbos.py#L309-L331) | 清理流的第一步 | 取消记录和步骤记录的 PostgreSQL 事务号 |
| --- | --- | --- |
| 直接调用 | `DBOS.cancelWorkflow` | 相同 |
| 保留现有外层步骤 | `cancel_workers` | 不同 |

实验比较的是被取消工作流状态行与清理流步骤行的 [xmin][xmin]。现有包装在两次提交之间崩溃可能让取消再次执行。DBOS 会跳过已经取消的目标，这里能省去一个中断点。**业务撤权与清理入队**仍是先前的事务，**最终业务结算**仍是后续的事务。

## 用一次本机退出信号代替每秒查一次

[现有运行配置](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L250-L268)允许抢占模型步骤。DBOS 的[抢占实现][preempt]会取消步骤协程并等它清理完毕。发出[取消命令][cancel-doc]的另一个工作流只等数据库更新完成。[探针](../../.scratch/task-data-model/runtime_dbos.py#L61-L84)让Pydantic AI 的本地测试模型 [FunctionModel][model] 收到取消信号后暂缓退出。此时父、子工作流都已标成 `CANCELLED`，本机仍在执行退出代码。

可把 [active_runs](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/tasks.py#L17-L24) 从集合改成 `dict[str, asyncio.Event]`。取得模型名额后登记事件，轮次最外层 `finally` 里移除事件并调用 `set()`。单个 Task 同时只能有一个活动轮次，登记时要防止覆盖。管理页和观测代码仍可按键检查成员，直接对集合调用 `add` 的测试夹具要同步改。

```python
# 仅在停止路径执行，位于 seal_once 这个 DBOS 步骤内部
if token is None and (done := app.active_runs.get(tid)):
    await done.wait()
return await app.sandboxes.release(tid, token, save=save)
```

这段[本地等待](../../.scratch/task-data-model/runtime_dbos.py#L135-L175)发生在取得沙盒锁和开启 SQL 事务之前。工作流不按内存状态改变步骤顺序。正常发布仍用原有 `Claim`。无法确认虚拟机退出时仍按[原有逻辑](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/durable.py#L118-L136)退避重试，等[真实释放证据](../../apps/server/src/orchmesh/platform/sandboxes.py#L273-L330)提交后才能[确认停止](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/lifecycle.py#L90-L131)。本地事件只代表轮次退出，清理代码永远不返回时任务仍应显示停止中。

| [中断位置](../../.scratch/task-data-model/runtime_dbos.py#L234-L303) | 实测结果 |
| --- | --- |
| 还在等模型名额 | 停止先完成。之后才获得名额的协程被 DBOS 挡在 `read_turn` 之前，未执行读取或模型调用。首个步骤前不能加入有外部影响的动作 |
| 模型已经收到取消，清理尚未结束 | 同进程的清理流保持 `PENDING`，未开始模拟释放。放行后才完成 |
| 清理流正在等退出信号，进程被 `SIGKILL` | 匹配身份的进程重新进入尚未完成的 `seal_once`。旧协程已经消失，新进程可直接核实资源。清理流最终只有取消、模拟释放、模拟结算三个步骤 |
| 让另一个运行中的进程单独执行清理 | **反例**。B 的本地表为空，模拟结算已经完成时 A 的模型还没退出。当前的集合轮询也只能看到本机。不能把这个方案扩展为多副本退出证明 |

## 接管需要满足什么条件

无 Conductor 的本地模式下，[启动恢复][startup]按应用、执行器和应用版本[查找 PENDING][pending]，重新放进[原队列或内部队列][requeue]，由队列[按版本领取][dequeue]。这和新任务能否成功入队是两项独立检查。

探针强杀 `worker-a/v1` 后，留下两个任务工作流、一个未完成轮次和一个清理工作流。[异进程和同进程重启对照](../../.scratch/task-data-model/runtime_dbos.py#L278-L303)得到以下结果。

| 新进程中的配置 | 结果 |
| --- | --- |
| `worker-b/v1` | 能跑新任务，旧的 4 条仍在等待接管 |
| `worker-a/v2` | 能跑新任务，旧的 4 条仍在等待接管 |
| `worker-a/v1` | 旧的 4 条全部完成。已返回的模型调用累计 1 次，中断在模型内部的调用累计 2 次 |

[显式恢复指定执行器][manual]另有入口，扫描时没有传版本过滤，重新入队也不会改写原版本。不能用它来跳过执行协议变更。固定工作流名仍需配合兼容的步骤顺序、返回类型和配置。若切换现有服务，直接取消会改变已记录的步骤名，删除轮询会改变步骤序号，按[运行手册](../development/task-runtime-v2.md#L39-L85)先排空并切换版本。

## 复现与范围

```sh
apps/server/.venv/bin/python -B .scratch/task-data-model/runtime_dbos.py
```

[脚本](../../.scratch/task-data-model/runtime_dbos.py#L383-L435)复用[临时 PostgreSQL 辅助程序](../../scripts/acceptance/postgres.py)，只访问新建的 PostgreSQL 16.10 容器。本次在 Python 3.12、DBOS 3.9.0、Pydantic AI 2.83.0 下连续三次通过，Ruff 与 Pyright 检查通过。预期有 `DBOSAwaitedWorkflowCancelledError` 日志，种子进程按计划被强杀，以父进程的退出码和全部断言判断。这里用表记录模拟释放和结算，未运行 OrchMesh 服务、真实模型、BoxLite、浏览器或既有数据库。生产环境的停止、重复停止、虚拟机启动中断和服务关闭仍需另做验收。

源码链接固定到 [DBOS 3.9.0][release] 和 [Pydantic AI 2.83.0][ai-release]。本次将本地安装的 10 个 DBOS 源文件和 3 个 Pydantic AI 源文件与这两个提交的 Git blob 逐个核对，结果相同。在线手册可能随发布变化。

[release]: https://github.com/dbos-inc/dbos-transact-py/tree/685f5122431859a7440c8b77645224522d55deb8
[ai-release]: https://github.com/pydantic/pydantic-ai/tree/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7
[ai-doc]: https://pydantic.dev/docs/ai/harness/dbos/
[ai-bind]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L223-L266
[lookup]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_core.py#L1501-L1512
[registry]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_dbos.py#L373-L415
[loop]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_event_loop.py#L90-L130
[async]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_core.py#L1627-L1662
[launch]: https://docs.dbos.dev/python/reference/dbos-class#destroy
[destroy]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_dbos.py#L850-L897
[wrapper]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_core.py#L2212-L2234
[configured]: https://docs.dbos.dev/python/reference/decorators#dbosconfiguredinstance
[instance-args]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_enqueue_options.py#L209-L219
[instance]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_core.py#L1571-L1583
[name]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_core.py#L2473-L2485
[tx-name]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_datasource.py#L97-L104
[children]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L7844-L7855
[self]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L206-L221
[check]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L4494-L4513
[cancel]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_dbos.py#L3161-L3188
[write]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_dbos.py#L313-L343
[cascade]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L2053-L2121
[atomic]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L8705-L8738
[xmin]: https://www.postgresql.org/docs/16/ddl-system-columns.html
[preempt]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_core.py#L2586-L2647
[startup]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_dbos.py#L1227-L1241
[pending]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L3977-L4013
[requeue]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L6805-L6838
[dequeue]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_sys_db.py#L6382-L6398
[manual]: https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_recovery.py#L50-L72
[model]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/models/function.py#L112-L191
[cancel-doc]: https://docs.dbos.dev/python/reference/contexts#cancel_workflows_async
