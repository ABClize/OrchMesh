# 委派交付类型与故障恢复验收

2026-12-22 · `deepseek-flash` · [架构](../architecture/agent-platform-v2.md#子任务如何直接交付原件) · [上轮原件实验](live-delivery-20261222.md)

**最有区分度的是无法交付的情况。** 要求上游 JSON，实际只有一句普通文字。两版最终都告知用户无法交付。v2.9 把子任务记为成功，发布了替代说明，父助手领取时还能看到原文里的测试编号。v2.10 在子任务上记录失败，未发布文件、正文或领取权限，父助手也没有收到该编号。这组输入下两版都只访问了一次 MCP。

## 平台实际保证什么

父助手把交付类型随任务提交，应用冻结在委派输入里。模型仍决定应该委派哪一种、交哪一份、如何分析。核对交付类型时需要同时查看委派、任务终态、领取与下载结果。只看聊天中的最终答复会漏掉错误的成功记录。

| 场景 | 接受的成功结果 | 不接受的情况 |
| --- | --- | --- |
| 原件 | 本任务成功的 MCP 回执、获授权输入文件或用 present 提交的单份文件 | 模型手写的相同文字、其他任务的引用、撤权的回执、未选的附件 |
| 结构化数据 | 同一来源规则，按实际内容验证 JSON 对象或数组。可按路径读取或下载 | 标量、重复键、非有限数值、浮点转回 JSON 时会改变数值、超过 64 层嵌套 |
| 分析报告 | 非空正文，允许附已提交的材料 | 空白正文、单独一个文件引用 |

JSON 的数值保护适用于平台解析的 JSON 文本。官方 MCP 客户端在返回前已解析的值以客户端交付的值为准。结构化只要求对象或数组，不检查领域专属字段。报告的结论是否合理仍需独立评估。

## 源码复用

检查了项目锁定的 Pydantic AI 2.83.0、Harness 0.83.0 和 DBOS 3.9.0。

- [Agent 运行入口](../../apps/server/src/orchmesh/platform/agent.py)使用每次运行的 `output_type`。Pydantic AI 的 `agent/__init__.py` 中 `_prepare_output_schema` 限制同时使用全局输出校验器与临时输出类型。这里直接使用 `output.py` 的 `ToolOutput`、`TextOutput` 和官方重试机制，成功引用、报告、受控失败均有明确类型。
- [子任务交付](../../apps/server/src/orchmesh/platform/delivery.py)的输出函数只做选择。Pydantic AI 的 `durable_exec/_base.py` 中输出工具不独立调度，函数要能重放。最终发布留给[业务事务](../../apps/server/src/orchmesh/platform/lifecycle.py)。不自动选首条或末条回执，以免把中间查询当成交付物。
- 暂停继续使用 `DeferredToolRequests.build_results`。按官方 `_deferred.py` 的结果封装方式，把迟到且已确认的 MCP 回执装入带本地操作标识的 `ToolReturn`。确认未知的操作不会生成交付引用。Harness 的 `_task_report.py` 中 `TaskOutputPart` 承载子模型写出的文本，平台继续复用其 PostgreSQL 对话存储，不引入第二套后台任务。
- [模型适配](../../apps/server/src/orchmesh/models.py)复用 `DeepSeekProvider.model_profile`。按是否开启思考选择供应商支持的工具调用方式，最终输出仍受运行时约束。[七项模拟 HTTP 测试](../../apps/server/tests/test_delivery_provider.py)独立核对实际请求体。付费实验仅使用关闭思考的配置。

## 真实模型对照

[实验脚本](../../scripts/acceptance/live_delivery.py)在每个版本独立创建临时 PostgreSQL、DBOS、Harness、账号和助手。基线为此轮改动前保存的 v2.9 本地源码快照。只有子助手绑定本地 MCP。每对实验使用同一批新生成的 30 个随机编号，每个订单只在第一次请求时返回原件。父助手根据用户自然语言选择交付方式。首问核对第 15 行，下一 Task 追问第 19 行。报告场景要求根据首尾两条的放行状态给出整批结论。反例只给普通文字。

表中是各场景末次配对的业务请求消耗，包含子助手、父助手及适用的跨任务追问，排除发布前试运行。为观察波动，JSON 的两轮后期对照全部列出。每组只有一次独立配对，调用顺序有交换，不能推算长期费率。

| 条件 | v2.9 token | v2.10 token | 实际观察 |
| --- | ---: | ---: | --- |
| 3,779 字节台账，子助手习惯写简报 | 36,332 | 28,870 | 两版下载均逐字节一致。旧版父助手重复领取第 15 行，新版一次命中。子助手回读从 2 次变为 1 次 |
| 30 项 JSON，先测新版 | 32,967 | 38,092 | 两版均保留全部结构和类型。新版先取结构再定位字段，父助手还多加载了一次能力 |
| 30 项 JSON，先测旧版 | 42,495 | 33,077 | 旧版子助手读了 3 次回执，新版直接交付。两版父助手均领取两次，下载和跨 Task 追问都正确 |
| 分析报告 | 31,439 | 25,205 | 两版均列出正确首尾编号，并建议暂缓整批。新版子助手没有原件交付工具 |
| 要求 JSON，上游只返回文字 | 25,932 | 25,922 | 两版都回答无法交付。只有新版的终态、发布与领取记录也符合要求 |

这五组新版的实际委派类型均与题目匹配。四组有有效来源的任务两版都通过，一组错误格式测试只有新版通过状态和领取核对。新版 5 组业务请求共 **151,166** token，旧版 **169,165**，本批减少 **10.6%**。只计双方都完成交付的 4 组，旧版 143,233，新版 125,244。两轮 JSON 中新版父助手都先看了结构，再定位目标，仍有进一步减少请求的空间。

**迭代期间的结果也计入实际用量。** 最早一组分析报告在新版发起人工提问后中止，含试运行用 20,324 token，没有对应的旧版数据，不能计作通过。调用记录包含两次知识检索，无法据此确定提问原因。此后去掉子任务没有绑定知识资料时的空检索入口。另四组迭代对照均答对问题，分别如下。

| 迭代场景 | v2.9 token | v2.10 token |
| --- | ---: | ---: |
| 长台账，未特别提示交付方式 | 25,688 | 26,496 |
| JSON 初测 | 34,742 | 27,319 |
| 分析报告首次完整配对 | 30,377 | 29,105 |
| 短台账，子助手习惯写简报 | 26,444 | 27,065 |

全部 9 组完整配对的业务请求共计 v2.9 为 286,416 token，v2.10 为 261,151 token。另计所有试运行和一次未完成的实验，本轮付费调用共 201 次，输入 573,383，输出 15,592，合计 **588,975 token**。按[计量器](../../scripts/acceptance/live_meter.py)记录的提供方 usage 统计，包含缓存输入，未查询账单金额。

## 可重复验证

- [领域测试](../../apps/server/tests/test_delivery_contract.py)验证错误类型、权限不足、延后结算、数字精度、嵌套边界、过大文档按路径领取、非 JSON 输入和迟到回执。浮点与嵌套额外边界使用确定性输入覆盖。
- [恢复验收](../../scripts/acceptance/delivery_recovery.py)用真实服务和确定性模型，在 MCP 回执已记录、原件尚未提交时强停服务。恢复后先返回错误文本，Pydantic AI 拒绝后仍可用同一引用交付，只有一次派发和一次领取。父助手按路径只拿到目标字段。
- [BoxLite 验收](../../scripts/acceptance/sandbox_delivery.py)验证独立 VM、只读授权、领取前隔离、领取后跨任务和分支继承。
- 本轮 `make check`、`make test`、`make test-sandbox`、`make test-platform-recovery` 均通过。全量收集时后端 493 项，前端 452 项。其后 4 个额外数值与嵌套用例在 107 项专项回归中通过。开发中曾在运行测试时修改快照类型，旧进程导入新代码时单测失败，另一次跨进程接管也未成功。固定程序版本后重新执行全套验收通过。
- 切换前按[运行手册](task-runtime-v2.md)排空旧工作流，避免不同程序版本读取同一份未完结的运行快照。

以下命令使用真实模型，会产生用量。BASE 指向可信的 v2.9 源码快照，包含 apps/server、scripts/acceptance、tools/skill-import 和 deploy。只测当前版本时删去 baseline 参数。脚本对当前工作区额外核对实际冻结的类型，旧版只评价结果。若一侧未能完成问答，会继续另一侧并返回非零退出码。

```sh
uv run --directory apps/server --locked python ../../scripts/acceptance/live_delivery.py --live --baseline "$BASE" --long --brief
uv run --directory apps/server --locked python ../../scripts/acceptance/live_delivery.py --live --baseline "$BASE" --structured --neutral --current-first
uv run --directory apps/server --locked python ../../scripts/acceptance/live_delivery.py --live --baseline "$BASE" --structured --neutral
uv run --directory apps/server --locked python ../../scripts/acceptance/live_delivery.py --live --baseline "$BASE" --report --current-first
uv run --directory apps/server --locked python ../../scripts/acceptance/live_delivery.py --live --baseline "$BASE" --invalid --current-first
```
