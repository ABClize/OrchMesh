# 父助手只发一句话，子助手还能看到什么

2026-12-21 · [OpenAI Agents SDK Python 0.28.0][o] · [LangChain Deep Agents Python 0.7.53][d] · [OrchMesh V2](../architecture/agent-platform-v2.md)

报价助手请库存助手“查华东仓的余量”。子助手第一轮只收到这句话，它还能读到客户预算吗？**如果预算放在双方能读的文件里，仍然可以。** 在 Deep Agents 实验里，子助手首次请求没有父级记忆，随后用 `read_file` 读到了同一份 `AGENTS.md`。即使设置 `tools=[]`，这条路径仍可用。

建议 OrchMesh 保留独立子任务。父助手选择要传的事实和文件，平台按子任务身份决定能读的记忆、能用的工具和能领取的成果。验证时分别检查模型输入、工具权限和回传内容。

## 四种调用方式

| 方式 | 接手时模型看见什么 | 执行时还能访问什么 | 完成后谁继续 |
| --- | --- | --- | --- |
| OpenAI [`Agent.as_tool()`][o-input] | 默认使用父助手生成的[工具入参][o-builder]。可用 `parameters` 和 `input_builder` 定制。会话与前一响应标识默认空 | 子助手自己的[工具和 MCP][o-tools]，同一个[应用上下文对象][o-context] | 父助手收到[工具返回值][o-out]后继续 |
| OpenAI [`handoff`][o-handoff] | 默认接手当前对话历史，含先前的工具回执。`input_type` 只约束交接参数 | 目标助手的工具，同一轮运行里的[应用依赖][o-local] | 目标助手在[同一次运行][o-next]里继续对话 |
| Deep Agents [`isolated`][d-input]，同步子助手默认值 | 子助手自己的系统提示，用户消息换成委派说明 | 可传递的状态字段、[运行上下文][d-ctx]、[文件后端][d-fs]。未指定工具时[继承父级传入的工具][d-fork] | 父助手收到[结果和状态更新][d-out] |
| Deep Agents [`fork`][d-fork]，实验性 | 声明式子助手继承父级有效历史、系统提示和已配置的[记忆来源][d-memory]，追加本次说明 | 沿用父级后端，工具和文件权限仍可单独配置 | 同样回到父助手。预编译图保留自己的系统提示，见[官方说明][d-guide] |

## 两个容易漏掉的传递方向

**子助手读父级资料。** OpenAI 嵌套调用分开记录审批状态，子工具仍能使用父级传入的应用对象。实测子工具修改字典，父级能看到修改，字典内容没有自动进入模型输入。默认沿用[父级运行配置][o-config]。如果这个对象能读整个账号，隐藏工具名称或裁剪历史都无法替代[资源授权][o-policy]。需要独立工作区时应单独[配置沙盒后端和会话][o-sandbox]。启用沙盒 `Memory()` 后，共用目录的会话可能合并记忆，分开保存还要单独控制[目录访问权限][o-memory]。

Deep Agents 默认把文件放在[当前对话的状态][d-state]里。普通子助手从父级状态排除消息、待办等[指定字段][d-excluded]和能识别的私有字段，其余按图的字段定义传递。实测子工具能看到普通字段和原运行对象，看不到[标为私有的测试字段][d-private]。若类型注解无法解析，框架会警告并[跳过该组私有字段的识别][d-private-mark]。跨对话文件可用 `StoreBackend`，调用方必须[指定命名空间][d-store]。上游[双用户测试][d-users]分别用两个命名空间保存同名文件。

**子助手把什么带回来。** OpenAI 通常返回最终答案。本次把子助手的最终文本设为空且不运行输出检查，父助手收到了子工具的内部文本。设置 `custom_output_extractor` 后只收到了指定内容。执行过输出检查时，[默认逻辑][o-out]保留已检查的空结果，详见[上游测试][o-check]。

Deep Agents 通常把最后一条非空助手文本或结构化结果转成一条工具消息，还会[合并符合条件的状态变化][d-out]。实测父级没有看到子工具的中间消息，但得到了子助手新增的文件和更新后的普通字段。

## 改一项设置会发生什么

| 本地模拟调用 | 观察结果 |
| --- | --- |
| OpenAI 交接时加 `remove_all_tools` | 接手方仍看见原用户消息，结构化工具记录消失。复制进普通文本的内容还要另行过滤。服务端管理会话时不支持这种交接过滤，需另起一次运行并选取输入。[过滤限制][o-filter]、[拒绝测试][o-server] |
| Deep Agents 自定义子助手省略 `tools`，再设为 `[]` | 两个自定义工具消失，仍有七个内置文件工具。要限制它们需另配 [`FilesystemMiddleware(tools=...)`][d-fs-tools]。默认通用子助手也能读父级文件，并且会[继承父级技能][d-gp] |
| 父级拒绝读记忆文件，子级先省略 `permissions`，再显式设为 `[]` | 先拒绝，后读到文件。子规则会整体替换父规则，未匹配则允许。这套规则只检查内置文件工具，直接访问后端还要另做限制。[规则范围][d-rules]、[继承测试][d-policy] |
| 子助手从 `isolated` 改成 `fork` | 首次请求多出父级原话、先前工具回执、系统提示和测试记忆。仅为分工无需复制这些内容。[状态构造][d-input] |

审批也要按调用方式核对。OpenAI 的嵌套审批可以[交给外层处理][o-sandbox]。Deep Agents 声明式子助手默认继承父级的工具审批设置 `interrupt_on`，可以覆盖。预编译图和远程子助手需[各自配置审批][d-rules]。

## OrchMesh 保留什么，收紧什么

1. **保留现有委派和领取。** 子任务从[空历史](../architecture/agent-platform-v2.md#对话怎样延续)开始。协作助手能查看同根分工，[领取结果][m-result]要有自己的委派关系，成功领取后才能使用交付文件。向下转交时逐个核对[父级已有授权][m-files]。同根可见的工作键用简短标识，避免夹带客户资料。
2. **收紧记忆的默认读取。** 现在记忆开启时，平台会给子任务[加载当前用户的通用偏好和该助手专属记忆][m-prepare]，合计最多 20 条。子助手还能[写入专属记忆][m-write]。建议委派默认关闭私人记忆读写，主助手只把“华东仓”等必要事实写进委派说明。用户直接与该助手对话时沿用其个人记忆设置。
3. **每次访问都检查权限。** 平台先按[子任务定义][m-prepare]选择可用工具，执行时还应按当前任务身份检查具体文件、连接和结果。父助手仍可能把敏感内容抄进自由文本，委派说明和返回摘要都应视为一次真实的数据传递。[产品约束](../product/agent-platform-discovery.md#发现与委派)

**验证范围**　Python 3.12.15，LangChain 1.7.0，LangGraph 1.3.5。核对发布包的 Python 源码与上述提交一致。用 OpenAI `ScriptedModel` 和自写 LangChain 模拟模型，各执行两轮，分别覆盖 5 组和 6 组，记录首次输入、可用工具、工具所见状态与父级结果，两轮一致。另执行相关上游测试，OpenAI 31 项、Deep Agents 13 项通过。Deep Agents 传入字典上下文时有 Pydantic 序列化警告，已在工具内直接核对对象身份。未调用真实模型，未运行外部沙盒或生产存储，未对 OrchMesh 做服务验收。

[o]: https://github.com/openai/openai-agents-python/tree/bc66eb31a815c818e1b5c22a712114dfd0e725a2
[d]: https://github.com/langchain-ai/deepagents/tree/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents
[o-builder]: https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/src/agents/agent_tool_input.py#L79-L107
[o-policy]: https://openai.github.io/openai-agents-python/context/#use-local-context-for-capability-visibility
[o-input]: https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/src/agents/agent.py#L665-L695
[o-tools]: https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/src/agents/agent.py#L304-L326
[o-context]: https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/src/agents/agent.py#L813-L841
[o-out]: https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/src/agents/agent.py#L1141-L1170
[o-handoff]: https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/docs/handoffs.md#L91-L112
[o-local]: https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/docs/context.md#L28-L40
[o-next]: https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/src/agents/run_internal/turn_resolution.py#L754-L805
[o-config]: https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/tests/test_agent_as_tool.py#L1104-L1151
[o-sandbox]: https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/docs/sandbox/guide.md#L865-L888
[o-memory]: https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/docs/sandbox/memory.md#L135-L137
[o-check]: https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/tests/test_agent_as_tool_output_guardrails.py#L89-L123
[o-filter]: https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/docs/handoffs.md#L122-L154
[o-server]: https://github.com/openai/openai-agents-python/blob/bc66eb31a815c818e1b5c22a712114dfd0e725a2/tests/test_agent_runner.py#L3193-L3226
[d-guide]: https://docs.langchain.com/oss/python/deepagents/subagents
[d-input]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/deepagents/middleware/subagents.py#L912-L936
[d-ctx]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/tests/unit_tests/test_subagents.py#L2683-L2699
[d-fs]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/deepagents/graph.py#L787-L807
[d-out]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/deepagents/middleware/subagents.py#L851-L886
[d-fork]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/deepagents/graph.py#L864-L893
[d-memory]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/deepagents/graph.py#L816-L822
[d-state]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/deepagents/backends/state.py#L38-L48
[d-excluded]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/deepagents/middleware/subagents.py#L452-L483
[d-private-mark]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/deepagents/middleware/_state.py#L13-L39
[d-private]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/tests/unit_tests/test_subagents.py#L680-L703
[d-store]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/deepagents/backends/store.py#L112-L139
[d-users]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/tests/unit_tests/backends/test_store_backend.py#L427-L452
[d-fs-tools]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/deepagents/middleware/subagents.py#L187-L208
[d-gp]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/deepagents/graph.py#L901-L946
[d-rules]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/deepagents/graph.py#L509-L558
[d-policy]: https://github.com/langchain-ai/deepagents/blob/189ccb850c82c66cf11f2f3e5c781bbe3ac25f6b/libs/deepagents/tests/unit_tests/test_permissions.py#L1732-L1761
[m-result]: ../../apps/server/src/orchmesh/platform/coordination.py#L242-L289
[m-files]: ../../apps/server/src/orchmesh/platform/admission.py#L151-L168
[m-write]: ../../apps/server/src/orchmesh/platform/tools.py#L402-L428
[m-prepare]: ../../apps/server/src/orchmesh/platform/agent.py#L74-L137
