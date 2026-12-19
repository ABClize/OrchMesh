# Task 的开源复用边界

2026-12-20 · 对照 OrchMesh `79919a2`、[多智能体协作提案](../architecture/multi-agent-collaboration.md)和 [Task 数据模型与事务边界](../architecture/task-data-and-transactions.md)。本次核对了上游源码，在隔离环境运行了文末的小实验。未接入应用或启动 LangGraph、Temporal 服务。

**在 DBOS 与 Pydantic AI 候选组合之外，建议暂不引入其他编排库。** Python 标准库能检查等待环、在本机发布完整文件。测试阶段可用 Hypothesis 生成故障顺序。保留[现有 Task 与工作流同事务入队](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L508-L546)。平台仍需判断哪些待办属于同一次暂停，停止有没有先于交付生效，哪一版成果可以给谁看。

## 可以直接拿来用

### 用 graphlib 检查整批等待

[当前登记函数](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/protocol.py#L241-L311)手写了逐项查环，图中只有显式等待。A 创建 C，C 等 B，B 再等 A，直到 A 收尾才发现循环。[已有实验](collaboration-recovery-20261219.md#L19-L31)复现了这个顺序。

建议在同一根任务锁内验权，先结算已满足的批次，合并活动父子收尾义务、仍阻塞的等待和本批拟新增的关系。只调用 [`TopologicalSorter.prepare()`](https://docs.python.org/3.12/library/graphlib.html#graphlib.TopologicalSorter.prepare) 检查一次，通过后在该事务内保存整批。调度仍归 DBOS。

```python
from graphlib import TopologicalSorter

# 键是等待者，值是必须先结束的任务集合。
TopologicalSorter({"C": {"B"}, "B": {"A"}}).prepare()              # 通过
TopologicalSorter({"C": {"B"}, "B": {"A"}, "A": {"C"}}).prepare()  # CycleError
```

异常的 [`args[1]`](https://github.com/python/cpython/blob/v3.12.15/Lib/graphlib.py#L26-L36) 给出一条环，按「先结束者 → 后结束者」排列。展示「谁在等谁」时反向读取并过滤未授权任务。**只在查环时合并边**，持久化按任务、暂停点和调用号区分批次。首版每批保存独立的目标数组，将来拆行可按 `(wait_id, dependency_id)` 唯一约束。若 A 等 B 或 D 任一结束，B 又等 A，D 可独立结束，按全部前驱建图会误拒。这符合[首版保守策略](../architecture/multi-agent-collaboration.md#L106)，需要精确判断任一满足时再单独实现。

### 用 os.link 防止本地交付覆盖

[现有 publish](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L68-L103) 锁住 Task 后，[capture](../../apps/server/src/orchmesh/platform/artifacts.py#L29-L62) 读取沙盒并直接向正式路径写入。进程中途退出可能留下半个文件，重试发现内容不同会报错。建议保留现有摘要校验和归属字段，把字节准备移到事务外。

1. 在平台独占、支持硬链接的同一文件系统内，把已确认的文件快照复制到私有临时文件，写完并同步、关闭。用 [`os.link`](https://github.com/python/cpython/blob/v3.12.15/Modules/posixmodule.c#L4153-L4195) 建立按版本区分的正式路径。已存在时核对摘要与大小，相同才复用。删除临时名并[同步目录](https://man7.org/linux/man-pages/man2/fsync.2.html)。[硬链接共享文件内容且不会覆盖既有路径](https://man7.org/linux/man-pages/man2/link.2.html)，严禁直接链接仍可写的沙盒文件。
2. 按[停止与交付约束](../architecture/multi-agent-collaboration.md#L177-L179)在短事务内复核停止意图、执行代次和授权，提交结果、会话终点、文件版本引用、终态及受影响的待办与通知。用户仅能通过已提交且获授权的引用读取。文件系统与数据库独立提交。事务失败留下的孤立文件延后核对回收，避开仍在进行的发布。

## 哪些方案只借鉴设计

| 方案与许可证 | 源码能确认的行为 | OrchMesh 的取舍 |
| --- | --- | --- |
| LangGraph 1.3.5 · [MIT](https://github.com/langchain-ai/langgraph/blob/1.3.5/libs/langgraph/LICENSE) | [并行中断按 ID 回填](https://docs.langchain.com/oss/python/langgraph/interrupts#handling-multiple-interrupts)。同一节点内则[从头重跑](https://github.com/langchain-ai/langgraph/blob/1.3.5/libs/langgraph/langgraph/types.py#L985-L998)，按[调用顺序](https://github.com/langchain-ai/langgraph/blob/1.3.5/libs/langgraph/langgraph/types.py#L1092-L1121)取已有答案 | 将 [Task.questions](../../apps/server/src/orchmesh/storage.py#L217-L233) 拆为按 `(task_id, pause_id, call_id)` 定位的待办。题面、期限、解答和等待快照随待办保存。按原调用号组装结果，通知到达时[重新核对业务事实](https://docs.langchain.com/oss/python/langgraph/interrupts#when-approval-lives-outside-the-graph)。不引入图重放 |
| PostgresSaver 3.3.0 · [MIT](https://github.com/langchain-ai/langgraph/blob/checkpointpostgres==3.3.0/libs/checkpoint-postgres/LICENSE) | [表键](https://github.com/langchain-ai/langgraph/blob/checkpointpostgres==3.3.0/libs/checkpoint-postgres/langgraph/checkpoint/postgres/base.py#L50-L79) 区分线程、检查点、通道版本和中间写入。[同步](https://github.com/langchain-ai/langgraph/blob/checkpointpostgres==3.3.0/libs/checkpoint-postgres/langgraph/checkpoint/postgres/__init__.py#L45-L88)与[异步](https://github.com/langchain-ai/langgraph/blob/checkpointpostgres==3.3.0/libs/checkpoint-postgres/langgraph/checkpoint/postgres/aio.py#L50-L93)构造器可传连接，`from_conn_string` 会另开自动提交连接 | 可借鉴大对象与版本引用分离。连接串相同不保证共用事务。即使手工传入连接，图检查点也没有替应用判断答题资格、停止或成果归属。单用 Saver 不会启动工作流，接入完整中断恢复才会多出一套执行进度 |
| Temporal Python SDK 1.38.0 · [MIT](https://github.com/temporalio/sdk-python/blob/1.38.0/LICENSE) | [Update](https://github.com/temporalio/sdk-python/blob/1.38.0/temporalio/client/_workflow.py#L909-L935) 可指定请求 ID，区分已受理和处理完成。[Update-With-Start](https://github.com/temporalio/sdk-python/blob/1.38.0/temporalio/client/_impl.py#L1059-L1104) 将启动与更新组装为一次服务调用，未传入业务数据库连接 | 回答成功仅代表已受理，其他待办可能仍在等。给[现有答题接口](../../apps/server/src/orchmesh/main.py#L612-L659)接回[已验证的同事务通知](collaboration-recovery-20261219.md#L11-L17)。Temporal 的组合调用无法把本地答案写入一起提交。只在整体替换 DBOS 时考虑 |
| transitions 0.9.3 · [MIT](https://github.com/pytransitions/transitions/blob/0.9.3/LICENSE) | [默认启用](https://github.com/pytransitions/transitions/blob/0.9.3/transitions/core.py#L510-L517)任意来源的[自动跳转](https://github.com/pytransitions/transitions/blob/0.9.3/transitions/core.py#L852-L863)。[先修改内存状态再运行回调](https://github.com/pytransitions/transitions/blob/0.9.3/transitions/core.py#L275-L291)，后续抛错不会自动撤销状态 | 可关掉 `auto_transitions` 做纯规则校验。对[现有转换表](../architecture/task-state-machine.md#L58-L76)，直接用枚举和允许边即可。停止与交付互斥仍靠数据库。禁止用回调失败触发第二次结算，避免[投影失败覆盖成功](collaboration-recovery-20261219.md#L33-L37) |

## 隔离实验与可复用测试

在 CPython 3.12.15（[PSF 许可](https://github.com/python/cpython/blob/v3.12.15/LICENSE#L74-L120)）下，上述两张图分别通过和报环，`any` 反例也报环。另用两个线程各写不同的私有文件，同步后同时链接到同一目标。64 轮均只有一次建立成功，目标内容与胜者一致。未模拟掉电、网络盘或跨数据库提交。给 transitions 的 `after` 回调注入异常，捕获后内存状态仍为 `done`。

测试依赖优先选 [Hypothesis 6.177.1](https://github.com/HypothesisWorks/hypothesis/blob/v6.177.1/hypothesis/LICENSE.txt)（MPL-2.0）。本次用 [`find`](https://github.com/HypothesisWorks/hypothesis/blob/v6.177.1/hypothesis/src/hypothesis/core.py#L2551-L2599) 对照两种内存模型。两个批次共享同一对等待者和目标，一边以批次集合为准，另一边用单个标志模拟[当前联合主键](../../apps/server/src/orchmesh/storage.py#L323-L328)。生成最多 12 个操作，得到三步反例「登记 A → 登记 B → 清理 A」。此时 B 仍有效，共享标志却已消失。真实数据库路径见[既有实验](collaboration-recovery-20261219.md#L19-L29)。

后续可用 [RuleBasedStateMachine](https://hypothesis.readthedocs.io/en/latest/stateful.html) 生成重复答题、旧通知、先停后交付等顺序，[每步检查](https://github.com/HypothesisWorks/hypothesis/blob/v6.177.1/hypothesis/src/hypothesis/stateful.py#L1193-L1210)同一待办最多一份有效答案、同一暂停最多续跑一次、已提交终态不可覆盖。真实锁竞争仍需用两个独立数据库连接控制先后顺序。

<details>
<summary>在临时目录复现等待批次的三步反例</summary>

```bash
uv run --isolated --no-project --python 3.12 --with hypothesis==6.177.1 python - <<'PY'
from hypothesis import find, settings, strategies as st

def lost_wait(ops):
    batches, pair = set(), False
    for op in ops:
        if op in ("a", "b"):
            batches.add(op)
            pair = True
        elif op == "clear_a" and "a" in batches:
            batches.remove("a")
            pair = False
    return bool(batches) and not pair

ops = st.lists(st.sampled_from(["a", "b", "clear_a"]), max_size=12)
print(find(ops, lost_wait, settings=settings(derandomize=True, database=None)))
PY
```

</details>
