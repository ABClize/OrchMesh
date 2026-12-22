# 发布智能体时，怎样保证用户用到的就是作者试过的那一版

2026-12-21 · OrchMesh `b1f4b5f` · 调研时的设计建议。后续实现见 [v2.17 发布与版本](../architecture/agent-platform-v2.md#智能体怎样从草稿变成线上版本)

[服务对照与复现](agent-publication-experiments-20261221.md) · [AgentSpec 源码与离线实验](agent-publication-spec-20261221.md) · [Dify 和 n8n 源码](agent-publication-peers-20261221.md) · [资源授权](resource-grants-20261221.md)

**保留一个稳定的智能体和多份不可改写的版本。草稿放在智能体上，第一次试运行时固定一份候选版本。作者选中满意的试跑结果，发布就让新任务使用它对应的版本。** 现有两张业务表足够。试跑继续用 Task，线上和试跑共用 Pydantic AI、Harness 和 DBOS。

拿报价助手举例。作者用三笔订单试过同一本价目表，应该得到三条试跑记录、一份候选内容。第二笔最符合预期，作者点“发布这次试跑的版本”。此时如果价目表已经换过，界面应指出哪份资料变了，要求重新试跑。仅仅证明三笔订单中曾经有一笔成功，无法说明作者刚才同意了什么。

[已确认的产品需求](../product/agent-platform-discovery.md#L33-L51)要求作者认可示例后明确发布，运行中任务留在原版，新任务使用新版。下文的升级确认、下架、恢复旧稿和管理员权限细分属于本轮建议。

## 现有代码哪里值得改

| 用户动作 | 当前实现与后果 | 建议 |
| --- | --- | --- |
| 编辑助手 | [存储](../../apps/server/src/orchmesh/storage.py#L88-L113)的 `AgentDefinition` 同时存身份、名称、描述、草稿、发布指针和归档。名称和描述在草稿内又存一次 | 行对象叫 `AgentRecord`，产品里仍叫智能体。编辑页从草稿读名称，广场从当前发布版本读 |
| 通过网页或对话存稿 | [创建和编辑](../../apps/server/src/orchmesh/platform/catalog.py#L245-L297)与[创建工具](../../apps/server/src/orchmesh/platform/tools.py#L306-L399)分别校验。创建接口会先写稿，再在响应里提示不可用知识，更新接口会直接拒绝 | 三个入口汇合到同一个存稿操作。工具保留自己的调用回执和授权检查 |
| 试两个例子 | [每个试跑请求](../../apps/server/src/orchmesh/platform/admission.py#L115-L139)都新建 `AgentVersion`。[重新试运行](../../apps/web/src/features/platform/AgentTrial.tsx#L95-L159)能建新对话，旧窗口继续发消息则可能混入上版样例 | 内容相同复用候选。改稿后原试跑只供查看或完成已有追问，下一次验证从干净的对话开始 |
| 确认发布 | [前端](../../apps/web/src/features/platform/Library.tsx#L304-L347)只传 `confirm: true`。[服务端](../../apps/server/src/orchmesh/platform/catalog.py#L299-L335)找所有成功试跑，用运行时内容与当前草稿逐份比较，再写一份新版本 | 确认框显示并提交具体试跑。按主键取这一条 Task，再验证候选和当前资源 |
| 看广场 | [广场列表](../../apps/server/src/orchmesh/platform/catalog.py#L177-L206)把完整的已发布定义放进 `draft`，包含指令及已复制的知识正文 | 复用[协作者发现的摘要](../../apps/server/src/orchmesh/platform/catalog.py#L62-L84)，另加明确可见的权限说明和版本号。私稿接口单独授权 |
| 下架 | [作者删除](../../apps/server/src/orchmesh/platform/catalog.py#L337-L354)和[管理端批量删除](../../apps/server/src/orchmesh/admin.py#L358-L378)设置归档标志。发布和评论入口没有统一使用可见性判断 | 分清下架、归档和撤权。统一决定能否看见、开始工作、编辑或重新发布 |

**根因在于平台拿一次任务实际用到的内容，倒推作者当时试的是哪份稿。** [Task.definition](../../apps/server/src/orchmesh/storage.py#L360-L363)将固定版本与本次请求的差异合并。[菜单选择会添加字段，未触发的手动 Skill 会被过滤](../../apps/server/src/orchmesh/platform/capabilities.py#L169-L208)。于是删掉没触发的 Skill 仍可能借旧试跑发布，反过来，用菜单触发了正确 Skill 的试跑却可能被拒绝。

[双账号实测](agent-publication-experiments-20261221.md)还发现，甲窗口停在旧版确认框，乙窗口改稿并试跑了新版。甲点击确认，现有服务发布了乙试的新版。只在提交事务里加锁解决不了这种情况，服务端还得知道甲当时看见了哪一版。

## 能交给官方实现多少

`AgentSpec` 来自 **Pydantic AI**。Harness 为部分能力提供从配置构造的入口，例如 [AskUser](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/ask_user/_capability.py#L165-L189)。[官方字段](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/spec.py#L69-L164)能描述模型、指令和能力，缺少平台的作者、试跑、发布对象和撤权规则。

| 能力 | 复用方式 |
| --- | --- |
| 指令、模型、工具、延迟答题 | 保留[现有 Agent 及动态工具集](../../apps/server/src/orchmesh/platform/agent.py#L249-L285)，[每轮传入](../../apps/server/src/orchmesh/platform/agent.py#L326-L336)经平台授权的模型、指令、Turn 和限额。试跑与正式运行只有输入和允许的资源不同 |
| 历史与故障恢复 | 沿用 Harness 的会话分支和 DBOS 的工作流。官方 [DBOSDurability](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L223-L255)在绑定 Agent 时准备持久执行。发布一次业务配置无需注册新工作流或重启 Worker |
| 配置校验与导入 | 用 Pydantic 严格校验平台允许的字段，嵌套资源也拒绝未知字段。将来如有运维维护的可信模板，可以用官方 Schema、文件读写和能力注册表。在导入边界显式转换，首版不存第二份 AgentSpec |
| 版本、发布资格、账号与权限 | 留给平台。试跑记录、当前候选、当前在线版本和资源授权都能用现有 PostgreSQL 事务检查 |

**为什么连指令都建议沿用现有传法。** 对锁定的 Pydantic AI 2.83.0、Harness 0.83.0 做了两组对照。

- [离线实验](agent-publication-spec-20261221.md)只换知识正文，两份冻结定义经默认 `AgentSpec.from_dict` 后相等。`tools`、`knowledge`、`knowledge_ids`、`skills`、`mcps` 都被忽略。严格模式可以报错，但仍需要平台解释这些字段。[逐次运行时](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/__init__.py#L3044-L3087)也只支持部分配置。
- [服务实验](agent-publication-experiments-20261221.md)仅把 `instructions=` 换成 `spec=`。含 `{{example}}` 的说明原本按原文到达模型，改后进入模板处理，因缺少可选依赖在请求发出前失败。安装依赖也会改变文本含义。[官方信任边界](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/docs/agent-spec.md#L107-L111)要求把配置来源视同构造代码。广场作者不应自行指定模型服务地址、读取环境变量或装配任意能力。

## 只需要维护哪些数据

```mermaid
flowchart LR
    A["报价助手 · 固定 ID"] --> D["可编辑草稿"]
    D -->|第一次试跑时固定| C["候选 V2"]
    A -->|目前上线| P["已发 V1"]
    T1["试跑订单甲"] --> C
    T2["试跑订单乙"] --> C
    R["昨天受理的任务"] --> P
    A -.->|作者认可乙后切换| C
    N["切换后受理的任务"] --> C
```

图中 V1、V2 便于阅读。数据库可继续用不透明 ID，候选未发布也有编号。无需让每次试跑消耗一个用户看到的发布序号。

两张表各有一条无法省去的关系。广场链接、作者和评论需要一个不随改稿变化的助手编号。旧任务恢复、不同人复用同一份定义、确认试跑又需要一个永远指向相同内容的版本编号。把全部正文复制到每个 Task 里，仍得另外解决无任务时的发布、同一版本识别和依赖撤销。把每次键入都变成版本，则要为从未试过的草稿维护历史。当前产品只需在开始验证时保存版本。

| 记录 | 建议保存的事实 | 可以删减 |
| --- | --- | --- |
| `AgentRecord`，原 `AgentDefinition` | `id, owner_id, draft, revision, candidate_version_id?, published_version_id?, archived_at?, created_at` | 独立的草稿表、重复名称和描述、额外的发布状态枚举。目录搜索需要时可对草稿字段建索引 |
| `AgentVersion` | `id, agent_id, definition, created_at`。固定作者确认范围内的内容及资源修订。首次上线时可一次性记录 `published_at, published_by, accepted_trial_task_id`，正文永不改写 | 试跑转正式时复制整份定义、单独的发布正文表、全局内容去重 |
| 现有 Task 与 TaskInput | 本次用途 `trial / live`、所选智能体和 `version_id`，输入、模型路由、平台指令、获准的资料和实际启用项。复用原有成功、失败、等待、停止与恢复 | 单独的 Trial、试跑专用执行器、扫描历史成功任务、用 `draft:` 前缀表达权限 |
| 对话 | 普通对话记智能体 ID。试跑对话绑定候选，可从首个根任务取得。历史展示每次实际采用的版本 | 给整段普通对话永久固定一个版本、给每次发布复制聊天记录 |

**草稿和版本有不同的校验规则。** 把 [Definition](../../apps/server/src/orchmesh/platform/catalog.py#L25-L40) 改名为 `AgentDraftInput`，保存作者选择的资源引用。由一个 `freeze_definition` 生成有类型的 `FrozenAgentDefinition`，包含确定的资源版本。共用描述、指令等字段。运行时只允许有类型的本次选择，避免任意字典覆盖指令或扩充权限。工具集合可去重，保留有意义的资料和指令顺序。

**只用一个并发修订号起步。** 编辑、产生新候选、发布、下架、归档都推进 `revision`。它用来识别过期页面，和某次试跑的 `version_id` 分工不同。草稿和上线互相冲突时要求刷新，先接受这一点。若将来允许多人并行编辑和独立发版，再拆分两个修订号。首版不提供直接重发任意旧快照，每一份版本只需保留第一次发布的证据。需要多次上下线审计时再加只追加的事件记录。

**创建能力可以精简。** 保留[默认助手的创建工具](../../apps/server/src/orchmesh/platform/admission.py#L87-L112)和所有权校验。删掉依赖 `creator`、`builder-v1` 的[旧创建器分支](../../apps/server/src/orchmesh/platform/authoring.py#L6-L26)，一并清理[知识选择](../../apps/server/src/orchmesh/platform/knowledge.py#L21-L30)及[观察视图](../../apps/server/src/orchmesh/platform/observation.py#L95-L101)的特殊编号判断。默认助手、广场助手和私有 Skill 试跑仍需按受信入口区分，创建和发布权限不能靠作者在提示词里声明。

## 从保存到上线

1. **保存草稿。** 网页与创建工具都提交预期修订号。按作者身份校验所有绑定，修改成功后清空候选，线上版本保持原样。无变化保存不使试跑失效。A 改成 B 再改回 A 也要求重新验证。管理员可代编辑，不能带入其私人账号或跳过作者确认。
2. **试运行。** 在受理第一条示例时锁住智能体，核对打开试跑窗口时的修订和当前资源。已有候选且冻结内容相同就复用，否则创建新版本。把它和 Task、DBOS 工作一起提交。后续同一试跑窗口只能跟进该候选。改稿或依赖变化后，沿用现有“重新试运行”按钮，另开空白对话。试运行默认不读写作者私人记忆，不自动带入日常文件，样例输入须明确选取。
3. **让作者看见依据。** 展示候选编号、示例输入和结果、这次实际使用的工具、尚未覆盖的绑定、谁的账号将生效。仅允许与发布条件相符的试跑成为依据。模拟调用、临时借用的个人工具及超出候选的授权标成预览。未触发可选 Skill 可照常确认，同时标出未覆盖项。会产生真实外部影响的工具单独授权。
4. **确认具体试跑。** 建议请求 `POST /agents/{id}/publish`，提交 `trial_task_id` 和 `expected_revision`。由按钮表达确认，删掉孤立的布尔开关。服务端从选中 Task 推导候选编号，忽略客户端提供的任意版本正文。默认由所有者确认。若允许管理员代发，另设明确权限并记录实际操作者。
5. **切换。** 一次短事务完成下列核对和写入。发布后返回选中的版本和最新修订号。作者看到“已发布，下一项新任务开始使用”，替换目前只提“新对话”的文案。

```text
锁定智能体，核对操作者、归档状态和预期修订
按 trial_task_id 查 Task，核对作者、助手、根试跑、成功结局和试跑条件
核对 Task.version_id 等于当前候选，并核对版本确实属于这个助手
锁定或条件校验相关资源修订，重新检查共享权限和冻结内容
记录首次发布依据，将 published_version_id 指向该候选，推进 revision
提交
```

对同一次已成功的确认重发，若仍是同一上线版本且首次回执匹配，可直接返回原结果，不改状态。下架或切换后收到过期确认，拒绝重新上线。冲突返回 409 并说明是稿件、绑定还是线上状态变化。没有权限时不返回私有对象信息。

例如作者打开确认框时，助手修订是 17，试跑 T42 用的是候选 V2。确认请求只需带 T42 和 17。另一个窗口先把草稿改到 18，即使它也完成了试跑 T43，服务端仍会拒绝原请求。若修订仍为 17 但知识条目已单独修改，重查资源时也要拒绝。

沿用[Skill 存稿的行锁、修订校验](../../apps/server/src/orchmesh/platform/skill_authoring.py#L143-L178)和[工具回执](../../apps/server/src/orchmesh/platform/skill_authoring.py#L181-L215)。多行按固定顺序加锁，事务内不请求模型或外部服务。资源校验要读到当前值，不能仅锁助手行。普通任务受理沿用[共享行锁](../../apps/server/src/orchmesh/platform/admission.py#L115-L139)，与发布及下架按事务先后确定哪版生效。可复用 [PostgreSQL 行锁](https://www.postgresql.org/docs/16/explicit-locking.html#LOCKING-ROWS)和[现有 Task 的 ORM 修订保护](../../apps/server/src/orchmesh/storage.py#L336-L337)。[SQLAlchemy 的版本检查](https://docs.sqlalchemy.org/en/20/orm/versioning.html)仅覆盖 ORM 刷新对象的路径。批量归档需要显式条件或加锁，客户端也要传入它看到的修订号。

## 升级以哪一刻为准

**是否在处理同一项工作，取决于已经受理的 Task。** 例如 V1 报价助手追问“发往哪里”，作者发布 V2。用户回答“上海”继续 V1。接着用户说“再算一份杭州的”，平台才为新任务选择 V2。

| 入口 | 建议选版与界面行为 |
| --- | --- |
| 回答追问、等待结束、DBOS 接管 | 继续 Task 已记录的版本、模型路由和会话起点。依赖失效时明确告知缺哪项许可，不能换成当前版继续原工作 |
| 网络断开后重发相同请求 | 先按所有者、对话、请求号和输入[找已受理的 Task](../../apps/server/src/orchmesh/platform/admission.py#L307-L350)。相同请求返回原 ID，不新建工作，也不重新授予资源访问权 |
| 同一对话下一次请求、从历史开分支、重做失败工作 | 选择受理时的当前发布版。界面显示旧版与新版，提交 `expected_published_version` 作为前提。若预览后版本又变，返回冲突并刷新。用户不可借该字段调用任意历史版 |
| 运行中的父任务首次委派 | 使用协作者发现结果里的确切版本。协作者已更新就重新发现，仍在授权范围内可自主选择。不给旧父任务自动扩大可转交的数据或工具范围 |
| 已委派工作继续、其他任务希望加入 | 已受理的工作保留原编号和原版本。新加入另查当前可用性、版本及授权，不能用 V1 结果冒充 V2。下架后拒绝新加入，已有领取者按当前许可领取 |

[当前对话入口](../../apps/server/src/orchmesh/main.py#L267-L280)、[历史分支](../../apps/server/src/orchmesh/main.py#L339-L382)和[发消息接口](../../apps/server/src/orchmesh/main.py#L514-L534)缺少对新根任务的版本预期校验。实测 V2 的模型请求里，**旧答案、旧文件名和 V2 新增的 `run_command` 同时出现**。这能证明可见范围发生变化，不能据此断言命令执行过或文件内容已被外发。

**升级提示应围绕用户资料。** 编辑名称或修正描述，且执行内容、目的地和权限均未变化，直接提示“本次使用新版”。新增执行能力、更换模型服务或 MCP 接收方、改变可见资料范围，先显示差异。指令或脚本变化且系统无法证明资料仍只流向原范围，也按敏感变更处理。让用户选择“同意新版沿用这些资料”或“用新版开始空白对话”。拒绝时仍可查看历史或完成旧追问。普通历史分支会继承内容，空白对话须切断旧会话、记忆、保存点和输入文件的自动继承。确认与具体版本及资料范围绑定，版本再次改变要重新评估。

## 资源到底固定到哪一层

固定助手的内容能说明当时选了什么。下一步是否允许读取或调用，还取决于当前授权。具体例子和撤权验收见[资源授权研究](resource-grants-20261221.md)。

| 资源 | 候选版本保存 | 正式使用时检查 |
| --- | --- | --- |
| Skill | 公开 Skill 的 ID、明确的修订、允许的触发方式。复用[现有修订和发布记录检查](../../apps/server/src/orchmesh/platform/skills.py#L437-L467) | 新版本发布不自动替换旧包。确认仍可用，手动项只在该请求确实触发时启用 |
| 知识 | 作者明确愿意共享的内容副本或不可变修订及来源。[当前实现](../../apps/server/src/orchmesh/platform/catalog.py#L87-L103)已复制标题、正文，同时保留来源编号 | 源文修改后，待发稿需要重试。已发版保留当时副本。撤销共享或要求清除资料时，须能定位受影响版本并阻断后续访问 |
| MCP | 连接用途、获批主体类型、目标服务、工具及参数范围、修订。默认只支持核准的公共只读服务或由使用者匹配自己的账号 | [现有冻结逻辑](../../apps/server/src/orchmesh/platform/mcp.py#L130-L150)只有 ID 和名称，[受理时](../../apps/server/src/orchmesh/platform/admission.py#L142-L148)才记录连接修订。应提前校验，列工具、调用和接收结果时复查。不得把私人令牌、密文或任意远端新增工具放进版本 |
| 文件、记忆和试跑样例 | 默认不随版本发布。共享模板须单独选择并形成固定资料 | 由当前用户、对话和 Task 决定。分支、子任务、结果复用分别检查，不自动转交 |
| 模型、平台指令和预算 | 固定作者有权选择的约束。平台选择的实际路由、默认指令和预算由[任务受理](../../apps/server/src/orchmesh/platform/admission.py#L230-L303)记录 | 版本相同仍可能用不同模型或账号。确认页应显示试跑环境和正式要求的差异，无法确保适用时提示使用者补齐条件 |

**发布前要决定什么可以公开。** 当前[任务所有者或管理员](../../apps/server/src/orchmesh/platform/observation.py#L327-L337)还可经[请求快照接口](../../apps/server/src/orchmesh/platform/observation.py#L624-L631)看到[模型输入中的系统指令](../../apps/server/src/orchmesh/platform/transcript.py#L255-L284)。精简广场响应同时也要审视这一入口。给作者明确预览会暴露的内容，调试视图按权限过滤。密钥及不允许使用者接触的资料根本不进入共享指令或模型上下文。

## 下架、归档和撤权

| 动作 | 新工作 | 已受理的工作 | 作者以后能做什么 |
| --- | --- | --- | --- |
| 普通下架 | 清空线上指针，从广场和协作者发现中移除。旧对话不再受理新任务 | 保留历史、追问、恢复和已授权的领取 | 保留草稿。首版清空候选，重新试跑并确认后再上线，旧确认不得复活 |
| 归档助手 | 包含下架，禁止再编辑、试跑和发布。普通评论入口同步关闭 | 默认同普通下架，不删除历史依赖 | 若产品提供恢复，恢复为未发布草稿。平台管理员的批量入口遵守相同规则 |
| 紧急撤权 | 阻断受影响的资源或版本，必要时同时下架 | 继续执行前检查。阻止新读取和外部调用，核验晚到结果，必要时停止相关沙盒和任务。外部操作结果未知时不自动重发 | 补齐授权或移除问题资源，经新试跑后发布。不能承诺收回已交付副本 |

**回到旧版本**首版只做“恢复为草稿”。例如 V3 用错模板，作者选 V1，界面展示差异并提示是否覆盖未保存修改。检查当前权限后把可编辑字段和来源引用恢复，缺失或失效的绑定要求重新选择。保留线上 V3，直至新候选验证并上线。若 V3 已有风险，先下架或撤权。不要仅凭旧快照编号重新开放原账号和权限。

清理无用试跑时，仍被候选、发布依据、Task、历史分支或恢复流程引用的版本必须保留。平台不使用数据库外键，所有指针都要检查归属，缺失时拒绝继续。先保留版本，待有清理需求再定义保留期和引用检查。

## 其他项目哪些值得借鉴

| 样本 | 查到的实现 | OrchMesh 取舍 |
| --- | --- | --- |
| Dify 1.21.0 | [独立 Agent](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/core/app/apps/agent_app/app_generator.py#L450-L521)可以绑定整段对话，[Chatflow 网页新请求](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/services/app_generate_service.py#L690-L719)按当前发布版选图。[提交时](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/repositories/agent/agent_app_repository.py#L911-L990)锁定并重查待发内容 | 采用按新任务选版、恢复时保留原版，以及锁内复核。补上对作者点选的具体试跑和 Skill 修订的检查 |
| n8n 3.6.8 Agents 模块 | [草稿和发布各有修订](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/entities/agent.entity.ts#L114-L155)，[发布](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-publish.service.ts#L871-L965)固定所选版本和 Skill | 采用独立的线上指针。单作者场景先共用一个并发修订，暂缓直接重发旧快照 |
| Langfuse 的提示词版本 | [官方说明](https://langfuse.com/docs/prompt-management/features/prompt-version-control)区分最新稿和 production 标签。[查询实现](https://github.com/langfuse/langfuse/blob/8c2cdc7bff426524d636f3081d38ab3bcb3bf10a/packages/shared/src/server/services/PromptService/index.ts#L130-L158)分别按确切版本或标签读取 | 采纳“新请求解析一次，已受理的任务保留确切编号”。一根上线指针已足够，无需通用标签或提示词服务 |

这些项目只作设计参考，未引入其运行服务或复制源码。[详细对照](agent-publication-peers-20261221.md)区分了各产品的不同入口与适用范围。

## 建议实施顺序

1. **先确保发布的是选中的内容。** 统一存稿和资源校验，加候选与并发修订，界面提交具体试跑。广场和调试输出一起收窄。验收并发确认、过期窗口、跨账号、两种 Skill 选择、知识变化与归档后发布。
2. **再开放带资源的使用和升级。** 固定 MCP 范围，区分试跑和正式账号。增加新任务的版本预期、敏感变更确认、拒绝继承的空白对话、协作者重新发现。验收普通升级和跨服务的历史隔离。
3. **最后完善下架和恢复。** 统一作者与管理员入口，验证下架与受理并发、等待中撤权、恢复旧稿、过期确认重放及版本清理。先支持恢复为草稿。更多发布环境、审批流、灰度路由、全量草稿历史均可等出现明确需求后再做。

本轮只在隔离副本验证部分规则。[可复现实验](agent-publication-experiments-20261221.md)列出代码改动、实测结果与未覆盖项。

下一步的[对话式创建研究](agent-authoring-20261221.md)沿用这里的候选版本，让作者从聊天里保存草稿、提交示例和确认发布。
