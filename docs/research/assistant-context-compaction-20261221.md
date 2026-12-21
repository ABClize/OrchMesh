# 默认助手怎样压缩历史，又能保留原始对话

[整体设计](assistant-context-20261221.md) · [知识与子任务结果的六组服务实验](assistant-context-experiments-20261221.md)

2026-12-21 · OrchMesh `codex/research` @ `b1f4b5f` · [本地实验](../../.scratch/task-data-model/window_compaction.py) · 仅调研，未改服务

**建议先减小重复发送的工具结果。** 假设助手读了一份很长的文件，下一次对话还需要用到用户当时提出的约束。当前实现可能把那次完整问答一起舍去。实验先把旧文件正文替换成占位，再给模型，两个新任务都保住了用户约束，存储里仍只有一份原文。当前任务刚读回的大文件则要在工具返回时处理，否则窗口检查可能早于自动摘要就拒绝下一次请求。

**不要把 Harness 的压缩策略直接挂到现有 Agent 上发布。** 实验碰到两个独立问题。保存压缩后的对话再继续时，项目用来切分新旧消息的下标可能越界。摘要器放进不同的组合策略，还会改变 DBOS 能复用的步骤。下面区分当前代码、上游行为和实验结果。

## 在哪一步还能改变模型输入

1. [`read_turn`](../../apps/server/src/orchmesh/platform/durable.py#L40-L81) 从 Harness 读出分支，算出继承长度。继承部分存在时，先按空工具清单估算输入长度。新任务追加本轮提示和指令试算，等待恢复时用保存的消息试算。随后 [`history.pack`](../../apps/server/src/orchmesh/platform/history.py#L69-L87) 把可恢复的 `Conversation` 序列化并用 zlib 减小字节数。zlib 不减少模型看到的 token。此时已切掉的前缀，下游摘要器也读不到了。
2. 每个模型请求步骤，框架[先处理运行历史，再调用请求钩子][before]。`process_history` 会改变本次运行余下步骤看到的历史。[项目的 `InspectRequest.before_model_request`](../../apps/server/src/orchmesh/platform/agent.py#L208-L232) 按实际工具定义再次运行 [`fit_history`](../../apps/server/src/orchmesh/platform/context.py#L14-L56)。它只替换本次请求的消息列表，记录本次工具和相对原会话的起点。当前 Task 的输入单独放不下时在这里报 `InputTooLarge`。
3. 到了[单次模型尝试][attempt]，`prepare_model_request` 里的 [`CompactionThreshold`][threshold] 才按阈值请求压缩，随后执行 [`compact_history`][compact]、模型自己的准备和请求。即使把阈值能力排在 `InspectRequest` 前，钩子阶段顺序仍然相同。官方的[超窗后再压缩重试](https://pydantic.dev/docs/ai/core-concepts/hooks/#which-hook-to-use-for-the-history)处理的是模型拒绝这次尝试的情形，不能接住平台更早抛出的异常。
4. 正常的模型响应被接受后，[本次运行才采用压缩后的消息][commit]。[`result.all_messages()` 和 `new_messages()`][result] 反映运行所余的历史。`result.conversation` 还保留原文以及本次新增的消息，可能包含摘要、改写副本。下一轮从官方会话继续会再次处理旧历史，详见 [Harness 压缩说明](https://pydantic.dev/docs/ai/harness/compaction/) 和[合并代码][merge]。

窗口策略和预算要分别处理。`fit_history` 用模型配置预留输出和格式空间，计入本次声明的工具，且只在继承部分按用户请求边界裁剪。框架的 [`estimate_context_tokens`][estimate] 优先参考最近可用的实际用量，再估后续消息和工具变化。`CompactionThreshold` 默认以 85% 为阈值，比例模式不知道窗口时跳过并警告。若采用它，按发布配置固定窗口或绝对阈值，避免工作流重放时依赖变化的模型资料。触发压缩不能保证最终请求放得下。

## 为什么下一次对话会失败

[样例](../../.scratch/task-data-model/window_compaction.py#L69-L81)有 6 条继承消息。两次问答中，第二次包含用户要求 `constraints`、一次 `read` 调用、20,014 字符的返回和助手答复。新任务追加 `current`，模型答 `done`。先用 65,536 窗口避免项目提前裁剪，自动压缩实验把触发阈值故意调低到 256 token。持久化后从最新条目再分一条分支，重置请求预算，再问 `follow`。

| 首轮配置 | 首轮模型收到的关键信息 | `all_messages` / `new_messages` / `conversation.messages` 条数 | 后续任务传入的继承数 / 返回的 `new_message_index` | 套用项目窗口 |
| --- | --- | --- | --- | --- |
| 无压缩 | 两次旧用户输入、调用、原文、当前请求 | 8 / 2 / 8 | 8 / 8 | 通过 |
| [`SlidingWindowCompaction(keep_messages=3)`][sliding] | 最早的用户输入保留，`constraints` 消失。切点从返回之前退到调用之前，长正文仍在 | 7 / 2 / 9 | 9 / 8 | 越界 |
| [`ClearToolResults(keep_turns=0, tools=["read"])`][clear] | 两次旧用户输入和调用保留，旧返回变成占位 | 9 / 2 / 10 | 10 / 8 | 越界 |
| [`SummarizingCompaction(keep_messages=1)`][summarize] | 一条摘要和当前请求，旧调用及正文都未原样发给主模型 | 3 / 2 / 9 | 9 / 8 | 越界 |

这里有三个不同的计数。摘要策略把答复前的 7 条运行历史变成 2 条，模型适配器可以再合并相邻请求，加入答复后 `all_messages()` 有 3 条。与此同时，`conversation` 里是 6 条继承原文、1 条摘要请求、1 条用户请求、1 条回答。清理工具结果时，还出现一条改写后的返回副本。第一次发给模型时调用与占位返回成对，追加后的会话却对同一 `old` 调用号同时保存了原始返回和占位返回。下一轮 `FunctionModel` 在本例中仍读到了两份。不能据此断言真实供应商会接受这些消息。

后续任务按数据库条目数确定 `turn.offset`。Pydantic AI 在[开始运行时][start]会[清理工具链并合并兼容的相邻请求][clean]，上述 9 条或 10 条变成 8 条。于是 [`run_agent_turn`](../../apps/server/src/orchmesh/platform/durable.py#L147-L165) 使用旧条数调用 [`history.window`](../../apps/server/src/orchmesh/platform/history.py#L78-L99)，触发 `Invalid stored history boundary`。实验在主模型已经返回后，用这两处的同一条切片表达式复现。**出错依赖消息形态、是否完整继承和是否加装压缩。当前服务未加装这些策略。**

把起点强行取最小值仍无法区分合并、复制或移除的条目。把 `all_messages()` 当作下轮唯一输入则会丢掉 [`Conversation` 携带的待答请求、累计预算、会话标识和存储修订][conversation]。同时要核对 [`transcript.stream`](../../apps/server/src/orchmesh/platform/transcript.py#L219-L228) 的活动后缀和[提示词面板](../../apps/server/src/orchmesh/platform/transcript.py#L258-L286)。样例的主模型只拿到摘要和新请求，调用现有 `transcript.project` 重建却能看到旧文件正文，看不到摘要。单个 `orchmesh_history_from` 只能表达裁掉一个前缀。

## DBOS 能复用什么

[回放实验](../../.scratch/task-data-model/window_compaction.py#L170-L250)使用带事件处理器的 `DBOSDurability` 和流式 `FunctionModel`。按 DBOS 记录的函数名找到主模型 `model.request_stream`，从该步 `fork_workflow_async`，此前完成的步骤可供复用。每个分支恰好再次请求一次主模型。表中统计分支额外执行的摘要模型回调，以及 `CompactionPart.metadata` 中摘要生成时间是否与原运行一致。

| 注册方式 | 主请求前记录的摘要相关步骤 | 分支额外摘要调用 | 生成时间一致 |
| --- | --- | ---: | --- |
| 顶层 `SummarizingCompaction` 指定摘要模型 | `capability__summarizing_compaction.summarize` | 0 | 是 |
| 顶层依次注册 `ClearToolResults`、指定模型的 `SummarizingCompaction` | 同上 | 0 | 是 |
| [`TieredCompaction`][tiered] 内嵌指定摘要模型 | 无 | 1 | 否 |
| [`FallbackCompaction`][fallback] 内嵌指定摘要模型 | 无 | 1 | 否 |
| `TieredCompaction` 内嵌摘要器，沿用本轮模型 | `model.request` | 0 | 否 |

组合配置让清理器保留最近三对结果，样例仅有一对，清理器没有动作，确保真正走到摘要。把多个策略分别挂到 Agent 上时，[第一个成功完成压缩的处理器][combined]决定结果。分层策略会继续估算直至达到目标或用尽所有层，仍可能超过目标。两者不能互换。

原因可以沿源码复查。框架在构建时[遍历 Agent 能力树的叶子并登记操作][bind]。`SummarizingCompaction` 的 [`_summarize`][durable] 声明了持久操作。作为组合策略的字段时，内层对象没有单独注册，调度依赖[已注册的实例身份][dispatch]。没有调度器时，[普通方法直接执行][inline]。指定独立摘要模型会直接用它运行。沿用本轮模型能经过已有的模型包装，但[摘要生成时间在取得输出后另行生成][written]，因此只重用了模型响应。这里只验证了锁定版本和这五组配置。没有模拟断电、强杀或网络重试。

**同一工作流的步骤复用和业务上的下一轮要分开看。** 直接挂摘要器也会在新任务重新读取含旧正文的历史并再次调用摘要。问答实验把 `AskUser` 的 `DeferredToolRequests` 序列化、入库、重载、按原调用号回答。恢复请求里 `ask` 调用和答复成对，待答状态清空，累计请求从 2 到 4。保留一条消息的策略[会为工具配对退让][pairs]，本例中，恢复时主模型看不到用户最初的请求原文。把请求上限设成 1 的独立对照里，[阈值触发的摘要让出预算][limit]，主模型仍接到原文。不能把摘要配置当作硬上限保障。

## 两个经过实验的切入点

### 先处理已经结束的继承前缀

[独立 DBOS 步骤](../../.scratch/task-data-model/window_compaction.py#L258-L287)在 `fit_history` 之前用 [`compact_now`][manual] 调 `ClearToolResults(keep_pairs=0, tools=["read"])`。传入的只有已完成的历史，未包含当前任务、待答请求和用户新输入。再用 [`repair_messages(..., repair_last_response=False)`][repair] 规范化本次输入，保留会话标识和修订，按处理后的前缀长度设定增量起点。主 Agent 不额外挂压缩策略。保存时只追加新增问答。

- 窗口改为 2,048。本例第一次传入 6 条，策略加说明变 7 条，相邻请求合并后回到 6 条。第二次为 8 → 9 → 8。两次原始输入预检都要裁掉 6 条，处理后的预检均裁 0 条，随后带实际工具定义的检查也通过。
- 两次主模型都收到清理后的返回。用户约束仍在，后续分支再次保存后有 10 条，只有一对 `old` 调用和原始返回，未存入说明或占位消息。每次只调用一次主模型。
- 这是只读旧结果的可行性验证。实验特意断言这个样例的规范化结果与原始继承消息条数相同。一般实现需分别记录来源条目、投影范围和替换了哪些工具结果。把投影固定到恢复步骤，使用同一份依据生成面板。不要凭条数相同推断内容一一对应。可先限定为当前仍有权读取、且能按原版本重读的文件，保留文件定位和版本信息。写入回执、审批、待答问题、任务成果、最新用户约束不进入清理名单。

### 限制刚产生的大返回

[工具实验](../../.scratch/task-data-model/window_compaction.py#L489-L510)从空会话开始，窗口同为 2,048。第一步让模型调用 `read`，本地工具返回 20,014 个字符。仅注册自动摘要时，第二次请求在 `InspectRequest` 被拒，摘要调用为 0。加入 [`ToolOutputLimits`][tool]，只对 `read` 设 `Band(over=512, action=Truncate(max_chars=256))`，保留调用及同号回复，第二次模型请求完成。保存进会话的工具正文只剩 256 字符，含截断说明。

这是有损策略。对必须精确保留的内容，更适合[现有按行读取](../../apps/server/src/orchmesh/platform/workspace_tools.py#L30-L41)或受授权的原文引用。Harness 的 [`Spill`](https://pydantic.dev/docs/ai/harness/tool-output-limits/) 能存原文并提供回读工具，但接入前还要处理会话归属、文件授权、过期和工作区回收。本实验没有为它接入存储。

## 采用边界和复现

- 复用已有的预检、工具定义预算和超限错误。先验证旧只读输出缩减和当前工具分页，再决定哪些长任务值得付费摘要。若需要摘要，单独保留输入所覆盖的原条目范围、策略版本、摘要和用量。授权和待办继续按业务记录判断。独立注册能让本例的 DBOS 摘要步骤复用，仍需解决消息边界和面板投影。
- [`NativeCompaction`][native] 取决于目标模型是否声明按需压缩能力。项目既有 [OpenAI Chat、Responses 和 Anthropic 路由](../../apps/server/src/orchmesh/models.py#L66-L125)，不能为所有兼容端点统一假定支持。没有验证供应商压缩、摘要准确率、真实 token、费用或缓存命中。
- 改动持久步骤和事件处理器可能改变重放序列。按 [DBOS 接入说明](https://pydantic.dev/docs/ai/harness/dbos/) 和[项目升级规程](../development/task-runtime-v2.md#L39-L48)评估应用版本和在途任务。后续验收应覆盖带工具的多轮问答、混合等待、局部裁剪、权限变化、真实 PostgreSQL 事务与进程中断、面板和聊天界面。

在仓库根目录，使用已装好 [锁定依赖](../../apps/server/pyproject.toml#L8-L25) 的环境运行。

```bash
PYDANTIC_AI_NO_BANNER=1 apps/server/.venv/bin/python .scratch/task-data-model/window_compaction.py
```

脚本断言版本为 Pydantic AI Slim 2.83.0、Harness 0.83.0、DBOS 3.9.0，禁用真实模型请求。两个 SQLite 数据库均在临时目录中。用官方会话库和 DBOS 流式调用，复用项目的 `InspectRequest.before_model_request`、`history.pack/unpack/window`、`agent.actions` 和 `transcript.project`，隔离 UI 依赖。输出的 `expected ... Invalid stored history boundary` 是预期复现，最终应为 `PASS`。本脚本没有启动完整平台。源码链接固定在上游 [673c8b24](https://github.com/pydantic/pydantic-ai/commit/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7)，核对过本地安装包中 24 个相关 Python 文件的 Git blob 与该提交一致。

[before]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_agent_graph.py#L5538-L5575
[attempt]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_agent_graph.py#L6109-L6189
[threshold]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/capabilities/compaction_threshold.py#L161-L215
[compact]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_agent_graph.py#L6322-L6410
[commit]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_agent_graph.py#L1166-L1217
[result]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/run.py#L1436-L1486
[merge]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_run_conversation.py#L188-L207
[estimate]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_token_estimate.py#L336-L405
[start]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_agent_graph.py#L2217-L2233
[clean]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/messages.py#L7887-L7938
[conversation]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/conversation.py#L51-L135
[combined]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/capabilities/combined.py#L1118-L1149
[bind]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_base.py#L1174-L1188
[dispatch]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_capability_operation.py#L471-L504
[inline]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_capability_operation.py#L626-L656
[repair]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/messages.py#L7999-L8044
[native]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/capabilities/native_compaction.py#L18-L38
[sliding]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/compaction/_sliding_window_compaction.py#L61-L148
[clear]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/compaction/_clear_tool_results.py#L118-L199
[summarize]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/compaction/_summarizing_compaction.py#L844-L937
[tiered]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/compaction/_tiered_compaction.py#L156-L237
[fallback]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/compaction/_fallback_compaction.py#L54-L77
[durable]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/compaction/_summarizing_compaction.py#L1080-L1104
[written]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/compaction/_summarizing_compaction.py#L1165-L1241
[pairs]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/compaction/_shared.py#L311-L376
[limit]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/compaction/_handler.py#L555-L584
[manual]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/compaction/_manual.py#L74-L109
[tool]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/tool_output_limits/_capability.py#L180-L247
