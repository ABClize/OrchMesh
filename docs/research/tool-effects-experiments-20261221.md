# 工具报错以后，究竟写入了几次

2026-12-21 · [设计取舍](tool-effects-20261221.md) · [复现入口](../../.scratch/task-data-model/effects_run.sh) · [服务端与故障脚本](../../.scratch/task-data-model/effects_service.py)

**验收口径是接收方实际写入几笔。** 另外记录发了几次请求、查询了几次、平台存了几份回执、模型看到了什么、用户能看到几条记录。只检查最后的回答，会把多次写入和未执行都误判为通过。

本次从 OrchMesh `b1f4b5f` 导出独立目录。实际启动 FastAPI、DBOS 3.9.0、PostgreSQL 16.10、Pydantic AI 2.83.0、Harness 0.83.0。MCP 通过 FastMCP Slim 4.2.5 客户端和 Python MCP SDK 2.4.0 回环服务通信。外部系统用独立 SQLite 文件模拟，工单全部合成。模型用本机脚本明确指定是否再调一次。沙盒组在 Linux/KVM 上运行 BoxLite。只对实验进程注入故障，没有连接真实供应商或业务数据库。

## A. 当前代码遇到模型再次调用

[脚本模型](../../.scratch/task-data-model/effects_service.py#L140-L181)会在两个模型步骤里发出相同参数。实验有意制造重复，用来确定平台能否拦截。这里没有观察自然模型多大概率这么做。

| 输入 | 实际结果 | 说明 |
| --- | --- | --- |
| `DB` 两次保存相同偏好 | 2 个不同的记忆编号，`memory` 表有 2 行，操作表有 2 份回执 | 每个调用自己的事务是完整的。两次不同调用没有共用一条业务记录 |
| `OK` 两次成功创建 | 接收方 2 笔，操作表 2 行，协作图 2 条 | 一模一样的输入也可能代表用户明确要求再做一次，不应永久根据内容去重 |
| `REUSE` 跨步骤复用同一个模型调用号 | 接收方 2 笔，操作表 2 行，`/conversations/{id}/graph` 中只有 1 条 MCP 调用 | [生成操作号](../../apps/server/src/orchmesh/platform/agent.py#L167-L188)包含步骤，[生成协作图](../../apps/server/src/orchmesh/platform/observation.py#L104-L156)只按调用号归并。本次验证到接口返回，未打开浏览器 |
| `REFUSED` 接收方写入前报错 | 工单 0 笔，模型两次收到 `MCP_ERROR` | 实验直接核对接收方表才知道没有写入 |
| `ERROR` 接收方先提交再报错 | 工单 2 笔，模型也收到两次 `MCP_ERROR`。同一对话下一根任务再调一次，累计 **3 笔** | 仅凭错误码无法证明操作未发生。第三次由新任务里的脚本模型主动发起 |
| `LARGE` 成功提交，回报超过 128000 个字符 | 两次收到 `MCP_RESULT_SIZE`，实际 2 笔 | [平台](../../apps/server/src/orchmesh/platform/remote_tools.py#L182-L198)丢掉大结果并提示不能重提。提示无法约束下一次调用 |
| `vm` 先追加一行，再以 17 退出 | 两次 `run_command` 都有退出码 17 的回执，实际读到 2 行 | 命令结果已知，文件变更也真实存在。失败的退出码不能作为整个命令无影响的证明 |

[当前工具适配](../../apps/server/src/orchmesh/platform/remote_tools.py#L167-L198)捕获 `ModelRetry` 后写入错误结果。Pydantic AI 确实可以把不同类别的 MCP 错误送到这里，见[框架实测](tool-effects-pydantic-20261221.md)。实现层接收过结果、模型看到错误、业务已实际生效，这三件事可以同时成立。

## B. 普通连接，只做保守拦截

[guard 补丁](../../.scratch/task-data-model/effects-guard.diff)仅对合成工单工具生效。遇到不能确认效果的 `ModelRetry`，让已有 `CallDeferred` 转入核实。复用既有未确认查询，对这个工具将相同账号、相同对话的匹配延伸到后续根任务。连接匹配仍使用现有绑定和工具名，没有新增幂等表。

- `ERROR` 第一笔提交后用户知悉结果未知。模型在原任务里换号，得到原未知结果。同一对话的新任务再试，返回 `UNCONFIRMED_OPERATION`。接收方从上述 3 笔降为 **1 笔**。
- `REFUSED` 也要核实，接收方实际 0 笔。这是保守拦截的误伤。能返回明确拒绝证据的工具值得单独适配。
- `OK`、`REUSE`、`LARGE` 仍各有 2 笔。已知结果或已收到大响应时，光查未确认记录不够。需要在有影响的操作上绑定原始确认和执行身份。
- `BATCH` 同一轮先调用会报错的工具，再保存一条偏好。等平台显示核实卡时，偏好已经写入。`sequential` 控制先后次序，`CallDeferred` 只暂停那个调用。需阻止其他写入时要在真正执行前检查，尤其不能把未确认的结果当作下一项的输入。

这个补丁只说明保守拦截有效。没有把所有同参数请求视为同一次操作。它没有处理跨对话、连接改名、语义相同但参数不同、主动重新授权或误伤后的解除流程。单凭工具名也不能在正式系统里建立信任。

## C. 接收方支持按号查证与去重时

[partner 补丁](../../.scratch/task-data-model/effects-partner.diff)给合成工单定义了一个双方约定的试验接口。通过 `direct_call_tool(metadata=...)` 将原操作号放进 `_meta` 的 `orchmesh.test/operation` 字段。接收方在[同一事务](../../.scratch/task-data-model/effects_service.py#L29-L110)按号唯一创建工单，重复请求校验目标并返回原凭证。`lookup_proof` 是这个实验服务提供的只读查单工具。**字段、查单方法和去重行为均由本实验约定，普通 MCP 服务未承诺支持。** 详见[MCP 标准和 SDK 对照](tool-effects-peers-20261221.md)。

测试在接收方进入预定位置后确认平台操作表有意图、无回执，随即强停 API 进程。以原有数据目录和数据库重启。DBOS 重放进入原工具时，若意图未决，先查原号。仅在实验对端约定的可安全重试范围内允许再次提交，并在提交前重读授权。

| 场景 | 发送 | 查单 | 接收方最终工单 | 观察 |
| --- | ---: | ---: | ---: | --- |
| `LOST` 已提交，回执在路上丢失 | 1 | 1 | 1 | 查到原号和目标，直接记录接收方的随机凭证，模型得到同一凭证 |
| `DELAY` 原请求已到但未提交，查单暂时为空 | 2 | 1 | 1 | 恢复用原号再发，随后放开仍在等待的首次请求。唯一约束让两次共用一笔 |
| `UNSAFE` 相同时序，接收方忽略操作号 | 2 | 1 | **2** | 两个请求确实携带同一个号。单方发送键、查不到记录，均不足以支持重发 |
| `REVOKED` 查单过程中禁用连接 | 1 | 1 | 1 | 二次派发前复查阻止了重发。任务取消时尚无工单，放开原请求后新增 1 笔，任务仍已取消 |
| `EXPIRED` 对端明确报告去重保护过期 | 1 | 1 | 1 | 进入核实，用户停止，没有自动补发。这里模拟对端返回过期，未实测真实供应商保留时长 |
| `MISMATCH` 查询返回了原号但目标不一致 | 1 | 1 | 1 | 拒收这份证据，转核实。知悉后模型只得到未知 |
| `LATE` 在上一组基础上补录迟到证据 | 1 | 1 | 1 | 原任务已结束，重复登记同一证明后，新增证据得到保存，原答案和对话快照保持不变 |

### 迟到回执的对照

`MISMATCH` 和 `LATE` 都在完成后读取接收方真实凭证，直接向[现有 record 函数](../../apps/server/src/orchmesh/platform/operations.py#L166-L197)注入两次相同结果。传回的是最初操作的写入代次，此时代次已落后于 Task。这里验证的是接收证明后的落库行为，没有暴露新回调接口。

原代码会返回已有的“知悉，结果未知”，后来的凭证没有入库。[late 补丁](../../.scratch/task-data-model/effects-late.diff)仅多保存一份 `verified`，不动原答案，不唤醒已结束任务。它验证了可以分开保存两个事实。现有未确认查询和页面尚不会解释这个新字段，不能作为完整实现。正式方案还要有可信证据来源、身份与内容比对、不同凭证冲突处理及只读状态更新。

### 验证范围

这个对接原型只在重放发现已有意图时查单。没有把查询覆盖到每一种首次异常，也没有实现跨重启的总重试预算。接收方数据只代表一个合成账号，完整参数就是订单名。产品接入还需验证作用域、权限、完整参数、键保留期以及查询一致性。接收方忽略键时出现的重复是特意设置的负面对照。

## D. 回归及复现

- 后端 14 个相关测试文件共 **96 项通过**。有一条 FastAPI 引用 OpenTelemetry 的弃用提醒。
- [MCP 恢复](../../scripts/acceptance/mcp_recovery.py)、[任务失败与截止](../../scripts/acceptance/task_failures.py)、[协作与取消](../../scripts/acceptance/collaboration.py)通过，含按需加载、丢回执、同根跨助手重复拦截、并发受理和等待后恢复。
- [BoxLite 恢复](../../scripts/acceptance/sandbox_recovery.py)通过。覆盖工作区检查点、已记账的追加在接管后仍为一行、超时后改用更长时限不能自动重做、进程退出后再确认取消、执行中强停后核实。与上文退出 17 的实验合看，可以区分同一步接管和模型发起另一条命令。

在仓库根目录使用锁定的服务端环境和现有的 [context_service.py](../../.scratch/task-data-model/context_service.py)。脚本导出固定提交，补丁只应用于导出目录，使用临时数据库，退出时移除实验目录和容器。

```bash
# 先跑两组无查单场景，再跑七组带查询的接收方实验
bash .scratch/task-data-model/effects_run.sh
# 单独复验原请求晚到的正反例
bash .scratch/task-data-model/effects_run.sh DELAY UNSAFE
# 现有回归和服务验收
bash .scratch/task-data-model/effects_run.sh regression acceptance
# 需 Linux/KVM 和 Docker Buildx。Docker 准备镜像与数据库，命令在 BoxLite 内执行
bash .scratch/task-data-model/effects_run.sh vm
```

接收方主动报错、损坏镜像、命令超时及取消会写入预期错误日志。以脚本断言和退出码为准。流程没有真实模型、生产 MCP、浏览器、长时间停机或多机并发验收。框架层的[强停与事务实验](tool-effects-dbos-20261221.md)及[动态工具实验](tool-effects-pydantic-20261221.md)单独统计。
