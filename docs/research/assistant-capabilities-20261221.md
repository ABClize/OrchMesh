# 默认助手如何按需使用能力

2026-12-21 · OrchMesh `b1f4b5f` · 调研时的基线和隔离实验

**实施进度**　v2.6 已采用分组加载、目录分页、受信指引和按需 MCP 快照。当前实现见[工具装配](../architecture/agent-platform-v2.md#工具怎样注册和执行)，实际测量见[运行手册](../development/task-runtime-v2.md#默认助手按需加载验收)。下文保留调研时的基线、原型和取舍。

[八组服务实验](assistant-capabilities-experiments-20261221.md) · [Pydantic AI 与 DBOS 源码](assistant-capabilities-pydantic-20261221.md) · [Harness Skills 实测](assistant-capabilities-skills-20261221.md) · [Deep Agents、Codex、Hermes 源码](assistant-capabilities-peers-20261221.md) · [上一轮创建流程](agent-authoring-20261221.md)

**保留一个默认助手。把需要一起使用的说明和函数交给 Pydantic AI 的 Capability，把大量彼此独立的 MCP 工具交给 ToolSearch。已经发布的智能体、可选 Skill 和可绑定连接都按需查目录。** 不需要新建一个负责分类的智能体，也不用自研插件框架。

最先值得砍掉的是每次对话都带上的完整助手名单。按当前代码，用户只说“你好”，也会带上每位可委派助手的名字、说明和两个 ID。100 个测试助手让这一句话多出约 8,842 个输入 token。相同数量的普通 Skill 安装后，默认请求没有变大。两种目录要分别处理。

## 用户会看到什么

| 用户的意思 | 助手这一刻需要什么 | 何时展开 |
| --- | --- | --- |
| “你好”或“解释一下什么是毛利率” | 正常回答，允许提问、查个人资料等基础操作 | 没有创建、委派、命令执行参数。已经探测过的按需 MCP 也不用联系远端 |
| “这张订单的金额有问题，帮我核对” | 按授权读数据，需要计算或交文件时展开工作区能力 | 一次性工作直接交付。加载工作区能力本身不分配虚拟机 |
| “以后每周都要核对，给我建一个助手” | 创建指引、查稿、查可绑定资源、存稿 | 自然语言触发一次 `load_capability`。用户主动点了新建或明确选中受信内置 Skill，可在首次请求预开 |
| “让华东运费核算助手处理，等结果” | 查已发布助手、发任务、看分工、等待、领取 | 只取匹配项和准确版本。任务状态和结果由已有协作逻辑管理 |
| “查一下物流签收凭证” | 被授权的外部查询 | 有可搜连接时提供 `search_tools`。仅向模型展开命中的工具定义，实际调用前再核对 |

这里有三个不同的问题。**可不可以做**由平台按用户、任务、资源和版本决定。**现在需要看哪些说明**由模型或用户选择。**这次操作能否执行**由处理实际读写的服务在调用时复查。让模型看见工具不会增加权限，收起工具也不会清除旧消息或撤销已经发出的操作。

## 先看收益和代价

在临时 PostgreSQL 上跑了真实应用、DBOS、Harness 会话和一个本地 MCP 服务。模型端用固定脚本选择动作，记录实际 HTTP 请求。以下为同场景累计估算输入，长任务包含多次重复前缀。[完整方法和对照组](assistant-capabilities-experiments-20261221.md)包含仅分页、全局搜索、读后激活和直接装配指引等版本。

| 场景 | 当前 | 仅改助手目录 | 推荐组合 | 当前与组合模型请求次数 |
| --- | ---: | ---: | ---: | --- |
| 新用户问好，没有已发布助手 | 3,837 | 3,816 | 1,733 | 1 → 1 |
| 已有 100 个助手，问好 | 12,679 | 3,816 | 1,733 | 1 → 1 |
| 自然语言创建，提问、等待、恢复并存稿 | 54,101 | 18,655 | 12,571 | 4 → 4 |
| 明确选中创建 Skill，直接存稿 | 40,253 | 13,665 | 7,018 | 3 → 2 |
| 精确委派并领取，单计父任务 | 51,962 | 21,009 | 16,318 | 4 → 6 |

组合版的问好请求在空目录下缩小约 55%，在 100 个助手下缩小约 86%。仅移动目录就获得大部分规模收益。**委派多了两次模型请求**，一次找组、一次找人。若用户已经点选具体助手，优先使用平台核准的 ID 和版本并预开对应组，省去重复查找。自然语言仍走发现流程。这个快捷入口尚未做真实模型验收。

统一搜索在提示相同的分组对照里，问好只少 114 个 token。脚本即使知道委派函数的英文名，也搜出了 10 项，按组只需 5 项。用中文“创建智能体”查当前英文工具描述，没找到存稿工具。这是单个反例，足以说明把所有常用工作都交给关键词匹配会新增失败路径。它无法衡量真实模型自动换词的概率。

## 现在一项工具经过多少地方

1. [受理默认任务](../../apps/server/src/orchmesh/platform/admission.py#L87-L112)选择协作、网页、执行、创建权限和内置 Skill。[选择器](../../apps/server/src/orchmesh/platform/capabilities.py#L77-L209)再核对显式引用和调用资格。这里的 `capabilities.py` 管用户的选择和授权，与 Pydantic AI 的同名对象职责不同。
2. [准备模型输入](../../apps/server/src/orchmesh/platform/agent.py#L50-L152)读[手写工具字典](../../apps/server/src/orchmesh/platform/tools.py#L24-L304)，把自定义参数格式转成 JSON Schema，再过滤权限、拼工作区与网页工具。提示还拼接[整个已发布目录](../../apps/server/src/orchmesh/platform/catalog.py#L62-L83)及最多 20 条偏好。`discover_agents` [又能返回同一份目录](../../apps/server/src/orchmesh/platform/tools.py#L467-L475)。
3. [DBOS 的 read_turn](../../apps/server/src/orchmesh/platform/durable.py#L39-L81)读取所有被绑定连接并访问远端，合并工具定义。当前 `on-demand` 延迟向模型展示，连接探测仍发生在普通聊天前。
4. [注册和分发](../../apps/server/src/orchmesh/platform/agent.py#L167-L205)把不同来源统一包装为 `Tool.from_schema`，手工校验后按 `workspace/web/connection` 标记分流，本地工具再[按名字选择处理函数](../../apps/server/src/orchmesh/platform/tools.py#L431-L502)。[ToolSearch 的筛选器](../../apps/server/src/orchmesh/platform/agent.py#L270-L283)对每项再扫一次目录找延迟标志。最坏需要二次方次名称比较，尚未做 CPU 基准。
5. [请求观察与历史裁剪](../../apps/server/src/orchmesh/platform/agent.py#L208-L248)记录模型实际可见的声明。平台还负责把提问、委派等待和外部操作核对转换成[可以恢复的暂停](../../apps/server/src/orchmesh/platform/agent.py#L288-L323)。这些责任仍然需要。

出现重复的地方很具体。一个新本地函数可能同时要改参数字典、构造过滤、分发、实际参数校验和常驻提示。应该让模块持有工具签名和用法，应用层只提供执行所需的任务身份与服务。

## 推荐装配

```mermaid
flowchart TD
    A[受理 Task 并固定授权与版本] --> B[DBOS 读取本轮输入和会话]
    B --> C[同一个 Pydantic AI Agent]
    C --> D[基础工具与 AskUser]
    C --> E[DynamicCapability 按授权提供工作说明与函数]
    C --> F[ToolSearch 搜获准的 MCP 目录]
    E --> G[创建或修改助手]
    E --> H[委派与等待]
    E --> I[工作区]
    E --> J[技能存稿]
    D --> K[模型可见声明和最终预算检查]
    E --> K
    F --> K
    K --> L[调用时核对权限并记录结果]
    L --> M[Harness 保存会话与加载记录]
    L --> N[需要等待时由 DBOS 恢复]
    N --> B
```

### 第一层，平时能看到的工具

本次组合实验的默认首轮是 `ask_user_question`、`read`、`remember_preference`、`search_knowledge`、`web_fetch` 和 `load_capability`。启用按需 MCP 后再加 `search_tools`。有搜索服务时可保留 `web_search`。这是一组实测配置，产品里仍按授权筛选，不要求所有助手都凑够六个。

保留 `read` 让查 Skill 和小文件无需先选组。读取授权 Skill 的路径走[受控资源读取](../../apps/server/src/orchmesh/platform/workspace_tools.py#L243-L261)。`read` 的可见性不能让只有 Skill 权限的助手访问执行工作区。已有 [AskUser 和暂停路径](../../apps/server/src/orchmesh/platform/agent.py#L257-L322)可以直接保留。

### 第二层，一起用的说明和动作

| 能力 | 实验中展开的工具 | 建议边界 |
| --- | --- | --- |
| 创建和修改助手 | `list_agent_drafts`、`save_agent_draft`、`find_skill`、`inspect_skill`、`list_mcp_servers` | 仅默认助手的合资格作者任务。内置 `agent-creator` 的准确修订与这 5 个工具一起加载。明确发布继续由登录作者确认 |
| 协作 | `discover_agents`、`start_agent_task`、`list_agent_tasks`、`wait_for_tasks`、`get_task_result` | 查目录只给候选摘要。等待、领取和停止遵守[协作模型](collaboration-model-20261221.md)。本轮实验沿用现有 `work_key`，与[另一次复用实验](task-discovery-20261221.md)分开 |
| 工作区 | `glob`、`grep`、`write`、`edit`、`run_command`、`present` | 只读 Skill 时最多提供获准的查找项，文案同步缩窄。有执行权才显示写入和命令。继续共用 Task 的工作区与执行限制 |
| 创建 Skill | `save_skill_draft` | 先用已绑定的 `skill-creator` 指引和工作区，只有具备作者权才提供存稿。不要因为加载创建助手能力就附送 Skill 写权 |

**组是模型学习一项工作的单位。** 实验按现有功能切分。若产品以后要让普通助手自行查找可安装 Skill，把只读查询从作者组移到独立的资源目录能力，并收窄受众和返回字段。一个函数只在一个地方注册，查到 Skill 也不能在本任务自动安装或绑定。

推荐在构造 Agent 时注册带稳定 ID 的 [DynamicCapability](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/capabilities/_dynamic.py#L44-L107)。每次运行的工厂只读已核准输入。没有可用工具时返回 `None`，防止无权任务仍能看到能力名称和说明。一般本地组返回 [Capability](https://pydantic.dev/docs/ai/capabilities/on-demand/) 就足够。下面是模块边界示意，使用的业务字段为建议命名。

```python
def authoring(ctx):
    binding = ctx.deps.authoring
    if binding is None:
        return None
    return Capability(
        id="authoring",
        description="创建和修改可复用的智能体，配置它可用的资源。",
        instructions=binding.trusted_guide,
        tools=authoring_tools(binding),
        defer_loading=True,
    )

# 在 Agent 构造时与其他常驻能力一起安装
DynamicCapability(authoring, id="authoring_source")
```

默认情况下能力工厂解析时就会构建本地工具。只有构造本身昂贵时再套 `DynamicToolset`，推迟到能力展开。两种写法在[同一个 DBOS 实验](assistant-capabilities-pydantic-20261221.md)都记录了 17 步。`per_run_step=False` 能固定本轮工厂结果，不能保证只列举一次工具。不要在工厂里访问外部系统，避免重放时重新发现或写入。

### 第三层，独立的外部工具

继续使用 [ToolSearch](https://pydantic.dev/docs/ai/capabilities/tool-search/) 和现有 [keywords_search 加中文短语匹配](../../apps/server/src/orchmesh/platform/remote_tools.py#L26-L44)。将延迟标记设置在定义上，移除逐项回查。对明确要常驻的少量连接保留原配置。给候选数量、说明长度、schema 大小和单次搜索结果设置预算。只有可搜候选存在时才显示入口。

把网络访问分开处理。用户配置或刷新连接时，得到不含密钥的工具目录修订。新任务只绑定获准的版本与操作子集。真正调用时再解析凭据、校验配置修订，复查目标定义并记录执行意图与回执。未探测、失效或工具已变化时提示刷新，不应阻塞无关聊天。实验中从问好发起 1 次列举降到 0 次，真正查签收从 2 次降到 1 次。**只验证了成功探测后的路径以及目标描述变化。** 生产实现还需要独立目录修订、体量限制和撤销一致性，详见[资源授权](resource-grants-20261221.md)。

服务实验采用客户端搜索。原生支持搜索的提供商可能接收带延迟标记的定义。模型当下可见、HTTP 发送字节和计费输入会随接口变化，需要按实际模型路由分别测量。

## 哪些代码可以删，哪些可以直接交给官方

| 当前实现 | 选择 | 需要保留的产品语义 |
| --- | --- | --- |
| `tools.definitions` 的自定义参数格式、`object_schema` 转换器、本地统一 `from_schema` | 本地工具改为带类型的函数或 Pydantic 参数模型，交给 `Tool` 与 `FunctionToolset` 生成声明并做结构校验。迁完后删除这一套格式 | 边界条件、资源归属、跨字段规则、错误脱敏和是否允许重试。已有[错误处理](../../apps/server/src/orchmesh/platform/tool_errors.py#L17-L40)避免回显敏感输入 |
| `agent.tool` 的来源标记、`tools.invoke` 按名字二次分派、分散的多份名单 | 一个模块导出一组函数或工具集，函数直接调用领域服务。使用[官方过滤、前缀、准备和重命名](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/toolsets/abstract.py#L324-L366)处理展示 | 身份来自 `RunContext.deps`。工具调用 ID、写入顺序、幂等键与回执由共享适配代码提供。实验的 `FAMILIES` 和 `AUTHORING` 名单也应随迁移消失 |
| 全局提示的专用步骤、每次附送的已发布名单、查询再附全量资源 | 模块内放操作指引，目录统一采用有上限的查询结果。保留不同资源的权限判断 | 授权、外部内容的信任边界、涉及文件路径和交付的必要限制必须始终清晰 |
| 自建加载器、意图分类模型、另存已加载状态的表 | 不新增。用 `load_capability`、`ctx.load_capability`、`ctx.unload_capability`、`ToolSearch` 和会话历史 | 授权与修订由 Task 固定。模型加载记录只用于上下文管理 |
| MCP 的运行时 JSON Schema | 复用 `MCPToolset`、传输及搜索，保留动态定义适配 | [Tool.from_schema 源码](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/tools.py#L612-L666)跳过输入 schema 校验。需保留安全的 JSON Schema 校验或显式 `args_validator`，继续限制外部引用、连接目标、超时和结果大小 |
| `AskUser`、工具暂停与会话存储 | 直接使用现有官方实现。保留项目将等待和结果未知映射到产品动作的代码 | DBOS 持久执行、Harness 会话、平台权限和回执分工不变。无需第二套 Agent 循环或恢复队列 |

这些删除建议涉及业务代码的后续迁移。隔离补丁刻意保留现有分派来对比加载行为，不能声称旧注册层已经移除。

## Skill 应该怎么用

[Harness Skills](https://pydantic.dev/docs/ai/harness/skills/) 适合解析格式、区分来源和按需展示正文。平台仍需负责选择整包修订、私稿、安装、下架与手动选择。不要把整个安装目录直接挂进默认助手。

- **平台维护的创建说明**可以作为能力指令。核对内置记录、授权、整包修订和具体入口。用户显式选择时用常驻 `before_run` 加载。只有内置受信材料进入高优先级指令。旧修订必须能按任务绑定读取，无可用正文时拒绝激活。实验只支持当前内置包。
- **用户或第三方材料**保留来源，描述、正文和参考文件都作为资料。用受控 `read` 按需读取。名称、路径和 `allowed-tools` 不能授权。发现同名私稿时精确选择，避免覆盖内置创建入口。
- **菜单、模型和数据库**分开优化。100 个测试包使菜单达到 102 项，当前接口对版本表发了 102 次查询且包含文件列。应批量取摘要。手输斜杠和结构化选择合并后统一做数量与文字预算，移除 `limit=1` 时仍附送全部 `current_task_skills` 的逻辑。
- **整库挂载有真实代价。** 在 [Skill 专项实验](assistant-capabilities-skills-20261221.md)里，Harness 启动时读完了 100 份入选正文。即使只向模型展示摘要，也会有文件读取开销。两个正文相同、附件不同的包还会被同名去重。官方自动发现只能接已经筛选和隔离的范围。

## 恢复、收起和撤权

| 时机 | 决策 |
| --- | --- |
| 第一次请求 | 先确定授权，再装配能力。未加载时即使模型猜到函数名也拒绝。同一响应中先加载再调用仍会被拦，下一次请求才能使用 |
| 用户明确选择 | 由 `before_run` 检查可信选择并预开。若坚持文件式指引，用常驻 `after_tool_execute` 检查成功读取的准确绑定。不要在 DBOS 持久工具函数内直接改变加载状态 |
| 同一 Task 提问后恢复、等待子任务或工作流重放 | 恢复该任务的会话与修订，复查当前授权。保持已加载工作所需的指引和工具，避免重复提交。不得按每一次 `agent.run` 一律重置 |
| 同一对话开启新 Task | 重新判断授权。默认收起上次临时能力，明确续作可按身份与修订预开。若沿用同一能力 ID，须防止新函数配到旧正文。实验检测到旧标题和已搜到的 MCP 声明仍可出现 |
| 发生撤销、修订变化或截断 | 以现行授权拒绝不合格调用。裁剪必须保护当前任务和完整的工具请求与结果。指引丢失时重新加载绑定修订，不能直接从历史里复制权限 |

[DBOS 源码与反例](assistant-capabilities-pydantic-20261221.md)说明，运行时临时挂载带工具的能力可能直接报错，个别普通工具集能执行却没有对应耐久步骤。稳定工厂在启动前注册，动态数据随任务传入。恢复时无需自己解析聊天文本来猜工具状态。

[现有请求检查](../../apps/server/src/orchmesh/platform/context.py#L14-L56)应继续保护历史。在**额外试接** Harness 用户来源目录时，发现 `before_model_request` 之后仍会加入资料。需要在 `prepare_model_request` 再做最终预算防护，同时抽样核对真实 HTTP 载荷。当前运行版本没有挂这项 Skills 能力。偏好、附件摘要和工具回执也需要字节或 token 上限，不能只看工具个数。

## 其他项目哪些做法值得借

- [Deep Agents](https://docs.langchain.com/oss/python/deepagents/skills#add-tools-to-skills) 的技能专属工具随成功读取出现。对我们最有用的是一起加载指引与工具。内置创建指引可由 Pydantic AI 直接随组提供，省掉专门监听路径的逻辑。
- [Codex](https://learn.chatgpt.com/docs/build-skills) 将技能目录、按需读取与工具检索分开。目录应先按可见范围缩小，再按总量截断。
- [Hermes](https://hermesagent.com/docs/user-guide/features/tool-search) 用分组摘要发现长尾工具，必要时再查参数。可借鉴它在会话压缩后提醒重读指引的做法。我们已经有类型化函数调用，可以省掉通用字符串调用入口。

[上游固定提交、源码位置和测试对照](assistant-capabilities-peers-20261221.md)单独列出，未运行这些项目。

## 建议重构顺序

1. **先去掉规模最大的重复输入。** 让 `discover_agents` 成为唯一的模型侧已发布助手查询，移除全量名单，限制 Skill、MCP 资源列表和偏好长度。验收目录增长时普通问好的请求体稳定，换版、归档、同名与分页仍正确。
2. **用创建助手这条路径验证模块化。** 将受信指引、查稿与存稿放在同一能力。用类型化工具替换手写 schema 和二次分发。先覆盖普通问答、明确选择、同名私稿、无权子任务、撤销和等待恢复，再迁协作、工作区和 Skill 存稿。
3. **单独治理 MCP 网络访问。** 复用官方搜索，绑定已审查的目录修订，实际执行才接入远端。验收无关聊天零列举、变更拒发、超时核对和切换凭据。不能把可搜索等同于已经批准执行。
4. **用真实中文任务决定最后哪些常驻。** 同一路由比较原版、仅分页、组合版。记录成功交付率、选错或漏选、请求次数、首个有效动作耗时、总耗时、计费输入、缓存命中与远端调用次数。若协作是高频动作且额外等待明显，优先比较常驻 `discover_agents` 或用户点选后预开。通过前保持本结论为架构建议。
