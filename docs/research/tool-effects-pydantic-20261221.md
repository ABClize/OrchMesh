# 工具已经执行，助手却没拿到回执，还会再执行吗

2026-12-21 · OrchMesh `b1f4b5f` · Pydantic AI 2.83.0 · Harness 0.83.0 · DBOS 3.9.0 · [复现实验](../../.scratch/task-data-model/effects_ai.py)

**会。最危险的时刻是工具刚改变了外部系统，进程却在保存结果前退出。** 模拟订座时，服务端已经记了一笔，调用方只能看到超时。直接再订一次就可能多占一个座位。建议保留平台的操作登记与回执，复用 Pydantic AI 的调用、暂停和恢复。对接方支持幂等键时把同一个业务操作号交给它，支持查单时先查单。两项能力都没有时，保留“结果未知”，不自动重发。

## 进程中断后，哪段代码会再跑

[实验程序][crash]在同一条真实 DBOS 工作流中按顺序跑四个工具。最后一个工具把模拟写入追加到独立文件后[立即退出进程][exit]，来不及把结果交给 DBOS。另一个进程打开原 SQLite 数据库，等待启动恢复。下表统计中断前后两次进程的**合计**，工具没有连接平台的业务去重表。

| 被观察的代码 | 进入次数 | 证据与解释 |
| --- | ---: | --- |
| 静态 `FunctionToolset` 里的普通异步函数 | 2 | 函数里看到的 `DBOS.step_id` 都为空。恢复从工作流头重进 |
| 上述静态函数显式调用的 `@DBOS.step` | 1 | 日志里有独立的 `nested` 步骤，恢复复用已保存的结果 |
| `DynamicToolset` 返回的普通函数，已经完成的那次调用 | 1 | 日志中有 `dynamic_toolset__catalog.call_tool`，复用完成结果 |
| 包围这次动态调用的 `wrap_tool_execute` | 前后各 2 | 恢复时跳过了工具函数，外层钩子仍重进，前置钩子看到空的步骤号 |
| 直接注册的 `MCPToolset`，已经完成的那次订座 | 1 | 通过内存 MCP 服务记录，步骤名含 `mcp_server__native.call_tool` |
| 进程退出时的动态函数，以及它调用的 `@DBOS.step` | 各 2 | 两次进入看到相同的非空步骤号、模型轮次、调用号、平台键。内层没有独立的步骤记录 |

工作流完成后，实验又用同一工作流编号调用一次，直接取回原结果，观察文件没有新增内容。这和从中断处恢复是两种情况。[官方副作用说明](https://pydantic.dev/docs/ai/harness/dbos/#tools-with-side-effects)也提醒，外部系统可能已经执行了尚未登记结果的步骤。

### 为什么项目里的普通函数有步骤记录

OrchMesh 的[注册入口](../../apps/server/src/orchmesh/platform/agent.py#L250-L285)把 `DynamicToolset(id="catalog", per_run_step=False)` 交给 Agent。[工厂](../../apps/server/src/orchmesh/platform/agent.py#L167-L205)返回 `FunctionToolset(id="authorized")`，每个工具由 `Tool.from_schema` 创建。决定恢复边界的是**最外层动态工具集**。

- [DBOS 引擎声明][spec]与[工具集分支][dispatch]只自动包裹动态工具集和原生 MCP 工具集。[动态发现与调用][dynamic]分别登记步骤。实验里模型请求两次，动态 `get_tools` 也记录两次。`per_run_step=False` 控制工厂的解析方式，不能据此假设整个运行只有一次发现。把某个写工具挪成静态普通函数会改变恢复语义。
- [工具定义的指纹][fingerprint]覆盖种类与参数结构，帮助发现动态重建后定义冲突。权限、租户、连接、目的对象和业务版本仍由平台核对。[工具步骤名][step-names]按工具集生成，DBOS [不把具体工具标签拼到名称中][dbos-names]。恢复按启动顺序与步骤名匹配，重排同一工具集内的调用可能错配结果。保持顺序稳定，避免在可重放的钩子里临时决定增删调用。
- [直接注册 MCP][native]会独立包装调用。项目的 [remote_tools.invoke](../../apps/server/src/orchmesh/platform/remote_tools.py#L167-L198) 在动态函数内部自行建立客户端并调用 `direct_call_tool`。[实测][mcp-probe]只有动态调用步骤，没有额外的 MCP 调用步骤。无需在这条路径里再套一层 `@DBOS.step`。静态异步工具确有独立工作流需求时，另有[显式子工作流注册][child]，它也不能代替外部系统判重。

## 同号、重试、暂停分别保证什么

[同号实验][ids]使用与项目相同的 [`identity(turn_id, run_step, tool_call_id)`](../../apps/server/src/orchmesh/platform/agent.py#L171-L179)。其中 [`turn_id`](../../apps/server/src/orchmesh/platform/coordination.py#L22-L43) 带任务号和写入代次。这里只计算键，故意不接操作表，以隔离框架行为。

| 输入 | 实测 | 对平台的含义 |
| --- | --- | --- |
| 同一批普通函数的两个调用号都是 `same` | [校验阶段][duplicate]抛 `UnexpectedModelBehavior`，工具函数未执行 | 只保证这批调用和结果能配对 |
| 连续两次模型回复用同一调用号、相同参数 | 工具函数执行 2 次，两条 `success`，两个平台键 | 同号跨模型轮次可以代表新动作 |
| 先产生模拟写入，再抛 `ModelRetry`，脚本模型下一轮重复原调用 | 工具函数执行 2 次，先 `retried` 后 `success`，两个键 | 提示模型重试可能产生新写入 |
| [钩子][hook]故意对同一次调用执行两次 `handler(args)` | 两个 DBOS 步骤、同一个平台键、工具函数执行 2 次，历史只有一条 `success` | 一条工具结果无法证明只发生一次副作用 |
| 严格串行，同批第一项抛 `CallDeferred` | 第一项待核实，第二项仍进入并成功 | [逐段执行][segments]时[登记该项暂停][defer]，同批余项仍可继续。串行仅控制先后 |

[钩子生命周期][lifecycle]适合检查规则、调整参数和观察结果。钩子里的写入和通知也会随工作流重放。需要审批时，遵循[官方钩子文档](https://pydantic.dev/docs/ai/core-concepts/hooks/)建议，在 `handler` 前暂停。执行后才暂停，已经产生的影响仍在。

**建议把技术调用号与业务操作号分开看。** 同一步重进时沿用技术键。模型换轮次、重新批准、另开工作流时，对同一个已确认的订座请求仍要能找到原业务操作。由服务端把它绑定到账号、连接、工具、目标、确认过的参数和版本。同号却改了目标应拒绝。用户明确再订一张时允许新操作，不能永久按参数相同去重。[现有入参摘要和检查](../../apps/server/src/orchmesh/platform/operations.py#L21-L50)可复用。当前摘要对本地写入忽略 `expected_hash`，若改变前置版本需要重新确认，应另存批准时的版本条件。

[现有 intent](../../apps/server/src/orchmesh/platform/operations.py#L116-L163) 能拦截同一任务另一个尚待核实的写入，数据库还有[未决记录唯一索引](../../apps/server/src/orchmesh/storage.py#L440-L459)。仅经过这条路径的操作受该检查保护。[站内写入](../../apps/server/src/orchmesh/platform/tools.py#L490-L502)和[交付文件](../../apps/server/src/orchmesh/platform/workspace_tools.py#L273-L292)各有自己的处理。若后项依赖前项成功，执行前必须检查这个依赖，不能依赖模型把两项按顺序排好。

## 哪些错误会让工具再跑

[重试实验][retry-probe]采用两套 Agent，均串行执行。仅一套开启 `mcp_step_config.retries_allowed=True`，最多两次尝试。两套都有同一个动态工具。项目[实际配置](../../apps/server/src/orchmesh/platform/agent.py#L261-L268)关闭了此类重试。

| 触发条件 | 实测结果 | 适用方式 |
| --- | --- | --- |
| 动态普通函数第一次写完抛 `ConnectionError` | 关闭时执行 1 次并抛错。开启后在同一个步骤、同一个平台键下执行 2 次，最后成功 | [配置绑定][config]将 `mcp_step_config` 交给[工具类别][tool-config]，也覆盖动态普通工具。不要为混有写入的工具集统一开启 |
| 抛 `ModelRetry` | 开启 DBOS 重试也仅执行一次，模型得到 `retried`，原因为 `model_retry`。模型可以直接结束。另测连续两轮均抛错、工具重试上限为 1，第二次触发 `ToolRetriesExceeded` | 用于确认尚未执行、可由模型纠正的错误 |
| 抛 `ToolFailed` | 执行一次，模型得到 `failed`，没有重试提示 | [确定失败][tool-failed]可用。模型仍有能力再次发起调用 |
| 抛 `CallDeferred(metadata={"operation_id": ...})` | 执行一次，项目映射为 `review` | 适合回执缺失。核实后用[原调用结果恢复](human-interaction-pydantic-20261221.md)，知悉未知不能算已办妥 |
| `Tool(timeout=0.03)` 等到超时 | 执行一次，模型得到 `retried`，原因为 `model_retry` | [函数工具超时][timeout]会转换成重试反馈。写操作自行区分“发送前”和“发送后” |
| `agent.run(timeout=1)` 在工具中耗尽时间 | 已留下模拟写入，抛 `RunTimedOut`，没有第二次模型请求 | [起始时间由 DBOS 记录][deadline]，恢复沿用原截止时间。[平台按本轮错误处理](../../apps/server/src/orchmesh/platform/durable.py#L146-L180)，超时不能证明未执行 |

这里容易混淆两件事。动态工具步骤把 [`ModelRetry`、`ToolFailed`、`CallDeferred` 等包装成返回值][wrap]，出步骤后再[还原控制信号][unwrap]。因此 DBOS 视为已记录结果。Pydantic AI 的[工具管理器][manager]另外检查重试次数，并用内部的 [`ToolRetryError`][tool-retry] 把反馈放到下一次模型请求。业务工具用公开的 `ModelRetry`，无需实现第二套循环。另见[官方超时说明](https://pydantic.dev/docs/ai/core-concepts/timeouts/)，Agent 上的默认工具超时不覆盖自行构造的 `FunctionToolset`。

## 一笔订座，三种不同的“成功”

[实验][mcp-probe]让内存 MCP 服务先记录模拟订座，再报告“无法打印回执”。对照组直接注册 `MCPToolset`，另一组使用项目 [`agent.tool`](../../apps/server/src/orchmesh/platform/agent.py#L167-L205) 和 [`remote_tools.invoke`](../../apps/server/src/orchmesh/platform/remote_tools.py#L167-L198)。替换了鉴权、数据库和连接工厂，保留 SDK 调用与平台映射。下表的“展示”是项目 [`transcript.result`](../../apps/server/src/orchmesh/platform/transcript.py#L70-L102) 输出，未做浏览器验收。

| 情况 | 服务端模拟订座 | 进入平台回执函数 | 模型历史 | 展示 `isError` |
| --- | ---: | ---: | --- | --- |
| 平台工具缺少必要参数 | 0 | 0 | `success`，内容 `INVALID_ARGUMENTS` | true |
| 平台工具收到 MCP 的 `isError` | 1 | 1 | `success`，内容 `MCP_ERROR` | true |
| 平台工具收到超过 128000 字符的成功答复 | 1 | 1 | `success`，内容 `MCP_RESULT_SIZE` | true |
| 内存服务返回订座成功，实验在交给平台前丢弃响应并注入超时 | 1 | 0 | 暂停，等待核实 | 尚无该项结果 |
| 另测普通函数直接抛 `ToolFailed` 或 `ModelRetry` | 不涉及订座 | 不涉及 | 分别为 `failed`、`retried` | 均为 false |

- **框架完成了一次调用。** [官方 MCP 客户端说明](https://pydantic.dev/docs/ai/mcp/client/#tool-errors)给出三种错误行为。原生默认组返回 `retried`。平台捕获 `ModelRetry` 后返回字典，框架按普通返回值处理。另测 `tool_error_behavior="failed"`，服务端工具报错改抛 `ToolFailed`，注入的协议 `McpError` 仍被转为 `ModelRetry`，符合[内部调用分支][mcp-errors]。仅改配置还会让现有平台的通用异常分支把 `ToolFailed` 转为待核实。
- **界面是否显示为错误。** 项目依赖已弃用的 [`RetryPromptPart`][old-retry] 和结果字典里的几个键。当前框架用 [`ToolReturnPart.outcome`][outcome] 表达失败与重试。建议先统一投影，读取这两种结果，再按平台约定处理字典错误、未知和命令退出码。若直接改成抛 `ToolFailed`，现有展示就会漏掉失败。
- **外部业务是否已发生。** 上述 `MCP_ERROR` 实例已经订座，缺参数实例没有发出请求。错误消息或历史状态无法区分部分成功。建议保留服务端单号、原始操作号和可核查状态，给模型的文本另做脱敏和裁剪。超长回执只缩短展示，尽量留下查询依据。对缺乏明确执行结论的错误优先查单。当前 [`record`](../../apps/server/src/orchmesh/platform/operations.py#L166-L197) 已有晚到回执与唤醒逻辑，[用户知悉未知](../../apps/server/src/orchmesh/platform/pauses.py#L204-L240)也写入回执，非空回执本身无法代表成功。

原生 MCP [映射幂等性等提示][hints]，项目[目录转换](../../apps/server/src/orchmesh/platform/remote_tools.py#L95-L112)未携带这些提示。当前 `direct_call_tool` 只传远端工具名与参数，没有另行转交平台操作号。上游[支持请求元数据][mcp-meta]，只有对接方明确约定读取哪个字段、如何防重与查单，才可以依赖它。[工具的 JSON Schema][schema] 在 `Tool.from_schema` 下不会自动校验，保留当前显式校验，或抽成可复用的 `args_validator`，并覆盖缺参及审批路径。

## Harness 已经能省掉哪些实现

- [文件实验][files]用项目的 [`file_tool`](../../apps/server/src/orchmesh/platform/workspace_tools.py#L198-L240) 操作临时目录。把 `item` 替换为 `item!` 两次，得到 `item!!`。为现有文件传错误的 `expected_hash` 会抛 `ModelRetry`，为不存在的路径写文件时传同样的值仍会新建。继续复用 [FileSystem](https://pydantic.dev/docs/ai/harness/filesystem/) 的[路径锁][lock]、[内容检查][hash]、[写入][write]和[替换][edit]。锁属于同一个工具集实例，项目每次调用新建 helper。若产品要求“只改原文件”，还应验证目标仍存在和版本一致。事后比对内容可核实当前状态，不能证明是谁改的、改过几次。
- [BoxLite](https://pydantic.dev/docs/ai/harness/boxlite-sandbox/) 的[命令执行][box]会处理启动前旧句柄失效、超时与进程停止。没有按业务操作号查询执行回执的接口。框架的 [`DurableWorkspace`][ensure] 为可能创建环境的 `ensure` 取得可重放令牌。当前平台直接取自己的 [`service.sandboxes.workspace`](../../apps/server/src/orchmesh/platform/workspace_tools.py#L273-L305)，普通写入与命令靠平台登记、同步和保存回执。命令被终止前可能已改文件，`sync` 成功也无法证明其他外部系统的结果。
- [DetectLoops][loops] 能发现重复调用模式，单次运行内可提示或中止，部分检测发生在调用后。[RequireVerification][verification] 检查编辑后是否执行验证命令。两者可帮助减少模型反复尝试，无法回答“某张订单是否已生效”。

**删减建议。** 保留动态工具集、延迟结果、显式授权和业务回执。无需新增动态工具内部的嵌套步骤和通用重试器。用回执替代从会话历史猜测执行状态的做法。站内业务变更和回执能一起提交时，在同一事务内去重，参见[DBOS 事务对照实验](tool-effects-dbos-20261221.md)。外部效果按对接方可提供的证据决定能否重试。缺乏证据时只允许查证、等待或明确知悉未知。

## 复现范围

在仓库根目录使用已安装的服务端开发依赖运行。

```sh
PYDANTIC_AI_NO_BANNER=1 apps/server/.venv/bin/python -B .scratch/task-data-model/effects_ai.py
```

脚本断言、Ruff 检查和格式、Pyright 通过。已通过 GitHub 的 [v2.83.0 提交树](https://github.com/pydantic/pydantic-ai/tree/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7) 对照本地 590 个 Pydantic AI 和 532 个 Harness Python 文件，均与上游相符。用 FunctionModel、DBOS 临时 SQLite、独立子进程、FastMCP Slim 4.2.5 客户端、MCP 2.4.0 内存服务及临时工作目录。禁止真实模型请求，未运行工作区命令，未连接正式服务或用户数据库。未测试真实 PostgreSQL 争用、MCP 网络重连、虚拟机或浏览器。只新增实验与研究文档。

[crash]: ../../.scratch/task-data-model/effects_ai.py#L278-L313
[exit]: ../../.scratch/task-data-model/effects_ai.py#L156-L181
[mcp-probe]: ../../.scratch/task-data-model/effects_ai.py#L384-L442
[ids]: ../../.scratch/task-data-model/effects_ai.py#L316-L346
[hook]: ../../.scratch/task-data-model/effects_ai.py#L212-L222
[retry-probe]: ../../.scratch/task-data-model/effects_ai.py#L349-L375
[files]: ../../.scratch/task-data-model/effects_ai.py#L447-L462
[spec]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_spec.py#L9-L35
[dispatch]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_base.py#L2396-L2419
[dynamic]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_base.py#L2509-L2564
[fingerprint]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_toolset.py#L329-L414
[step-names]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_operation_names.py#L65-L95
[dbos-names]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_operation_names.py#L5-L16
[native]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_base.py#L2731-L2749
[child]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L398-L439
[duplicate]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_tool_execution.py#L1228-L1235
[segments]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_tool_execution.py#L1555-L1581
[defer]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_tool_execution.py#L1661-L1679
[lifecycle]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/tool_manager.py#L965-L1047
[config]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L223-L235
[tool-config]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_operation_backend.py#L172-L193
[tool-failed]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/exceptions.py#L141-L159
[timeout]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/toolsets/function.py#L948-L965
[deadline]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L351-L360
[wrap]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_toolset.py#L682-L724
[unwrap]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_toolset.py#L791-L824
[manager]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/tool_manager.py#L1783-L1793
[tool-retry]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/exceptions.py#L1548-L1557
[mcp-errors]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/mcp.py#L1746-L1792
[old-retry]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/messages.py#L3131-L3146
[outcome]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/messages.py#L2632-L2661
[hints]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/mcp.py#L2456-L2469
[mcp-meta]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/mcp.py#L1710-L1744
[schema]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/tools.py#L612-L643
[lock]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/file_system/_toolset.py#L821-L839
[hash]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/file_system/_content.py#L251-L267
[write]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/file_system/_toolset.py#L1283-L1327
[edit]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/file_system/_toolset.py#L1439-L1491
[box]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/boxlite_sandbox/_backend.py#L575-L645
[ensure]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_workspace.py#L447-L464
[loops]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/detect_loops/_capability.py#L250-L281
[verification]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/require_verification/_capability.py#L146-L155
