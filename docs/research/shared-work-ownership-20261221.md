# 两个助手共用一份库存结果，停掉其中一个会怎样

2026-12-21 · [协作模型](collaboration-model-20261221.md) · [Dask 与 Ray 实测](shared-work-peers-20261221.md) · [现行 V2](../architecture/agent-platform-v2.md) · [复现实验](#怎样复现)

**建议保留单一创建方负责收尾。两条分支都不能缺的工作，由共同的上级先委派。在本例中就是主助手。** 这样任一分支停止，另一方仍能用原来的任务、问题和结果。运行中才发现能共用时，也允许复用。后来的调用方可以领取成果，无法改变工作的停止范围。

**如果采购 A 已经创建库存 C，核价 B 后来加入，用户现在确定要停止 A 这条分支怎么办？** 建议在用户确认前告知库存也会停止，核价会受影响。停止请求一旦受理，活动的 C 随 A 停。B 自己继续，在等待条件满足、当前轮次其他待办都办妥后读到 C 已取消，可以交付缺库存的部分报价、说明缺口或请求用户决定。若 C 已先交付，B 仍可按自己的授权领取。当前要保留进行中的 C，就得保留 A 这条分支。这是临时共用的局限。

## 先分清谁在做决定

[产品的已确认要求](../product/agent-platform-discovery.md#L53-L73)是自主寻找协作者、同一使用者的同一次协作内尽量复用、各自只用获授权的材料。[中断后要接着做](../product/agent-platform-discovery.md#L100-L119)。需求没有规定每个领取者都能让工作独立存活。上文是取舍建议。

| 谁 | 对库存 C 的关系 | 实际权限和责任 |
| --- | --- | --- |
| 发起报价的用户 | 数据归属和操作权限 | 通过已授权的账号发出停止请求。停整份报价会覆盖全部活动分支 |
| 首次委派者 | 唯一创建方 | 正常结束前负责等 C 收尾。被停止、失败或提问过期时，要处理仍活动的 C |
| 正式复用者 | 有自己的调用记录 | 可以领取结果。领取不会转交原始会话、凭据或虚拟机，也不赋予停止另一分支的权力 |
| 只看进度的助手 | 可以等待 C 的状态 | 可以知道 C 结束，仍无权查看成果。等待不延长 C 的存活时间 |

目前[聊天停止按钮](../../apps/web/src/features/chat/Chat.tsx#L207-L225)针对当前主任务。[后端接口](../../apps/server/src/orchmesh/main.py#L537-L550)支持用户按任务号停止分支。模型能用[协作工具](../../apps/server/src/orchmesh/platform/tools.py#L57-L155)委派、等待、领取，尚无任意取消其他任务的工具。文中的分支停止提示是拟增加的交互。

## 同样停采购，为什么结果不同

下图实线表示首次创建，虚线表示另一方获准复用。停止沿实线向下传播。

```mermaid
flowchart TB
    subgraph left["临时发现可以共用"]
        R1["主助手"] --> A1["采购 A"]
        R1 --> B1["核价 B"]
        A1 --> C1["库存 C，随 A 停止"]
        B1 -.-> C1
    end
    subgraph right["预先知道两边都需要"]
        R2["主助手"] --> A2["采购 A"]
        R2 --> B2["核价 B"]
        R2 --> C2["库存 C，继续执行"]
        A2 -.-> C2
        B2 -.-> C2
    end
```

我用[服务实验](../../.scratch/task-data-model/shared_ownership.py)让 C 等用户确认城市，A 和 B 均已正式委派并在等 C。人为控制受理顺序，不依赖哪次网络请求跑得快。

| 谁先创建 C | 用户停止 | 实际停止 | 用户随后看到的结果 |
| --- | --- | --- | --- |
| A | A | A、C | B 收到取消结局，无库存文件，仍可完成自己的工作 |
| B | A | A | 原问题保留。重启后 B 领到了库存 |
| 主助手 R | A | A | 同样保留原问题，重启后 B 领到了库存 |
| R | A 和 B | A、B | **R 仍在等库存**。重启后答题，C 完成，无人领取，R 才能结束 |
| R | C | C | A、B 都读到取消，两者仍可继续 |
| R | R | R、A、B、C | 全部停止，无遗留待办 |

只改变前两行的受理顺序就能改变 B 的结果。因此不能把“两个助手使用相同工作键”当成“任何一个离开都不影响另一个”的保证。第四行也说明了为什么不应把所有临时工作一律归给 R。若已不需要库存，用户应能直接停 C 或停整份报价。

## 开源系统给出了哪些选择

| 系统 | 它实际做什么 | 对本产品的启发 |
| --- | --- | --- |
| [T3 Code][t3]、[Orca][orca] | T3 Code 在取消委派时安排停止后代。Orca 按创建派工查找下级，显式保留终端有单独分支 | 适合表达“停止这条工作分支”。这两处源码没有证明它们解决了多方共享同一次交付的问题 |
| [Ray][ray] | 默认递归取消提交者的子任务。测试中 A 提交 C，另一条分支依赖 C，取消 A 也使 B 无法取得输入。关闭递归后 B 取得结果 | 最早提交者影响取消范围。OrchMesh 可以把“库存取消”作为可处理的结果交还 B，无需替 B 宣判失败 |
| [Dask][dask]、[BuildKit][build] | Dask 调度器区分仍需要同一结果的客户端和强制取消。BuildKit 同键调用共用一次计算，[还有调用者时继续执行][build-context] | 适合可放弃的同一份计算。Dask 双客户端实测还表明，取消本地 Future、释放引用、运行中的代码停止，三者可能分开发生 |
| [Kubernetes][kube] | 垃圾回收发现仍有有效所有者时保留被依赖对象 | 只有明确登记的所有者才计入。对象回收与取消外部业务操作有不同后果 |
| [Temporal][temporal] | 在子工作流上指定父工作流关闭时的行为，可请求取消、强制终止或让子工作流继续。[服务端分支][temporal-code]按策略执行 | 可以在创建时决定生命周期。单纯让任务脱离父级，仍需另行决定谁等它收尾、何时回收 |

[Dask 与 Ray 的隔离实验](shared-work-peers-20261221.md)分别覆盖 9 和 8 个场景，均跑了两轮。其他项目只核对源码或文档。以上借鉴的是规则，无需引入这些运行时。

## 为什么不在第二个助手加入时自动改变归属

| 选项 | A 创建 C，B 已加入，此时停 A | 如果 B 也离开 | 从当前需求看 |
| --- | --- | --- | --- |
| 保持创建树，临时共享只增加领取方 | 活动 C 一起停 | C 已经在停 | 结构简单。必须事先告知 B 会受影响 |
| 已知公共工作由上级先发起 | R 从一开始就创建 C，停 A 不影响它 | R 仍负责收尾 | **首选**。与上一行用同一套规则，无需预测全部任务 |
| 第二方加入就改挂 R | C 留下 | R 仍得等 | 隐式扩大停止后的工作范围，且要更新已经生效的收尾关系 |
| 最后一方退出才停 C | 合格的 B 仍需要 C 就继续 | 还要判断其他有效需求 | 最适合确实要求临时共享也要保活的产品。需要定义放弃、撤权、正常完成和相互引用 |

### 两种简化改法都漏掉了收尾

在[隔离测试](../../.scratch/task-data-model/ownership_edges.py)里模拟了两种不完整的修改。以下报错是刻意改变关系后触发的保护，原版按正常路径执行不会遇到这两种人为矛盾。

1. **只从停止名单里跳过 C。** A 被撤销写权，C 仍是它的活动子任务。[确认 A 已停止](../../apps/server/src/orchmesh/platform/lifecycle.py#L90-L131)会拒绝留下孤立子任务。若强行跳过校验，将来全组停止时沿活动创建树查找，可能找不到已经结束的 A 下面的 C。
2. **只把 C 的父任务改成 R。** R 已提交候选答案并登记只等 A、B 收尾。此后 B 加入，C 改挂 R，再停止 A 和 B。原名单全部满足，[尝试结束 R](../../apps/server/src/orchmesh/platform/lifecycle.py#L231-L236)却仍有活动的 C。无论 C 创建在 R 登记收尾之前还是之后，实验均复现。动态改挂必须同时处理旧父级、新父级和正在恢复的等待。

也不能直接数等待者或委派行。助手刚派发完还没来得及等，人数会短暂为零。等任一结果的助手可能已经选了另一份报价。只查状态的观察者没有领取权。同一调用方可发出多次委派。两个任务相互引用时，即便两边都已脱离主任务，简单计数也可能始终大于零。

如果将来明确要求临时共享也必须继续，可考虑单独定义“仍承担这项工作的调用方”。至少要区分主动停止 C 和退出分支、保留原创建历史、从有效入口检查可达性、收尾时重新核对活动任务，并定义外部操作能否继续授权。当前不引入这些规则。

## 最小落地方案

### 让主助手提前安排确定要共用的材料

这里按现行工具描述。后续[任务发现与按编号复用实验](task-discovery-20261221.md)验证了如何省去工作键和原文复述，保留创建方与停止范围。

1. R 知道两边都要库存，先调用一次 `start_agent_task`，拿到 C 的受理回执。**只等编号，库存可以稍后交付。** 检查回执中的 `reused`。若已经被别人创建，R 再委派也只是新增调用方。当前可用 `list_agent_tasks` 核对 C 的创建方。建议回执直接返回已有的 `parent_id` 和当前状态，省去查列表。
2. R 并行委派 A、B，交代相同的工作键、智能体、任务原文、版本请求和授权材料。A、B 分别用自己的身份申请复用。[当前受理](../../apps/server/src/orchmesh/platform/coordination.py#L157-L238)会核对请求和输入授权，仅凭 C 的编号不能加入。模型还要准确复述原请求，这是实际成本，[标点和版本约束实验](collaboration-experiments-20261221.md#2-工作键领取和停止)说明了限制。
3. 如果 A、B 只要最终文件，R 可以先领取，再通过 `input_ids` 分发。这个选择会推迟依赖文件的工作，但能避免向两个分支提供库存任务的原始输入。不可替普通调用方借用 R 的权限。[文件校验](../../apps/server/src/orchmesh/platform/admission.py#L151-L192)和[模型及输入冻结](../../apps/server/src/orchmesh/platform/admission.py#L248-L299)都依赖实际创建方。
4. 不知道后续是否有人需要的工作仍由当前分支自主发起。没有必要提前生成一张完整流程图，也不新增 `shared` 开关、引用计数、订阅表或另一套调度器。

### 在用户点击停止前显示影响

> 停止采购会同时停止库存核对。核价仍会继续，但可能缺少库存数据。
>
> **停止采购和库存**　　**继续执行**

当 C 由主助手创建，且 A 没有其他活动子任务时，文案改成“只停止采购。库存核对将继续，核价仍在等待”。这是建议增加的分支入口。直接停整份报价保持现有行为。关闭页面、取消关注、应用崩溃均不解释为放弃工作。

停止前的影响可以从现有记录算出。用创建树列出活动子树，从[委派与待办](../../apps/server/src/orchmesh/platform/observation.py#L433-L453)查出范围外的调用方和当前等待者，按任务号去重。把“已申请使用”和“正在等”分开展示，不能把任一候选被停说成整批工作都失败。只向已授权用户显示，不向模型泄露其他分支的私有内容。

预览本身不锁住执行。用户确认分支停止时带上所见的范围和受影响对象摘要。服务端在根任务锁内重算，若新增连带停止或新受影响方，返回更新后的影响供确认。无需持久保存预览。没有新增影响就按[原事务](../../apps/server/src/orchmesh/platform/lifecycle.py#L52-L87)撤权并提交清理名单。重复停止保持幂等。

### 保持恢复与授权规则

- **停止先提交。** 后来的同键委派可取得原任务的回执，实测先读到 `cancelling`，再读到 `cancelled`。不能复活原工作。只有满足[当前等待条件](../../apps/server/src/orchmesh/platform/pauses.py#L138-L164)才唤醒，单凭委派记录不会主动发消息。
- **交付先提交。** 成功结果保留。已登记的 B 按[自己的调用记录](../../apps/server/src/orchmesh/platform/coordination.py#L251-L289)领取，观察者不能越权。A 正常完成要等活动子任务收尾，失败或问题过期按[原有规则](../../apps/server/src/orchmesh/platform/lifecycle.py#L134-L167)停止其活动子树。
- **故障接管。** 业务归属、待办、受理回执留在 PostgreSQL。[DBOS 事务入队](../../apps/server/src/orchmesh/platform/dispatch.py#L20-L47)的业务工作流各自独立，[3.9.0 入队参数][dbos]没有业务父工作流号。平台确定停止名单后，由[现有清理工作流](../../apps/server/src/orchmesh/platform/durable.py#L273-L290)取消执行、等旧工作者退出并收回资源。无需移交模型上下文、文件或 VM。
- **不能把取消当作未执行。** A 已停止，B 和 R 均无权对 A 创建的 C 直接指定 `retry_of`。实测没有未确认操作时，换键并省略重做来源仍可创建新工作。因此不要让模型靠换键自动补跑。[上一轮 MCP 故障实验](collaboration-experiments-20261221.md#创建方停止前已经产生外部影响)证明外部操作可能已经发生。继续拦截可识别的重发，并给获授权的领取者单列“外部结果尚未核实”。若要更换工作内容或发起新操作，需依据实际意图、授权和回执重新判断。

## 怎样复现

基线为提交 `b1f4b5f`。以下 Bash 命令从仓库根目录运行。使用现有锁定环境和临时归档，Docker 只启动一次性 PostgreSQL 16.10。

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
  cp "$lab/ownership_edges.py" apps/server/tests/test_ownership_edges.py
  cp "$lab/reuse_contract.py" apps/server/tests/test_reuse_contract.py
  (cd apps/server && PYTHONPATH="$PWD/src" "$py" -m pytest -q tests/test_ownership_edges.py tests/test_reuse_contract.py)
  "$py" "$lab/shared_ownership.py"
)
```

服务实验两次通过。每次包含六组场景、一个模型名额和一次应用与数据库整体中断。保留 C 的三组在同一次重启中接管，核对原任务号、原问题、DBOS 接管次数、调用方领取记录和未决待办。另跑了 5 个关系边界测试和[上一轮的 1 个复用测试](../../.scratch/task-data-model/reuse_contract.py)，全部通过，有一条 FastAPI 引用 OpenTelemetry 旧模块的警告。

关系测试使用临时 SQLite 和模拟调度。服务测试使用真实 FastAPI、DBOS、Harness、PostgreSQL 和脚本化模型。没有验证真实模型能否主动识别共享机会、准确复述委派内容，未跑真实 VM、浏览器、分布式故障或全量回归。没有上线新策略。

[t3]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L3634-L3656
[orca]: https://github.com/stablyai/orca/blob/a959b7bba0f7e923c8c22d4228ad947fde4796f1/src/main/runtime/rpc/methods/orchestration/worker/worker-stop.ts#L59-L105
[ray]: https://github.com/ray-project/ray/blob/57eb4449db0fd947ffd304817e4e063bcf7adeb3/python/ray/_private/worker.py#L3506-L3533
[dask]: https://github.com/dask/distributed/blob/0d9f333af38537ee2284e7e2a45b669dc0cc48cd/distributed/scheduler.py#L5758-L5801
[build]: https://github.com/moby/buildkit/blob/be335871ccacb8a03fac4da1ad21197731c96f29/util/flightcontrol/flightcontrol.go#L153-L183
[build-context]: https://github.com/moby/buildkit/blob/be335871ccacb8a03fac4da1ad21197731c96f29/util/flightcontrol/flightcontrol.go#L254-L278
[kube]: https://github.com/kubernetes/kubernetes/blob/5a0d3e2fd9a437f38c0243f8f8c0dc8c726d3086/pkg/controller/garbagecollector/garbagecollector.go#L555-L585
[temporal]: https://docs.temporal.io/parent-close-policy
[temporal-code]: https://github.com/temporalio/temporal/blob/498fe258b86612f1001b8aebc0567997ab634265/service/worker/parentclosepolicy/workflow.go#L100-L135
[dbos]: https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_enqueue_options.py#L231-L246
