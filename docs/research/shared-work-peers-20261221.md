# Dask 和 Ray 怎样停止共享工作

2026-12-21 · [共享任务的归属与停止范围](shared-work-ownership-20261221.md) · [OrchMesh 协作模型](collaboration-model-20261221.md) · [Dask Distributed 2026.11.0](https://github.com/dask/distributed/tree/0d9f333af38537ee2284e7e2a45b669dc0cc48cd) · [Ray 2.61.0](https://github.com/ray-project/ray/tree/57eb4449db0fd947ffd304817e4e063bcf7adeb3)

采购助手 A 发起库存核对 C，核价助手 B 也要用 C。**如果用户希望停掉任一分支后 C 都能继续，最简单的办法是让主助手 R 一开始就创建 C。** 两个系统都能让多方共用一份计算，但“谁还需要结果”和“谁能停止工作”有不同答案。

| 操作 | Dask Distributed | Ray 普通任务 |
| --- | --- | --- |
| 取消一个依赖 C 的下游任务 | 其他客户端仍需要 C 时，C 继续。[调度器][d-cancel] | 另一个下游仍能得到结果。默认递归只查被取消任务提交的子任务。[查找子任务][r-children] |
| A 不再参与，B 还需要 C | 独立集群里 A 断开，B 已登记的需求仍在。[断开处理][d-close] | A 正常返回且进程存活，B 可以继续用 C。若对运行中的 A 调用 `ray.cancel(A)`，默认连它提交的 C 一起请求取消。[取消规则][r-api] |
| 直接取消 C | 两个客户端都已登记时，普通取消只让本端的 Future 失效。强制取消会波及另一端。[多客户端测试][d-test] | 借用结果引用的进程也可请求取消 C。取消生效后，其他人同样拿不到结果。[转交请求][r-forward]、[远程取消测试][r-remote] |

以下用临时环境实测两轮，每轮 Dask 9 例、Ray 8 例，结果一致。Python 3.12.15，包内版本号和提交标识与上方源码相符。C 启动时写一条临时记录，等放行后写结束标记并返回 42，下游对结果加 1。这组对照只运行自写探针，上游测试只读源码。临时探针已清理，下文保留环境、步骤和结果。未测多节点故障。OrchMesh 的服务实验见[六组停止场景](shared-work-ownership-20261221.md#同样停采购为什么结果不同)。

## Dask 怎样判断谁还需要 C

一个进程内的独立 `LocalCluster`，一个工作线程，两个 Client。A 先提交，C 开始后 B 用相同函数和参数提交。确认两端的键相同，调度器的 `who_wants` 里已有两方，再执行下列操作。上游[共享取消测试][d-test]在结果就绪后取消，这里把取消提前到了运行中。

- **释放和断开。** A 调用 `Future.release()` 或关闭 Client，登记数从 2 降到 1。B 收到 42。释放按本端引用计数，调度器还会检查需要 C 的下游任务 `waiters`。[引用计数][d-ref]、[释放条件][d-release]、[双客户端退出测试][d-disconnect]
- **普通取消。** A 调用 `cancel`，本端 Future 已取消。保留该对象，等调度器处理完请求再查，登记数仍是 2。B 收到 42。同一个 Client 对同一键拿到的两个 Future 共用状态，取消其一，两者都失效。只取消 B 创建的下游任务，A、B 都能拿到 C。[本端状态][d-state]、[取消入口][d-local]、[调度器判断][d-cancel]
- **强制取消。** A 指定 `force=True`，两端 Future 都取消，调度器中已找不到 C。随后放行，工作线程仍写出了结束标记。这里的强制指取消范围，已经执行的 Python 线程可以继续跑完。[工作线程状态][d-thread]
- **最后一个直接引用消失。** 另用一项工作占满线程，让 C 排队。两端释放后，若没有其他需求，C 就从队列消失。若有下游仍在等，C 继续，下游得到 43。改用 `fire_and_forget`，调度器代为登记需求，C 跑完后释放结果。[两种需求][d-demand]、[保留工作][d-fire]

## Ray 为何要分清父任务和所有者进程

在独立网络命名空间中启动单机 Ray，分配 3 个 CPU。父任务 A 调用 `C.remote()`，把返回的 `ObjectRef` 放进列表交给一个中转 Actor。驱动进程取出该引用，再提交依赖 C 的 B。这样 C 由 A 提交，B 由驱动进程提交。[返回引用的归属][r-owner]、[递归路径][r-recursive]

| 操作 | 实测结果 |
| --- | --- |
| C 和 A 都在运行，默认取消 A | 读取 A、C、B 都得到 `TaskCancelledError`。B 受影响的原因是输入 C 失败，B 不在 A 的提交树中。[下游测试][r-downstream] |
| 改为 `recursive=False`，或让 A 正常返回 | 前者只有 A 报取消，后者 A 成功。两次 C 都返回 42，B 返回 43 |
| 驱动进程直接提交 C 和两个下游，只取消一个下游 | 另一个仍返回 43。改让独立任务借用列表中的引用并执行 `ray.cancel(C)`，读取 C 和两个下游都报取消 |
| 驱动进程删除本地 C 引用并执行垃圾回收 | 已提交的下游拿到 43。另一次没有下游，已经启动的 C 仍写出结束标记。释放引用管理对象存储，不能据此断言计算已停止。[分布式引用][r-ref]、[回收条件][r-free] |
| 改由独立 Actor 提交 C，驱动进程拿到引用后终止该 Actor | 读取 C 得到 `OwnerDiedError`。保存引用没有转移所有权。[所有者退出测试][r-death] |

这里的 `ray.cancel` 都使用默认的 `force=False`。[Ray 的 `force=True`][r-api]会强制结束运行普通任务的工作进程。是否递归仍由 `recursive` 控制。

## 哪些规则适合 OrchMesh

1. **把创建方选对。** 现有[工作键与委派记录][m-delegate]允许多个调用方复用同一个 C，[停止范围][m-stop]沿创建树。R 提前创建公共工作，A 和 B 再分别申请复用并[领取][m-result]。若 A 先创建，用户停 A 会连带停止活动的 C，界面应提前列出 C 和受影响的 B。OrchMesh 的 B 仍能[读取取消结局并自行决定下一步][m-result]。Ray 实验中的 B 必须拿到 C 的数值才能计算，两者的失败传播不同。
2. **分清进程故障与业务停止。** Dask 能在工作节点丢失后重算一部分结果，调度器丢失会丢掉在途计算记录。Ray 能从副本或符合条件的任务重建数据，依赖所有者存活和重试额度。两者都不能凭一个引用恢复业务授权。OrchMesh 仍由数据库保存归属与待办，DBOS 接管原工作流。[Dask 故障边界][d-recovery]、[Ray 重建条件][r-recovery]、[平台接管][m-recovery]
3. **让领取者知道外部影响是否已核实。** Dask 的结束标记说明停止取结果后代码仍可能写入。OrchMesh 的[本地 MCP 实验][m-effect]也发现，调用已经发出，领取方只看到取消。建议单独提示未核实的操作，继续阻止自动重发。

[d-cancel]: https://github.com/dask/distributed/blob/0d9f333af38537ee2284e7e2a45b669dc0cc48cd/distributed/scheduler.py#L5758-L5801
[d-close]: https://github.com/dask/distributed/blob/0d9f333af38537ee2284e7e2a45b669dc0cc48cd/distributed/scheduler.py#L5954-L5972
[d-test]: https://github.com/dask/distributed/blob/0d9f333af38537ee2284e7e2a45b669dc0cc48cd/distributed/tests/test_client.py#L2475-L2500
[d-disconnect]: https://github.com/dask/distributed/blob/0d9f333af38537ee2284e7e2a45b669dc0cc48cd/distributed/tests/test_client.py#L2331-L2356
[d-ref]: https://github.com/dask/distributed/blob/0d9f333af38537ee2284e7e2a45b669dc0cc48cd/distributed/client.py#L1717-L1733
[d-release]: https://github.com/dask/distributed/blob/0d9f333af38537ee2284e7e2a45b669dc0cc48cd/distributed/scheduler.py#L3555-L3574
[d-state]: https://github.com/dask/distributed/blob/0d9f333af38537ee2284e7e2a45b669dc0cc48cd/distributed/client.py#L339-L347
[d-local]: https://github.com/dask/distributed/blob/0d9f333af38537ee2284e7e2a45b669dc0cc48cd/distributed/client.py#L2784-L2815
[d-thread]: https://github.com/dask/distributed/blob/0d9f333af38537ee2284e7e2a45b669dc0cc48cd/docs/source/worker-state.rst#L213-L222
[d-demand]: https://github.com/dask/distributed/blob/0d9f333af38537ee2284e7e2a45b669dc0cc48cd/distributed/scheduler.py#L1260-L1285
[d-fire]: https://github.com/dask/distributed/blob/0d9f333af38537ee2284e7e2a45b669dc0cc48cd/distributed/client.py#L6000-L6031
[d-recovery]: https://github.com/dask/distributed/blob/0d9f333af38537ee2284e7e2a45b669dc0cc48cd/docs/source/resilience.rst#L31-L76
[r-api]: https://github.com/ray-project/ray/blob/57eb4449db0fd947ffd304817e4e063bcf7adeb3/python/ray/_private/worker.py#L3506-L3533
[r-owner]: https://github.com/ray-project/ray/blob/57eb4449db0fd947ffd304817e4e063bcf7adeb3/src/ray/core_worker/task_manager.cc#L415-L443
[r-children]: https://github.com/ray-project/ray/blob/57eb4449db0fd947ffd304817e4e063bcf7adeb3/src/ray/core_worker/task_manager.cc#L2041-L2051
[r-recursive]: https://github.com/ray-project/ray/blob/57eb4449db0fd947ffd304817e4e063bcf7adeb3/src/ray/core_worker/core_worker.cc#L2881-L2897
[r-forward]: https://github.com/ray-project/ray/blob/57eb4449db0fd947ffd304817e4e063bcf7adeb3/src/ray/core_worker/core_worker.cc#L2787-L2829
[r-remote]: https://github.com/ray-project/ray/blob/57eb4449db0fd947ffd304817e4e063bcf7adeb3/python/ray/tests/test_cancel.py#L425-L457
[r-downstream]: https://github.com/ray-project/ray/blob/57eb4449db0fd947ffd304817e4e063bcf7adeb3/python/ray/tests/test_cancel.py#L240-L257
[r-ref]: https://github.com/ray-project/ray/blob/57eb4449db0fd947ffd304817e4e063bcf7adeb3/doc/source/core/scheduling/memory-management.md#L38-L40
[r-free]: https://github.com/ray-project/ray/blob/57eb4449db0fd947ffd304817e4e063bcf7adeb3/src/ray/core_worker/reference_counter.cc#L752-L788
[r-death]: https://github.com/ray-project/ray/blob/57eb4449db0fd947ffd304817e4e063bcf7adeb3/python/ray/tests/test_reference_counting_2.py#L281-L317
[r-recovery]: https://github.com/ray-project/ray/blob/57eb4449db0fd947ffd304817e4e063bcf7adeb3/doc/source/core/fault-tolerance/objects.md#L10-L44
[m-delegate]: ../../apps/server/src/orchmesh/platform/coordination.py#L157-L239
[m-stop]: ../../apps/server/src/orchmesh/platform/lifecycle.py#L52-L87
[m-result]: ../../apps/server/src/orchmesh/platform/coordination.py#L251-L288
[m-recovery]: ../development/task-runtime-v2.md#L102-L106
[m-effect]: collaboration-experiments-20261221.md#创建方停止前已经产生外部影响
