# 多智能体协作实验记录

2026-12-21 · [结论与设计](collaboration-model-20261221.md) · [第三方源码对照](collaboration-peer-systems-20261221.md) · 基线 [OrchMesh b1f4b5f](https://github.com/ABClize/OrchMesh/tree/b1f4b5f2c13c865261e9ebaed457e81fde42eecf)

## 先看验证范围

| 层次 | 实际运行 | 限制 |
| --- | --- | --- |
| 依赖源码 | 固定提交 [Pydantic AI 2.83.0 与 Harness 0.83.0](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pyproject.toml)、[DBOS 3.9.0](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/pyproject.toml) | 上游归档对应的三个 Python 包与本地安装目录逐文件比对一致，忽略 `__pycache__`。T3 Code 和 Orca 只读源码 |
| 子助手 API | 真实 Pydantic AI、Harness、本地 FunctionModel、DBOS、临时 SQLite | 同进程 fork 重放。未模拟进程故障或接入工作区 |
| 关系和权限 | 四个非根节点的 Python 穷举，平台 pytest、临时 SQLite、模拟通知 | 验证规则和读写边界，不能证明分布式执行顺序 |
| 服务级对照 | FastAPI、PostgreSQL 16.10、DBOS、Harness、脚本化模型 HTTP 服务。外部操作案例使用本地 MCP SDK 服务 | 真实中断应用进程，整体接管案例还强制重启临时 PostgreSQL。无用户数据、真实模型费用、VM、浏览器或多副本测试 |

## 1. 官方任务控制能否直接接管协作

[探针](../../.scratch/task-data-model/harness_delegation_probe.py)使用一个报价助手，比较普通运行和当前 DBOS 顺序执行模式。

| 试验 | 观察 |
| --- | --- |
| 普通模式，子模型保持运行 | 父助手收到派工回执后发起强制取消。子模型中断，状态为 cancelled |
| DBOS 模式，同样要求后台执行 | 收到降为前台的警告，父助手拿到结果后再请求取消，返回已完成。这里只测父模型拿号后的操作 |
| 同一提示、两个不同工具调用号 | 两个不同任务号、两次实际执行、两条委派步骤。子助手两次都收到传入的父依赖标记 |
| 从已记录的步骤重放 | 未增加子模型执行次数。重放同一次调用和合并两次相似工作是两个能力 |
| 同一工作流、Agent、会话号和完整消息历史，开启第二个 Run | 新一轮任务列表为空，旧任务号查询返回 Unknown task。第一轮尝试恢复或给持久子任务发消息也被拒绝 |

对照[上游 DBOS 测试](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/tests/harness/sub_agents/test_dbos.py#L136-L228)、[后台模式](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L604-L641)和[管理器生命周期](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_capability.py#L849-L868)。本实验不能推断 DBOS 无法从外部取消整个工作流。

## 2. 工作键、领取和停止

[复用测试](../../.scratch/task-data-model/reuse_contract.py)在原版和实验副本都通过。它记录现有行为，其中有些正是建议改变的地方。

- A 首次调用后重放同一调用，返回相同回执。B 指定同一个工作键和原文，但将默认版本改成显式指定相同实际版本，发生 409。给任务文本加一个句号也发生 409。保持原文但换键则会创建另一个目标。
- C 成功后 A 领取，B 还没有委派关系，读取被拒绝。B 随后用两个不同调用号复用 C。停止 A 后，B 仍能两次读取同一份已交付结果。最后 C 有三条调用记录，首次领取记录归属于两个不同调用方，各一次。
- [共享协作验收](../../scripts/acceptance/collaboration.py)在原版和两项原型同时启用时均通过。单个模型名额下，停止复用方让创建方和共享任务继续。重启后回答原问题，`any` 与 `all` 两张快照不同，共享问题只提出一次。

### 创建方停止前已经产生外部影响

[取消探针](../../.scratch/task-data-model/collaboration_cancel.py)让 R 委派 A、B，两者复用 C。外部服务在本地列表写入一次调用标记，暂扣响应。应用在收到回执前被强制终止。释放响应并重启应用，C 进入核实等待。此时停止 C 的创建方，另一个调用方领取结局，并试图换工作键提交同一份工作。

| 检查点 | 原版和两项原型同时启用时的共同表现 |
| --- | --- |
| 工作范围 | 创建方与 C 结局均为 cancelled。另一调用方和 R 正常完成 |
| 操作与待办 | 远端仅收到一次。`task_operation.receipt` 为空，核实待办以 cancelled 关闭，换键重派被拒绝 |
| 复用方读到的交付信息 | `status=cancelled`、`error=null`、`artifacts=[]`。缺少未确认影响的说明 |
| 结论 | 拦截重复发送仍然有效。领取者无法从这份结果推断外部操作是否发生。需要独立显示风险 |

本试验只覆盖同一根任务内可识别的相同操作。不能据此推断改写参数、换连接或新开根任务也能识别等价影响。外部服务是脚本化测试端点，未产生真实物流业务。

## 3. 允许有出口的等待

[离线模型](../../.scratch/task-data-model/wait_relations.py)对照“穷举全部合法结束顺序”和“固定申请者后反复求出其余可先结束的任务”。覆盖三种创建树，四个非根节点，外部输入最终可用。原有状态本身可解，每个同伴至多一组未决等待，申请者新增一到两组，不含自己和祖先。

- 6,591 个基础状态，337,958 组候选，原型与穷举结果一致。
- 按原先扁平查环规则可达的无环基础状态中，有 49,663 组候选可全部满足。其中 30,816 组会被保守规则至少拒绝一项。枚举刻意构造边界，不代表用户遇到误判的概率。
- [查环实验差异](../../.scratch/task-data-model/wait-admission-experiment.diff)带 5 个专门测试。只加测试保留旧实现，3 个失败、2 个通过。失败项为两种登记顺序和同一轮 `any/all` 需要分别裁决。替换检查后 5 个都通过。

### 真实服务里，等待与领取是否仍能分开

[服务探针](../../.scratch/task-data-model/collaboration_wait.py)只给 1 个模型名额。R 创建 A、B、D。A 等 B 或 D，B 等 A，D 需用户选城市。用户回答前重启应用。两个版本还改变了 R 的领取方式，所以此组比较行为，不用来计算模型成本。

| 原版 | 两项原型同时启用 |
| --- | --- |
| 本次 B 的等待被判成环。脚本收到错误后主动结束 B，因此 A 看到 B 已成功、D 还在等。根任务最终成功并不能证明中间等待正确 | 无误拒绝。D 结束后，A 看到 B 还在等、D 已成功。A 结束后 B 才继续。两个助手读取未委派给自己的结果均被拒绝。R 同轮发起三次领取，最后只有 R 持有三条成功领取记录 |

## 4. 单项等待并领取

[原型差异](../../.scratch/task-data-model/collect-when-ready-experiment.diff)只改变隔离副本。未完成的 `get_task_result` 转为延迟调用，继续走等待批次。调用方仍有资格且整批可恢复时，才在恢复事务中领取。原版和原型沿用[同一个整体故障场景](../../scripts/acceptance/platform_recovery.py)，脚本按两种接口安排模型响应，原型删除显式等单个目标的那次调用，并增加领取时间验证。

| 统计 | 原版 | 原型 |
| --- | ---: | ---: |
| 模型请求，含一次发布前试运行 | 7 | 6 |
| 其中主助手处理正式任务 | 4 | 3 |
| 主助手与子助手各自的执行轮次 | 各 2 | 各 2 |
| 应用和 PostgreSQL 整体中断后接管 | 2 次 | 2 次 |
| 同一答案重复提交，实际生效 | 1 次 | 1 次 |

单独启用领取原型、再同时启用两项原型，整体接管都通过。联合副本还通过共享协作、MCP 按需发现、未知回执与跨助手重发拦截、SSE。23 项定向 pytest 通过，包含现有 17 项、5 项等待探针和 1 项复用测试。有一条 FastAPI 引用 OpenTelemetry 旧模块的弃用警告。没有运行全量测试。

**节省的是脚本场景中的一次模型往返。** 未测真实模型是否会主动采用新路径、是否把并行工作串行化、实际 token 费用或用户等待时长。原型保留既有提示词和其余工具说明，正式采用应同步调整这些内容。

## 复现命令

从仓库根目录用 Bash 执行。使用当前锁定依赖，Docker 只为服务测试启动临时 PostgreSQL。两个差异文件只应用到临时归档，均不依赖上一篇的精简实验。这两处实验改动只用于验证设计。

```bash
(
  set -euo pipefail
  root=$PWD
  py="$root/apps/server/.venv/bin/python"
  lab="$root/.scratch/task-data-model"
  work=$(mktemp -d)
  trap 'rm -rf -- "$work"' EXIT
  git archive b1f4b5f2c13c865261e9ebaed457e81fde42eecf apps/server scripts/acceptance | tar -xC "$work"
  cd "$work"
  "$py" "$lab/harness_delegation_probe.py"
  "$py" "$lab/wait_relations.py"
  "$py" "$lab/collaboration_cancel.py"
  "$py" "$lab/collaboration_wait.py"
  "$py" scripts/acceptance/platform_recovery.py
  "$py" scripts/acceptance/collaboration.py
  cp "$lab/reuse_contract.py" apps/server/tests/test_reuse_contract.py
  (cd apps/server && PYTHONPATH="$PWD/src" "$py" -m pytest -q tests/test_reuse_contract.py)
  git apply "$lab/wait-admission-experiment.diff" "$lab/collect-when-ready-experiment.diff"
  (cd apps/server && PYTHONPATH="$PWD/src" "$py" -m pytest -q tests/test_{reuse_contract,task_coordination,async_collaboration,tool_usability,wait_research}.py)
  "$py" "$lab/collaboration_wait.py" --variant
  "$py" "$lab/collaboration_cancel.py"
  "$py" scripts/acceptance/platform_recovery.py
  "$py" scripts/acceptance/collaboration.py
  "$py" scripts/acceptance/mcp_recovery.py
)
```
