# 默认助手怎样处理长结果和长会话

[整体设计](assistant-context-20261221.md) · [在 OrchMesh 上验证取舍](assistant-context-experiments-20261221.md)

2026-12-21 · OrchMesh `b1f4b5f` · [按需加载能力](assistant-capabilities-peers-20261221.md) · [父子任务共享范围](context-sharing-20261221.md)

库存助手交回一份明细表，默认助手只想核对第六行。**先让它拿到预览，再按需取回第六行。** 如果光这一张表就超过窗口，压缩前几轮聊天也腾不出足够的空间。在同一个 Task 里，几个中等大小的结果相加也会触发这个问题。

| 需要解决的问题 | 可借鉴的实现 | 在 OrchMesh 上的取舍 |
| --- | --- | --- |
| 单次结果过大 | [Deep Agents][deep-guide] 把大结果留在后端，模型只看预览和取回方式 | 子任务的完整答案已经保存。沿用领取权限分段读取，省去另一份文件 |
| 多次调用后超限 | [Codex][codex-guide] 在模型继续工作前也能压缩，保存压缩后的输入和恢复位置 | 压缩已完成的部分。保持用户要求、待答问题和未核实操作可见 |
| 区分工作进度与长期偏好 | [Hermes][hermes-guide] 能在摘要不可用时提取少量事实，另有[长期记忆][hermes-memory] | 用任务记录恢复进度，单独管理用户偏好。临时查询结果留在本次工作里 |

## 实测 Deep Agents 如何把八万字符的子任务结果交给父助手

用 [Deep Agents `b99b259`][deep] 的 `create_deep_agent` 建立父助手和一个同步子助手。两端都用[上游模拟模型][fake]，父级调用 `task`，子级返回 12 行文本。记录下一次父模型请求里的工具结果，同时核对父级状态和实际写出的文件。

| 子助手返回 | 存储结果 | 父模型实际收到 |
| --- | --- | --- |
| 80,000 个字符 | 没有触发写入 | 原文 80,000 个字符 |
| 80,001 个字符 | 写入成功，逐字核对原文一致 | 1,830 个字符，含保存位置、第 1 至 5 行和第 8 至 12 行的预览。再用 `read_file(file_path="/large_tool_results/t1", offset=5, limit=1)` 读到了第 6 行 |
| 80,001 个字符 | 后端返回写入错误 | 原文 80,001 个字符，无文件可取 |

三个用例中，父级状态里的这一条工具结果和下一次模型输入一致，调用 ID 仍为 `t1`。复现时用换行符连接 `ROW_01` 到 `ROW_12`，在第一行末尾补“中”到指定总长度。成功组使用开启虚拟路径的 `FilesystemBackend`，失败组让 `write` 返回 `WriteResult(error="unavailable")`。这是模拟子助手直接交付长文本的边界测试，实际模型还有输出上限。

**一个字符就能跨过保存门槛。** [子助手返回逻辑][d-sub]把结构化答案或最后一段非空回复包装成工具消息。[文件中间件][d-cmd]也会处理这种随状态更新返回的消息。它把[默认门槛 20,000 tokens][d-default]按[每 token 4 个字符][d-char]折算，只在[文本长度超过 80,000 个字符][d-check]时尝试保存。[保存失败][d-write]时保留原消息。[官方说明][deep-guide]写的是预览前十行，这个提交实际取[首尾各五行][d-preview]，预览每行[最多 1,000 个字符][d-cap]。同一行特别长时，按行翻页还不够，需要能在行内定位。

**用 OrchMesh 的预算复核。** 给 [`fit_history`][fit] 传入窗口 65,536、默认输出预留、空工具目录和零继承历史。只构造“整理明细”、`get_task_result(task_id="child")` 调用及只含 `result` 文本的返回。80,001 个字符的样本由 Harness 估为 79,957 tokens，抛出 `InputTooLarge`。换成刚才的预览，估为 1,224，检查通过。这里只比较合成消息的本地估值。**不能把四个字符折一个 token 的门槛直接套给中文助手。**

## Deep Agents 怎样应对多次调用后超限

**第一步，模型每次继续工作前重算。** Deep Agents [在有模型输入上限时][d-profile]默认用 85% 触发摘要，保留约 10% 窗口的近期消息。缺少上限时改用 170,000 tokens 和 6 条消息。[实际判断][d-trigger]还会计入系统消息和工具定义，并另算[预留输出和余量后的预算][d-budget]。所以 85% 只是一项触发条件。这个版本的[工厂测试][d-config-test]还确认，默认不会提前截短旧消息里的文件写入参数。

[正常摘要][d-event]记录摘要文本、文件位置和切点。下一次用[摘要和从切点开始保留的消息][d-apply]构造请求，优先按[消息 ID][d-cut]找切点，找不到时退回序号。[上游测试][d-cut-test]先保存再移除一条更早的消息，序号变了，仍能从原来那条开始。[保存旧对话文件失败时][d-fail]仍可生成摘要，事件里没有可供回读的路径。这与单条大工具结果写入失败时的处理不同。

**第二步，处理供应商返回的窗口超限错误。** Deep Agents 可再处理[末尾连续的一批工具结果][d-tail]。能识别原路径的文件读取结果只需缩短预览，其他结果尝试[另存][d-tail-one]。这条路径会把替换消息[写回状态][d-tail-state]，不能假定工具消息总有完整原文。[恢复测试][d-retry]要求重试的请求更小，再超限就停止。无法再缩小时只发送一次，系统提示、工具或输出预留本身超限时可以在本地拦下。

对 OrchMesh，先处理可重新读取的工具结果，再考虑把更早的完整对话段落交给模型概括。如果供应商明确返回窗口超限，先确认输入确实缩小，再重试一次。重试只涉及模型请求，不能因此再执行一次已有回执的工具。

## Codex 怎样在恢复后接着使用原来的摘要

[Codex `c97bbfb`][codex] 能在[接收新输入前][c-pre]考虑待加入的内容，也能在[工具执行后、仍需继续时][c-mid]压缩。若配置了[回合结束后的可选整理][c-post]，即使整理遇到普通错误，也会保留已完成的答案。

[本地摘要和供应商远程压缩][c-route]是两条路径。本地会[按预算从新到旧挑选用户消息][c-user]，再[重新装配当前环境][c-rebuild]。如果生成摘要的请求本身太大，它会[从最旧的条目开始移除后再试][c-trim]。所以无法保证第一条用户限制一定进入摘要。报价任务里的“只查库存，不能下单”应由平台持续限制。

**摘要生成期间，用户可能又改了目标。** [Codex 替换完整历史时][c-checkpoint]会把这段时间新增且未包含的目标修改按顺序补回，再把替换历史、窗口编号和恢复信息记录下来。[恢复时][c-replay]先核对最近一条压缩记录。若它完整且满足恢复条件，就从这里重放后续内容。若它不完整，就处理提供的全部记录，避免跳过最近的修改。[上游测试][c-test]核对重建出的历史和连续运行得到的历史是否相同。

**在 OrchMesh 上，压缩结果要能指出它覆盖了哪一段。** 已保存的历史可以用会话分支和消息边界定位，当前尚未发布的轮次可以绑定当次运行及步骤。若要调用模型做摘要，让 DBOS 记录这次调用的结果。已完成的步骤重放时复用原结果，后到的用户回答单独追加一次。分叉点早于摘要覆盖区间的终点，或旧资料已不允许传给模型时，放弃这份摘要并重建允许的输入。保留[原会话和新增消息的保存方式][m-history]。

## Hermes 怎样处理摘要失败和用户偏好

[Hermes `982b57e`][hermes] 会在当前对话里保留工作进度，跨会话记忆由单独的工具管理。

**这次工作还剩什么。** 若[请求已超窗或之前的超时尚未清除][h-timeout]，摘要模型卡住时，启用超时回退的 Hermes 可以[跳过模型调用][h-skip]，从记录中提取[用户请求、动作、错误和文件][h-static]，把未知项标明。配置要求摘要失败即停止时仍会中止。[上游超时测试][h-stall]覆盖已超窗时第一次卡住就走这条路径。[没有实际变化的结果][h-reject]不会替换会话。旧技能正文被[换成提醒][h-skill]后，需要重新读取。OrchMesh 应按[任务绑定的修订](assistant-capabilities-peers-20261221.md)重载，摘要里出现技能名不授予调用权。

**下次还要记住什么。** Hermes 的[内置记忆][hermes-memory]把工作笔记与用户偏好分开，默认分别为 2,200 和 1,375 个字符。写入时[拒绝超额新增][h-add]，当前会话仍使用[加载时的快照][h-test]。如果有人从外部写入超限文件，[读取时仅告警，仍加载超额内容][h-load]。这说明即使限制了写入，也需要在组装模型请求时另算总量。

[Codex 的记忆设置][c-memory]还把读取已有记忆与允许本次聊天贡献新记忆分开。启用对应设置时，含[外部工具内容][c-external]的线程可被标记，后续[提取任务只选允许的线程][c-select]。已参与上次汇总的线程被标记后会[排入重新汇总][c-forget]。建议 OrchMesh 先只把能追溯到用户原话的稳定偏好写入长期记忆，网页、子助手输出和自动摘要都不能自行改写用户偏好。

## 放到 OrchMesh 的实施顺序

| 顺序 | `b1f4b5f` 现状 | 建议与待验收行为 |
| --- | --- | --- |
| 1. 短结果和按需回读 | [子任务完成][m-finish]把最终答案记为 `summary`，[领取][m-collect]会把它整段返回。[命令输出][m-command]已截短，[MCP][m-mcp] 的 JSON 超过 128,000 个字符时，回执只留下错误 | 先返回答案预览、总长度及读取位置。需要原文时再分段取。每次检查委派关系，文件授权仍单独处理。命令和 MCP 若需回读，要在截断前按授权与容量决定能否保留。无法取回时明确标注，不能要求模型重发写操作 |
| 2. 限制每次注入的偏好 | [组装时][m-pref]按创建时间取最近 20 条。[记忆工具][m-remember]每条最多 32,000 个字符。合成测试只发“你好”，指令只含 `preferences` 数组，放两条各 32,000 个“中”的偏好，估值 64,008，同样超出上述可用预算 | 分开限制存储量和单次注入量。保留[用户编辑、停用及删除][m-edit]。等待后重新发送前检查当前开关与旧摘要，已失效的偏好不再自动注入。沿用[委派默认关闭私人记忆的建议](context-sharing-20261221.md) |
| 3. 压缩累计历史 | [准备轮次][m-turn]先裁继承历史，[每次模型请求][m-inspect]再计入实际工具。[现有测试][m-test]要求完整保留当前 Task，自身过大时[报错结束][m-error] | 验证连续多次读取、两次压缩、中途提问、等待恢复和从旧位置分叉。对照恢复前后的模型输入，核对用户修正、工具调用与返回 ID。以[操作与回执记录][m-receipt]判定哪些操作还需核实。若这些必要内容仍放不下，明确告诉用户需缩小哪部分 |

**验证范围。** 在仓库外用 Python 3.12.15、Deep Agents 0.7.53 源码、LangChain 1.7.0、LangGraph 1.3.5 运行上游[摘要默认值][d-config-test]、[摘要中间件][d-cut-test]、[恢复][d-retry]、[消息重放][d-replay]四个测试文件及[预览][d-note]、[状态更新][d-cmd-test]、[工具例外][d-exclude-test]选例，共 184 项通过。另做上述三个父子助手模拟，各跑两次结果一致。OrchMesh 使用本机 Pydantic AI Slim 2.83.0、Harness 0.83.0 直接调用预算函数。Codex、Hermes 只核对文档、源码和测试断言。没有调用真实模型，也没有做数据库故障恢复或服务验收。

[deep-guide]: https://docs.langchain.com/oss/python/deepagents/context-engineering#context-compression
[codex-guide]: https://learn.chatgpt.com/docs/config-file/config-reference
[hermes-guide]: https://hermesagent.com/docs/user-guide/configuration#context-compression
[hermes-memory]: https://hermesagent.com/docs/user-guide/features/memory
[c-memory]: https://learn.chatgpt.com/docs/customization/memories?surface=app
[deep]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/pyproject.toml#L1-L9
[fake]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/tests/unit_tests/chat_model.py#L20-L42
[d-sub]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/subagents.py#L855-L895
[d-cmd]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/filesystem.py#L3932-L3962
[d-default]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/filesystem.py#L2012-L2021
[d-char]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/filesystem.py#L1211-L1214
[d-check]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/filesystem.py#L3694-L3712
[d-write]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/_message_eviction.py#L260-L279
[d-preview]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/_message_eviction.py#L115-L154
[d-cap]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/_message_eviction.py#L42-L51
[fit]: ../../apps/server/src/orchmesh/platform/context.py#L14-L56
[d-profile]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/summarization.py#L325-L355
[d-trigger]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/summarization.py#L1861-L1896
[d-budget]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/summarization.py#L1725-L1761
[d-config-test]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/tests/unit_tests/middleware/test_summarization_factory.py#L25-L42
[d-event]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/summarization.py#L1924-L1965
[d-apply]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/summarization.py#L1128-L1174
[d-cut]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/summarization.py#L599-L617
[d-cut-test]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/tests/unit_tests/middleware/test_summarization_middleware.py#L3786-L3815
[d-fail]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/tests/unit_tests/middleware/test_summarization_middleware.py#L1227-L1255
[d-tail]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/_overflow_clip.py#L53-L61
[d-tail-one]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/_overflow_clip.py#L105-L115
[d-tail-state]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/_overflow_clip.py#L142-L173
[d-retry]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/tests/unit_tests/middleware/test_compaction_recovery.py#L119-L191
[d-replay]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/tests/unit_tests/test_eviction_replay.py#L77-L104
[d-note]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/tests/unit_tests/test_middleware.py#L3512-L3557
[d-cmd-test]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/tests/unit_tests/test_middleware.py#L2083-L2097
[d-exclude-test]: https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/tests/unit_tests/test_middleware.py#L3958-L4016
[codex]: https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/compact.rs#L94-L125
[c-pre]: https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/session/turn.rs#L1751-L1804
[c-mid]: https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/session/turn.rs#L911-L952
[c-post]: https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/session/turn.rs#L1048-L1103
[c-route]: https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/session/turn.rs#L1963-L2009
[c-user]: https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/compact.rs#L768-L810
[c-rebuild]: https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/compact.rs#L466-L495
[c-trim]: https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/compact.rs#L382-L398
[c-checkpoint]: https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/session/mod.rs#L5679-L5760
[c-replay]: https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/session/rollout_reconstruction.rs#L62-L93
[c-test]: https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/session/compaction_replay_tests.rs#L183-L206
[c-external]: https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/tools/registry.rs#L1235-L1250
[c-select]: https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/state/src/runtime/memories.rs#L243-L251
[c-forget]: https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/state/src/runtime/memories.rs#L633-L669
[hermes]: https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/agent/context_compressor.py#L3199-L3224
[h-timeout]: https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/agent/conversation_compression.py#L1162-L1169
[h-skip]: https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/agent/context_compressor_summary.py#L95-L116
[h-static]: https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/agent/context_compressor.py#L3199-L3253
[h-stall]: https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/tests/agent/test_compression_stall_deterministic_fallback.py#L286-L302
[h-reject]: https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/agent/conversation_compression.py#L3323-L3357
[h-skill]: https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/agent/context_compressor_tail.py#L99-L128
[h-add]: https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/tools/memory_tool_store.py#L432-L448
[h-test]: https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/tests/tools/test_memory_tool.py#L449-L463
[h-load]: https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/tools/memory_tool_store.py#L263-L278
[m-history]: ../../apps/server/src/orchmesh/platform/history.py#L69-L99
[m-finish]: ../../apps/server/src/orchmesh/platform/durable.py#L84-L99
[m-collect]: ../../apps/server/src/orchmesh/platform/coordination.py#L251-L289
[m-command]: ../../apps/server/src/orchmesh/platform/workspace_tools.py#L199-L209
[m-mcp]: ../../apps/server/src/orchmesh/platform/remote_tools.py#L167-L198
[m-pref]: ../../apps/server/src/orchmesh/platform/agent.py#L117-L137
[m-remember]: ../../apps/server/src/orchmesh/platform/tools.py#L402-L428
[m-edit]: ../../apps/server/src/orchmesh/platform/catalog.py#L448-L507
[m-turn]: ../../apps/server/src/orchmesh/platform/durable.py#L39-L81
[m-inspect]: ../../apps/server/src/orchmesh/platform/agent.py#L208-L232
[m-test]: ../../apps/server/tests/test_prompt_observation.py#L203-L231
[m-error]: ../../apps/server/src/orchmesh/platform/durable.py#L157-L169
[m-receipt]: ../../apps/server/src/orchmesh/platform/operations.py#L125-L163
