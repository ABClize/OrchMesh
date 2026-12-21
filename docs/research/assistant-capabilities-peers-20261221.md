# 默认助手怎样按需加载能力

2026-12-21 · OrchMesh `b1f4b5f` · [创建助手](agent-authoring-20261221.md) · [Skill 授权](resource-grants-skills-20261221.md) · [MCP 授权](resource-grants-mcp-20261221.md)

**先把“创建和修改助手”做成一个按需出现的模块。** 用户说“算一下差额”时，默认助手只需在能力目录里看到“创建、修改可复用的助手”这一行。用户说“以后经常算，帮我建一个”时，才给它完整的写稿规则、查稿和存稿工具。用户已经点了“新建”或明确选择 `/agent-creator`，就可以在首个模型请求里准备好这一组内容，少一次请求。

这沿用[上一轮创建方案](agent-authoring-20261221.md)。这里研究的是**如何把已有能力交给同一个助手**。三套开源实现分别解决了其中不同的问题。

| 项目 | 模型一开始看到什么 | 需要时怎么用 | 适合 OrchMesh 的部分 |
| --- | --- | --- | --- |
| [LangChain Deep Agents](https://docs.langchain.com/oss/python/deepagents/skills#add-tools-to-skills) | 技能摘要和文件位置 | 读到 Skill 后，在下一次模型请求加入该技能专属工具。也可以由应用预先放入正文 | 把创建指引和专属的存稿工具一起加载。最贴近当前目标 |
| [OpenAI Codex](https://learn.chatgpt.com/docs/build-skills) | 有大小上限的技能目录，工具有单独的搜索入口 | 指定或选择技能后读正文。搜索工具返回符合条件的函数定义 | 目录先筛范围再限长，按用途检索大量独立工具 |
| [Hermes Agent](https://hermesagent.com/docs/user-guide/features/tool-search) | 常用工具、按来源分组的目录和少数通用入口 | 搜工具、看参数、按名称调用。技能正文和参考文件另取 | 大目录先精简体量最大的来源。旧正文丢失后提示重读 |

本文核对官方文档和固定提交的源码，也阅读了上游测试用例。没有运行这些项目或调用付费模型。缓存、响应时间、中文选对能力的比例需要在 OrchMesh 上测量。源码取自 [Deep Agents `b99b259`，MIT](https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/LICENSE)、[Codex `c97bbfb`，Apache-2.0](https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/LICENSE)、[Hermes `982b57e`，MIT 及凭据使用说明](https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/LICENSE)。以下建议继续使用现有 Pydantic AI、Harness 和 DBOS。

## Deep Agents 如何让专属工具随技能出现

设想有一份创建助手的技能，里面提到了 `save_agent_draft`。**实际行为取决于应用把这个函数注册在哪里。** [官方对照表](https://docs.langchain.com/oss/python/deepagents/skills#keep-a-tool-searchable)和[上游同名工具测试](https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/tests/unit_tests/middleware/test_skill_tools.py#L276-L310)区分了三种情况。

| 函数注册位置 | 读取技能之前 | 读取之后 |
| --- | --- | --- |
| 只交给 `SkillsMiddleware(tools=...)` | 看不到，猜中名字也不能执行 | 后续请求能看到，执行时再解析一次 |
| 交给 Agent 的工具集，设置延迟并接入搜索 | 可以通过搜索使用 | 可以直接看到 |
| 交给普通工具集 | 已经可见 | 原工具继续生效，同名专属工具无法替换它 |

**加载过程。** Skill 在 `metadata.include_tools` 中声明名称。应用提供的是一组函数，或根据当前运行环境解析名称的函数。[装配时](https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/skills.py#L1048-L1084)专属工具留在中间件内部。[每次模型请求前](https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/skills.py#L1363-L1368)，中间件在当前消息中查找成功的读取记录，解析需要的函数并记下这次给模型展示了哪些工具。[调用时](https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/skills.py#L1392-L1419)根据这份记录再找一次真实函数。若此时解析结果已经不含该函数，[上游测试要求拒绝](https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/tests/unit_tests/middleware/test_skill_tool_resolver.py#L240-L255)。[预先指定技能](https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/skills.py#L812-L861)会把一份正文快照作为带有来源标记的消息加入对话，然后清空待加载名单。

有三个细节值得直接转成验收用例。

1. **同一批调用里的读取不能让专属工具立即生效。** [测试把读取和创建放进同一个模型回复](https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/tests/unit_tests/middleware/test_skill_tools.py#L66-L103)，第一次创建失败，等模型看见新工具再请求才成功。服务端核对的是产生这次调用的那一份模型请求。
2. **截短正文和移除读取记录的结果不同。** [识别逻辑](https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/_skill_tools.py#L234-L269)只匹配路径、调用与成功状态，部分读取或内容被截短仍算读过。[摘要先于技能处理](https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/graph.py#L1011-L1037)，如果把唯一的读取记录整个裁掉，[下一次请求会撤下专属工具](https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/tests/unit_tests/middleware/test_skill_tools.py#L135-L153)。用户刚才用过某个工具，不能代替读取记录。
3. **通用子助手与指定子助手继承范围不同。** [上游测试](https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/tests/unit_tests/middleware/test_skill_tools.py#L461-L502)中，通用子助手可以读技能后使用父级提供的专属工具，单独定义的子助手只能使用自己配置的那部分。OrchMesh 的委派继续按[目标助手自己的版本](../../apps/server/src/orchmesh/platform/admission.py#L212-L249)装配，父级创建权留在父任务。

**维护代价。** [首次扫描](https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/skills.py#L692-L743)仍需从后端批量下载 `SKILL.md` 来解析摘要。[后续缓存](https://github.com/langchain-ai/deepagents/blob/b99b25944ed825893ffea85a00a3de2a23366bfa/libs/deepagents/deepagents/middleware/skills.py#L1200-L1235)以已加载的元数据为准，同名来源以后者覆盖前者。[运行时解析器](https://docs.langchain.com/oss/python/deepagents/skills#resolve-tools-at-runtime)还可能在多次模型请求和实际调用中重复执行。OrchMesh 已有冻结的 ID 和修订，直接从任务绑定读目录。只有平台代码能把可信内置模块映射到专属函数。普通用户上传的同名文件、局部读取或市场预览都不应改变这份映射。

## Codex 怎样控制目录大小，怎样搜工具

**Skill 目录。** [先筛出允许展示的项目](https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/ext/skills/src/prompt_catalog/visible.rs#L25-L70)，再[给名称和读取位置预留空间](https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/ext/skills/src/prompt_catalog/budget.rs#L46-L110)。超过预算时会缩短说明，必要时省略部分条目。[CLI 文档](https://learn.chatgpt.com/docs/build-skills#skill-descriptions-in-codex-cli)说明，0.176.0 起默认省略技能描述，目录默认最多占模型上下文的 2%，这个限制不包含后来读入的正文。[显式选择](https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/ext/skills/src/selection.rs#L22-L89)会优先尊重选中的具体来源。对中文用户，建议给 `agent-creator` 保留一句中文用途，避免要求模型只靠英文名区分“帮我算”和“帮我做一个会算的助手”。

**工具搜索。** Codex 从[当前注册表中标为延迟的工具](https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/tools/handlers/tool_search.rs#L75-L115)构造候选。默认[可检索文本](https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/tools/src/tool_search.rs#L175-L202)包括函数名、说明和参数字段。[本地 BM25 索引](https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/tools/handlers/tool_search.rs#L185-L203)按英语配置，[首次检索时才建索引](https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/tools/handlers/tool_search.rs#L374-L420)，先过滤再取有限个结果。普通搜索返回[可加载的工具定义](https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/tools/handlers/tool_search.rs#L282-L303)，工具执行另经[路由分发](https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/tools/router.rs#L442-L472)。仅凭搜索结果无法证明业务操作已获授权。即使 Skill 声明了 MCP 依赖，[第一方客户端开启这项安装功能时](https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/mcp_skill_dependencies.rs#L41-L87)也会在安装决策前后检查策略。

**历史与维护。** [Responses API 的客户端搜索](https://developers.openai.com/api/docs/guides/tools-tool-search)会从历史中的 `tool_search_output` 取得工具定义，后续轮次可以沿用。修改这些已传入的结果会影响该位置之后的缓存。另看 Codex 本地压缩路径，它会[按预算保留选中的条目和用户消息](https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/compact.rs#L768-L804)，[补入活动上下文与摘要](https://github.com/openai/codex/blob/c97bbfb31ff9580524d3d2f6441fe7e51f94825f/codex-rs/core/src/compact.rs#L874-L887)。不能假定每一种压缩方式都会原样保留工具定义，也不能把 Responses 的协议当作所有模型的保证。

OrchMesh 已有 [Pydantic AI ToolSearch](../../apps/server/src/orchmesh/platform/agent.py#L270-L283)和[中文短语补匹配](../../apps/server/src/orchmesh/platform/remote_tools.py#L26-L44)。先复用它们。自建索引还要处理目录变化、缓存失效和多语言匹配，是否值得投入取决于真实搜索漏掉了多少工具。

## Hermes 怎样让大量低频工具仍然找得到

**优先缩短工具最多的几组清单。** [官方流程](https://hermesagent.com/docs/user-guide/features/tool-search#how-it-works)保留常用工具，把低频工具放在 `tool_search`、`tool_describe`、`tool_call` 三个入口后面。[装配代码](https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/tools/deferral.py#L591-L626)把清单写进搜索工具的说明。[预算不足时](https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/tools/tool_search_catalog.py#L426-L491)先试仅列名称，再把最大的来源折叠为“服务名和工具数”，给小来源留出空间。全部摘要仍放不下时可以不给清单。已知名称可直接查看参数，搜索结果也不会自动执行操作。

**查询和执行共用范围。** [分发入口](https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/tools/calls.py#L184-L237)按会话启用和禁用的工具集重取目录。调用常规本地工具时先核对真实名称是否在本会话的延迟工具清单里，再用具体工具的参数定义校验。[上游测试也核对搜索结果总数](https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/tests/tools/test_tool_search.py#L609-L630)，避免把集合以外的工具计进去。另有[不可用 MCP 服务提示](https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/tools/tool_search_catalog.py#L401-L423)从全局注册表汇总。多账号平台若展示“当前不可用”的名称、数量和原因，也要按账号与任务筛选。

**Skill 独立分层。** [技能文档](https://hermesagent.com/docs/user-guide/features/skills#progressive-disclosure)把目录、正文和单个参考文件分开。[本地技能读取路径](https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/tools/skills_tool.py#L909-L965)还会对声明的依赖调用 `pm.ensure`。OrchMesh 的[技能读取早于工作区申请](../../apps/server/src/orchmesh/platform/workspace_tools.py#L243-L273)，应保持这种纯读取行为。[压缩旧工具输出时](https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/agent/context_compressor_tail.py#L75-L128)，Hermes 会为被替换的 `skill_view` 正文留下 `SKILL_PRUNED` 标记，提示模型在依赖它之前重读。这种提示能解释缺失内容，执行权限仍由服务端判断。

**维护代价。** 一套通用调用入口需要另行处理真实工具的参数校验、[审批及重新分发](https://github.com/NousResearch/hermes-agent/blob/982b57ed11e39a02143ecfd9fcf13eb1e24f0fc8/tools/calls.py#L459-L501)，还要让用户看见究竟调用了什么。OrchMesh 已有[直接调用与参数校验](../../apps/server/src/orchmesh/platform/agent.py#L167-L201)，可以借鉴分类、限长和重读提示，省去另一套通用调用协议。

## 放到 OrchMesh，哪些地方需要改

| 问题 | 现状 | 建议 |
| --- | --- | --- |
| 谁能创建助手 | [默认任务受理](../../apps/server/src/orchmesh/platform/admission.py#L87-L112)标记创建能力，[身份判断](../../apps/server/src/orchmesh/platform/authoring.py#L17-L26)与[存稿事务](../../apps/server/src/orchmesh/platform/tools.py#L306-L340)复核 | 保留业务检查。把 `agent-creator` 正文、`list_agent_drafts`、`save_agent_draft` 做成一个受信模块，[普通工具集](../../apps/server/src/orchmesh/platform/tools.py#L207-L254)不再重复注册这两个函数。共享查询工具按实际使用者单独保留 |
| 模型能找什么 | [内置 Skill 绑定到修订](../../apps/server/src/orchmesh/platform/skills.py#L471-L508)，[手动调用另有筛选](../../apps/server/src/orchmesh/platform/capabilities.py#L179-L208)。[市场、个人和当前任务](../../apps/server/src/orchmesh/platform/skill_tools.py#L76-L129)已经区分，但[预览会返回正文](../../apps/server/src/orchmesh/platform/skill_tools.py#L212-L231) | 运行目录只取本任务允许的能力，市场和个人目录用于挑选候选。避免同一内置技能同时出现在两个加载入口。私稿预览也按当次读取范围检查 |
| 节省了哪一步 | [每轮准备](../../apps/server/src/orchmesh/platform/durable.py#L39-L81)仍会发现已绑定连接的工具。[取回定义后](../../apps/server/src/orchmesh/platform/remote_tools.py#L95-L112)才标记 `deferred` | 先测模型请求大小和总轮次。若目标是减少远端 `tools/list`，另测调用次数和耗时，单改模型可见目录无效。保留[调用前的授权与回执](../../apps/server/src/orchmesh/platform/remote_tools.py#L167-L198)，继续补[每个操作的许可范围](resource-grants-mcp-20261221.md) |
| 聊天很长时如何恢复 | [上下文预算](../../apps/server/src/orchmesh/platform/context.py#L14-L56)只裁继承的历史，保留当前 Task。上一轮[延迟能力实验](agent-authoring-experiments-20261221.md#L37-L49)发现，沿用同一能力 ID 时，新工具和旧正文可能同时出现 | 加载记录要能识别任务、能力和修订。同一个 Task 等待后按原修订恢复，新 Task 重新判断。若有效请求已失去所需正文就按原修订重载或撤下专属工具。旧消息里提到工具名不能恢复权限 |

**先验收这条最短路径。** 普通问答没有存稿工具。自然语言创建只加载一次，显式选择在首个请求即可使用。预览同名私稿、猜测工具名、委派子任务和新建试跑均不能得到创建权。加载后撤销写入权，实际保存被拒绝。跨任务切换修订、裁掉旧历史和从等待中恢复时，核对[最终送给模型的内容](../../apps/server/src/orchmesh/platform/agent.py#L208-L232)中指令与函数是否仍配套，原始[会话记录](../../apps/server/src/orchmesh/platform/history.py#L78-L99)保持不变。

以上是建议的验收条件。模型是否选对模块、总耗时是否缩短，需要用同一批中文请求对照常驻与延迟两种配置，比较首个请求、整项任务的输入用量、额外模型请求数、误加载和漏加载。仅看首次请求变短，判断不了创建任务是否更省。
