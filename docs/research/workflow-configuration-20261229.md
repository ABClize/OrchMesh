# 工作流、MCP 工具与技能怎么配置

2026-12-29 · [工作流调研](workflow-20261229.md)

**实施进展**　下文保留改造前的对照和实测。现已实现[画布资源搜索与技能预览](../development/workflow-studio.md#在画布上找工具和技能)、[连接检测、参数配置与回执选字段](../development/workflow-tools.md#在画布里添加连接)。固定值随定义保存，回执样例只用于单节点试跑。

**建议先让用户在画布里找到、配置并验证手边的资源。** 以订单 `SO-1024` 为例，用户知道要查签收、找包装复核助手，却未必知道该先拖哪类组件。现有端口推荐和单节点试跑已经能完成后半段。最费力的是找到资源、补齐连接，以及判断助手能用哪些技能。

## 同一笔订单，两条操作路径

| 要做的事 | Langflow 1.14.x | OrchMesh 改造前 | 建议 |
| --- | --- | --- | --- |
| 从空白开始 | [组件常用字段放在卡片上](https://docs.langflow.org/concepts-components)，接线和参数编辑在同一处 | 有空白、模板、步骤和字段视图，点端口能筛兼容组件。搜索只匹配组件类型、说明和端口 | 同一个搜索框搜组件、已发布助手、个人 MCP 连接、工具和可见技能，选中具体资源后带入节点 |
| 首次接入 MCP | [画布侧栏可添加服务](https://docs.langflow.org/mcp-client)，登记后可直接拖入画布 | 节点提示去设置检测。需离开画布、保存、测试连接，再回到草稿 | 在侧栏或空节点「添加连接」，保存并检测，选工具后回到原节点，保留视口和输入 |
| 每单必查签收 | [选择工具，按定义生成参数](https://docs.langflow.org/mcp-tools)。可填常量或接线 | 已按工具生成端口。正式映射主要靠上游，单测可填值。结果以文本交付 | 参数旁切换「固定值 / 上游字段」。从已获准查看的回执选择字段并生成提取步骤 |
| 让助手按需决定 | [Tool Mode 将工具集连到 Agent](https://docs.langflow.org/agents-tools)，可筛选动作 | 助手版本已固定。作者在助手编辑页选择 MCP 连接，工作流使用者再按版本授权 | 节点展示这个版本已经具备的工具与授权状态。缺少能力时引导作者改草稿，试跑发布后由流程作者主动换版 |
| 使用 Skill | [稳定版内置 Agent](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/lfx/src/lfx/components/models_and_agents/agent.py#L164-L321)未查到同等的技能包选择器 | 能上传、安装、绑定、预览和比较版本。画布无法判断技能是否适用于本次委派 | 选技能后列出能用它的已发布助手。手动专用项说明限制，不能通过连线自动触发 |

### 首次接入的实测

在 Mac 的 `research` 工作区，使用 `caec613` 加上阶段 D 的本地改动。浏览器连接临时管理员账号、独立 PostgreSQL、DBOS、脚本模型和本地 MCP 接收端。以下是一次具体路径，不代表平均耗时。

1. **已发布助手搜不到。** 「新建工作流」后搜「包装复核助手」、`packing-check` 和 `Skill` 都没有匹配，搜 MCP 返回通用组件。添加「智能体」后，版本下拉框能选到包装复核助手。见[组件搜索范围](../../apps/web/src/features/platform/workflow/CanvasLibrary.tsx#L71-L107)和[版本选择](../../apps/web/src/features/platform/workflow/Inspector.tsx#L200-L274)。
2. **首次连接需要折返。** 从空 MCP 节点开始，我依次点了「返回工作流库 → MCP → 添加 MCP → 保存 → 测试连接 → 智能体库 → 工作流 → 编辑」。共八次点击，不含表单填写、可选的查看工具和最后的工具选择。草稿保留，主助手开关保持关闭。检测成功后有 5 个工具，画布搜索 `warehouse`、`shipment_receipt` 或「签收」仍无匹配。节点下拉框可选到目标工具。[连接库](../../apps/web/src/features/mcp/McpLibrary.tsx#L139-L252) · [工具选择器](../../apps/web/src/features/platform/workflow/ToolAccess.tsx#L94-L136)
3. **授权后能接着试。** 「仅测本节点」填写 `SO-1024`，确认版本授权后输入保留。审批卡展示了目标主机、工具和参数。选择「允许这一次」后接收端共收到一次调用。试跑返回测试数据 `{"available_boxes":6}`。[试跑面板](../../apps/web/src/features/platform/workflow/Playground.tsx#L255-L334) · [原有审批截图](../images/workflow-tools.png)
4. **字段接好了，仍需手抄。** 点击结果端口，选择「添加提取 JSON 字段并连接」，来源已填好。字段名是空的，`available_boxes` 只是占位提示，类型默认文本。手填字段名、改为整数，再把回执粘贴到「仅测本节点」才得到 `6`。面板仍展示 MCP 授权入口和外部操作提醒，这次只跑本地提取，无额外请求。[字段编辑](../../apps/web/src/features/platform/workflow/ToolAccess.tsx#L48-L93) · [提示判定](../../apps/web/src/features/platform/workflow/Playground.tsx#L92-L109) · [提取校验](../../apps/server/src/orchmesh/platform/workflow_runtime.py#L97-L116)

### 已绑定的两项技能，实际只有一项可用

在「我的智能体 → 编辑 → 技能」能查看两项绑定及版本。打开版本对比才能从第二项的文件头读到 `disable-model-invocation: true`。工作流节点仅展示所选助手版本和委派配置，试跑日志有子任务输入输出。另跑同配置的整图，对照发布快照、子任务实际配置和发给脚本模型的请求。

| 技能 | 发布版本已绑定 | 工作流子任务可用 | 请求中提供给模型 | 本次是否读取技能文件 |
| --- | --- | --- | --- | --- |
| `packing-check` | 是 | 是 | 是 | 脚本模型直接作答，没有读取 |
| `shipping-label` | 是 | 否，仅支持用户手动触发 | 否 | 没有读取 |

「添加到我的技能」供个人对话使用。在智能体草稿中绑定技能版本是另一项操作。工作流子任务没有用户手动选择技能的动作。后端会过滤手动专用技能，在委派说明里写技能名也不构成人工选择。公开助手目录未公开完整配置，能力预览仍需按用户和版本限制可见信息。[公共技能库](../../apps/web/src/features/skills/SkillLibrary.tsx#L277-L330) · [智能体资源绑定](../../apps/web/src/features/platform/AgentEditor.tsx#L376-L494) · [发布版目录](../../apps/server/src/orchmesh/platform/catalog.py#L219-L263) · [工作流依赖](../../apps/server/src/orchmesh/platform/workflow_dependencies.py#L32-L67) · [子任务受理](../../apps/server/src/orchmesh/platform/admission.py#L313-L350) · [技能过滤规则](../../apps/server/src/orchmesh/platform/capabilities.py#L217-L247)

## 建议的操作方式

一笔订单的画布可以保持五个执行步骤。能力和授权状态显示在对应的节点。

```mermaid
flowchart LR
    I[订单输入] -->|订单号| M["查询签收<br/>warehouse · 待授权"]
    M -->|回执| J["提取可用箱数<br/>available_boxes"]
    J -->|整数| A["包装复核助手<br/>已固定版本"]
    A -->|复核意见| O[交付结果]
```

| 左侧搜索或操作 | 画布的响应 | 右侧检查器 |
| --- | --- | --- |
| 搜「签收」，选 warehouse 的查询签收 | 直接放入具体工具，缺连接时在原处添加 | 连接状态、工具名、订单号来源、核对授权、仅测本节点 |
| 点击试跑回执中的 `available_boxes · 6 · 整数` | 选择「用于下一步」，添加并连接提取节点 | 预填字段名与类型，可以查看样例来自哪次试跑 |
| 搜 `packing-check`，选「可用助手」中的包装复核助手 | 放入已发布助手，显示版本和技能可用数量 | 一项可自动使用，一项仅限手动。作者可进入草稿调整，返回后确认是否换版 |

示意中的「查询签收」是便于识别的显示名。选中后仍应显示真实连接、工具名和参数。点击「用于下一步」可以创建现有的提取节点、接线并预填字段名和类型。只把提取规则保存到草稿，不能把这笔订单的回执当成下一笔订单的输入。缺字段和类型变化继续由运行时校验。

### 实施顺序与验收建议

| 顺序 | 交付 | 用户能验证的变化 | 实现影响 |
| --- | --- | --- | --- |
| 1 | 画布内管理 MCP 和查找助手 | 新账号无需离开编辑器，添加连接、测试、选工具、填入样例即可单测。搜索助手名能直接放入画布。连接失效可在原处重测 | 复用连接表单和检测接口。扩展工具目录摘要，提供经过筛选的说明、参数提示及不可选原因，不导出凭据。不要用工具描述生成无依据的中文别名 |
| 2 | 助手技能与授权可见 | 选助手后能看出哪个技能可按需使用，哪个仅限手动。搜可见技能能反查适用助手。旧版跟新版的能力不同，画布始终对应所选版本 | 需要按版本提供可见的能力摘要，复用技能过滤与授权规则。仅有可信读取记录才显示「已读取」，没有证据时标为「未确认」。保留作者和使用者之间的权限边界 |
| 3 | 从输出继续编排 | 选中一次试跑的字段即可加入下游，本地测试提取步骤不会再次调用 MCP。运行前明确哪些节点将访问外部服务 | 先复用[现有字段提取](../../apps/server/src/orchmesh/platform/workflow_runtime.py#L97-L116)。固定值可先用现有「固定文本」节点。若需原生整数、布尔常量，再扩展图定义、类型校验和版本比较 |

**权限和兼容性。** 左侧可把「直接执行」和「由助手按需使用」并列。前者创建工具节点，后者仅列出已具备该能力且可使用的助手版本。没有合适版本时，让有编辑权的作者在助手草稿中配置、试跑并发布，新版本由工作流作者明确选择。普通使用者不会因为拖线获得额外权限。保留版本授权与单次审批，分别回答“哪个版本可以使用这个工具”和“这笔订单是否允许发出”。

**第一轮建议止于前两项。** 这两项能解决首次配置绕路和已绑定技能不可见的问题，沿用现有执行方式。保留 Streamable HTTP/SSE 连接、现有沙盒和私有发布范围。如果后续支持粘贴连接 JSON，可先解析为可核对的远程连接表单，明确拒绝本地命令和不支持的字段。自定义代码和外部发布另议。

## Langflow 的配置体验

**同一个 MCP 组件有两种用法。** 每笔订单都要查库存时，作者选定查询工具，把订单号接到它的输入。只有用户问到库存才需要查时，作者把可用工具交给 Agent，由它决定何时调用。这里用库存举例，依据是 [MCP 组件的执行逻辑](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/lfx/src/lfx/components/models_and_agents/mcp_component.py#L1211-L1235)和 [Agent 的工具配置](https://docs.langflow.org/agents-tools)。

以下核对了 [Langflow 1.14.x 官方手册](https://docs.langflow.org/concepts-flows)、当日最新正式版 [v1.14.1](https://github.com/langflow-ai/langflow/releases/tag/v1.14.1) 的源码和官方测试用例。Langflow 侧对照文档、[官方界面示例](https://docs.langflow.org/assets/images/component-mcp-sse-mode-2e742342a52231247733d8486ab612fd.png)与源码，未部署运行。上面的浏览器和临时服务实测仅覆盖 OrchMesh。

### 从新建到试跑

1. **打开画布。** 在 Projects 选项目，点 New Flow。[手册](https://docs.langflow.org/concepts-flows#create-a-flow)写的是再点 Blank Flow。v1.14.1 [先创建空流程并打开欢迎页](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/frontend/src/components/core/flowBuilderWelcome/hooks/use-start-new-flow.ts#L32-L51)。可按 [Esc 进入空画布](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/frontend/src/components/core/flowBuilderWelcome/flow-builder-welcome-mount.tsx#L130-L148)，也可选 Simple Agent 等模板。[欢迎页底部](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/frontend/src/components/core/flowBuilderWelcome/flow-builder-welcome.tsx#L286-L347)在没有可用模板时才直接显示 Blank Flow。
2. **填值或接线。** 从左侧拖入组件，在卡片上填常用参数。选中组件后，右侧没有参数面板就点工具栏的 [Parameters](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/frontend/src/pages/FlowPage/components/nodeToolbarComponent/components/ToolbarButtonRow.tsx#L60-L74)，用 [Add](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/frontend/src/pages/FlowPage/components/InspectionPanel/components/InspectionPanelParameterRow.tsx#L188-L240) 把隐藏字段加到卡片。端口颜色表示类型，悬停看详情，点一下可找兼容组件。比如在 Prompt Template 写 `{order_id}` 就会出现新输入口，接入上游后该字段[停用手填](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/frontend/src/customization/components/custom-parameter.tsx#L51-L86)。[组件与动态端口](https://docs.langflow.org/concepts-components#component-ports)
3. **调试节点。** 点 Run component，运行后用 Inspect output 查看输出和日志。Freeze 可复用本节点及上游已有的输出。[手册](https://docs.langflow.org/concepts-components#run-a-component)称单跑不会自动执行上游，但 v1.14.1 的[运行按钮](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/frontend/src/CustomNodes/GenericNode/components/NodeStatus/index.tsx#L354-L367)把选中节点设为终点，[请求带上整张图](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/frontend/src/stores/flowStore.ts#L1216-L1228)，[无环图排序会保留上游](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/lfx/src/lfx/graph/graph/utils.py#L944-L955)。上游会不会再次发出真实请求仍需实测，尤其要留意写入类操作。
4. **试整段对话。** 在 Settings → Model Providers 配置并启用模型，在 Agent 选择 Language Model，连好 Chat Input → Agent → Chat Output。在 Playground 输入问题，可以核对 Agent 实际调用的工具和每次返回值。[Agent 设置](https://docs.langflow.org/agents) · [Playground](https://docs.langflow.org/concepts-playground)

### 接入已有 MCP 服务

先从 **Settings → MCP Servers** 或编辑器左侧 **MCP** 点 Add MCP Server。可粘贴 JSON，也可选 STDIO 填名称、命令、参数和环境变量，或选 Streamable HTTP/SSE 填名称、地址和请求头。请求头可引用全局变量。点 [Add Server](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/frontend/src/locales/en.json#L963-L989) 保存。[连接配置](https://docs.langflow.org/mcp-client)可能被管理员锁定，限制自定义代码时，[本地 STDIO 仅限管理员](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/backend/base/langflow/api/v2/mcp.py#L68-L87)。

从 MCP → Manage Servers 回到[连接列表](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/frontend/src/pages/SettingsPage/pages/MCPServersPage/index.tsx#L123-L227)，可看工具数、加载、超时或错误，在行末菜单编辑或确认删除。连接[按用户和名称保存](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/backend/base/langflow/api/v2/mcp.py#L317-L332)，同一用户可跨流程复用。项目页的 [MCP Server](https://docs.langflow.org/mcp-server) 则用来把本项目的流程开放给外部客户端。

从 [1.9.x 起](https://docs.langflow.org/mcp-tools)，从 MCP 侧栏拖**已登记的服务器**到画布，或点[该行的添加按钮](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/frontend/tests/extended/features/mcp-server.spec.ts#L62-L81)，即可得到 MCP Tools 节点。旧教程所说的 Agents 分类已不列出这个通用节点。

| 需求 | 在 MCP Tools 上怎么配 | 运行时发生什么 |
| --- | --- | --- |
| 流程固定执行一步 | 关闭 Tool Mode，从 Tool 下拉框选一个工具。节点依据[参数定义](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/lfx/src/lfx/io/schema.py#L297-L324)生成字段，可填值或连接兼容端口。例如[官方用例](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/frontend/tests/extended/features/mcp-server.spec.ts#L1112-L1144)选 `fetch` 后检查 `url` 和 `max_length` | 运行到这里时[直接调用选定工具](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/lfx/src/lfx/components/models_and_agents/mcp_component.py#L1211-L1235)，从 Response 输出表格，供下游使用 |
| Agent 按需调用 | 在组件头部开启 Tool Mode，[单选框隐藏](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/lfx/src/lfx/components/models_and_agents/mcp_component.py#L984-L1003)。在 [Actions 的设置](https://docs.langflow.org/agents-tools#edit-a-tools-actions)中勾选允许的动作、调整描述，把 Toolset 接到 Agent 的 Tools | Agent 决定是否调用及传什么参数。可给个别动作开启 [Requires approval](https://docs.langflow.org/agents-tools#require-approval-for-agent-tools)，在 Playground 批准或拒绝 |

[手册](https://docs.langflow.org/mcp-client)中「Tool 留空可用全部工具」容易引起误解。直接执行时 [Tool 为必填](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/lfx/src/lfx/components/models_and_agents/mcp_component.py#L332-L342)，留空会得到必须选择工具的提示。交给 Agent 时，组件会[读取服务器工具列表](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/lfx/src/lfx/components/models_and_agents/mcp_component.py#L1300-L1312)并[按动作配置筛选](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/lfx/src/lfx/custom/custom_component/component.py#L2128-L2138)。要把 Agent 限定为只查库存，需在 Actions 核对启用项。

### Agent Skills 能否直接挂载

在 v1.14.1 的[内置组件](https://github.com/langflow-ai/langflow/tree/v1.14.1/src/lfx/src/lfx/components)、[Agent 输入字段](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/lfx/src/lfx/components/models_and_agents/agent.py#L164-L321)和对应手册里，**未找到导入、选择或按需加载 `SKILL.md` 技能包的入口**。这项判断限于该版本内置能力，不涵盖第三方扩展。

- 只需复用操作说明，可把文字写进 [Agent Instructions](https://docs.langflow.org/agents#agent-instructions-and-input)，每次对话都会使用。要复用一串操作，可把流程封装成 [Run Flow](https://docs.langflow.org/run-flow) 工具交给 Agent。这两种做法都需要作者手工配置，无法据此确认技能包内的脚本和资源会自动加载。
- [A2A 卡片里的 Skills](https://github.com/langflow-ai/langflow/blob/v1.14.1/src/backend/base/langflow/api/v1/a2a_utils.py#L194-L238)描述流程能做什么、接收哪些输入。仓库的 [`.agents/skills`](https://github.com/langflow-ai/langflow/tree/v1.14.1/.agents/skills) 服务于开发工作。[Skill Packs 运行时](https://github.com/langflow-ai/langflow/pull/15301)和[项目配置](https://github.com/langflow-ai/langflow/pull/15302)两份草案涉及审查过的技能、加载范围和报告记录。截至调研日均未合并，不能计入稳定版功能。
