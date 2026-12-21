# 助手更新后，昨天的对话还用哪一版

2026-12-21 · OrchMesh `b1f4b5f` · [发布设计](agent-publication-20261221.md) · [服务对照](agent-publication-experiments-20261221.md) · [产品约定](../product/agent-platform-discovery.md#L33-L51)

**先看用户是在回答昨天的追问，还是给助手派了新工作。** 报价助手 v1 问“用哪个仓库”，夜里作者发布 v2。用户回答“华东”时，原 Task 仍按 v1 做完。稍后用户说“再给我一份含税报价”，即便在同一对话，也已是新 Task，按 OrchMesh 的约定应使用 v2。

两种动作都能在聊天框里发生。界面可以在等待问题旁标明“继续 v1 的任务”，新请求旁显示“本次起使用 v2”。升级后如果会把旧报价发往新服务，应先让用户选择可转交的资料，必要时另开分支。**能读到昨天的历史，不代表今天可以把它发给新接收方。**

以下核对 [Dify 1.21.0](https://github.com/langgenius/dify/releases/tag/1.21.0) 和 [n8n 3.6.8](https://github.com/n8n-io/n8n/releases/tag/n8n%403.6.8) 的官方文档、对应提交和测试源码。未部署这两个产品，也未执行上游测试。文档描述产品入口，源码结论只覆盖注明的路径。

## Dify 的两种对话策略

| 场景 | 独立 Agent App | Chatflow 网页 |
| --- | --- | --- |
| v1 运行中，作者继续编辑 | 调试可用普通草稿或个人构建草稿。已发布的运行按选定的配置快照读取。[选择草稿或快照](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/core/app/apps/agent_app/app_generator.py#L450-L493) · [执行时重取](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/core/app/apps/agent_app/app_generator.py#L280-L315) | 调试默认取草稿。Web App 和 Explore 发起新请求时不接受前端指定的工作流版本，服务端按当前发布指针取图。[入口](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/services/app_generate_service.py#L317-L347) · [版本选择](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/services/app_generate_service.py#L690-L719) · [发布指针](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/services/workflow_service.py#L332-L353) |
| v2 上线后接着聊 | 已绑定 v1 的对话继续用 v1。新对话或尚无绑定的对话用 v2。绑定已失效、归属不符或长期文件快照不匹配时拒绝继续。[绑定读写](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/core/app/apps/agent_app/session_store.py#L63-L81) · [归属校验](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/core/app/apps/agent_app/app_generator.py#L495-L520) · [上游三个测试](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/tests/unit_tests/core/app/apps/agent_app/test_app_generator.py#L1154-L1234) | 保留对话编号，新的生成请求使用 v2。若是暂停后的同一次执行，则按执行配置中的工作流编号加载，并从原运行记录恢复图。缺少所需记录会报错。[区分对话与配置](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/core/app/apps/advanced_chat/app_generator.py#L181-L235) · [恢复入口](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/core/app/apps/advanced_chat/app_generator.py#L732-L752) · [读取运行图](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/core/app/apps/base_app_generator.py#L93-L99) |

独立 Agent 先检查当前仍有可调用的发布快照，再读对话绑定。首次创建绑定时，配置版本、类型和长期文件的基础快照一起记录。这种做法适合依赖旧工作环境的长对话。Chatflow 的策略更接近 OrchMesh。上表中的 Chatflow 结论限于网页路径，Chatflow 的 Service API 另有[指定已发布版本的入口与套餐检查](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/controllers/service_api/app/completion.py#L416-L453)。

### 试跑通过还缺哪一步

[Dify Agent 构建说明](https://docs.dify.ai/zh/cloud/use-dify/build/new-agent/build)给出了一个实际反例。关闭知识库的 API 访问后，构建和预览仍可能查到内容，发布后的助手却无法检索。另一个差异是构建模式可把文件留作助手的长期配置，普通运行新增的内容是临时的。OrchMesh 应让作者看到哪些资料会公开，试跑上传件和工作目录默认留在原任务中。

Dify 独立 Agent 的发布过程值得借鉴。

1. 先读出待发配置、草稿编号、当前发布快照和长期文件快照，再检查模型、资料归属与资源授权。[读取候选](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/repositories/agent/agent_app_composer_queries.py#L167-L189) · [发布校验](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/services/agent/app_composer.py#L94-L132)
2. 提交时锁住助手并重新读取，候选发生变化就拒绝。随后在同一事务写知识绑定、配置快照、当前指针、草稿基准和 Skill 绑定。[事务实现](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/repositories/agent/agent_app_repository.py#L911-L990)
3. 恢复历史版本时先验证文件引用，改写共享草稿及长期文件基准，线上指针原样保留。官方把 Agent 历史恢复列为 Cloud Professional 和 Team 功能。[恢复实现](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/repositories/agent/agent_version_repository.py#L122-L180) · [Agent 发布说明](https://docs.dify.ai/zh/cloud/use-dify/build/new-agent/build) · [另见 Chatflow 版本管理](https://docs.dify.ai/zh/cloud/use-dify/build/version-control)

这能发现**发布校验期间**草稿内容、线上快照或长期文件基准的变化。若作者昨天试过 v1，今天点发布前草稿已经变成 v2，服务端两次读到的都可能是 v2。要证明作者同意发布试过的那份内容，仍需把确认动作指向具体的试跑记录。

### 固定了助手，模板仍可能变化

Dify 工作空间 Skill 的[发布绑定](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/repositories/agent/agent_skill_bindings.py#L10-L38)保存助手配置快照编号、Skill 编号和优先级。[运行时查询](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/services/skill_management_service.py#L2463-L2509)会按助手快照筛绑定，再通过 `Skill.latest_published_version_id` 取得包。即使固定助手 v1，只要同一个模板 Skill 发布了新版，这条查询就可能返回新版模板。这个结论限于工作空间 Skill，[配置内直接携带的包另有读取路径](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/services/agent/config_service.py#L248-L292)。

## n8n Agents 把草稿、版本和发布记录分开

这里看的是 [Agent Builder](https://docs.n8n.io/build/build-and-manage-agents) 的项目助手。n8n 还有[工作流版本历史](https://docs.n8n.io/build/manage-workflows/view-change-history)，其保留期和套餐规则不能直接套给助手。

**保存和发布使用不同的修订号。** `versionId` 指向当前保存的定义，`activeVersionId` 指向线上版本，空值表示下架。`revision` 防止旧页面覆盖新草稿，`publicationRevision` 防止两个发布或下架请求同时改写线上状态。修改带凭据的渠道连接也会推进后者。[字段](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/entities/agent.entity.ts#L114-L155) · [发布条件更新](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/repositories/agent.repository.ts#L1186-L1212) · [草稿条件更新](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/repositories/agent.repository.ts#L1241-L1274)

这两种并发可以分别处理。

- **发布选定的旧版时，另一人保存了新版草稿。** n8n 可以上线选定的快照，并保留新草稿。如果点的是当前草稿，且提交时附带了选中的草稿编号和 Skill 版本，生成快照时发现任一项变化就会拒绝。[捕获候选](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-publish.service.ts#L871-L935) · [对应测试](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/__tests__/agent-publish.service.test.ts#L260-L343)
- **两人都从同一次发布状态开始，一人发布，一人下架。** 实际发生切换时，提交事务要求数据库的发布修订号仍等于服务端先前读到的值，失败方收到冲突。成功方在同一事务更新指针并写事件。这里保护服务端读取之后的竞争，编辑器入口另查写锁，不能据此声称任何过期页面都能被识别。[控制器](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-publish.controller.ts#L33-L91) · [上线事务](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-publish.service.ts#L938-L965) · [下架事务](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-publish.service.ts#L848-L869) · [并发测试](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/__tests__/agent-publish.service.test.ts#L1448-L1507)

**试跑与实际调用。** 官方允许预览当前草稿。源码还区分真实预览和受功能开关控制的模拟测试。新会话明确要求模拟而功能未开时，请求失败。已标为测试的会话重启后仍按测试处理。依赖连接的模拟环境在下一轮会重新核对连接与凭据可用性。[模式选择](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-test-run.service.ts#L267-L294) · [会话恢复和开关](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/simulation/simulation-session.service.ts#L258-L286) · [连接变化时重建](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/simulation/simulation-session.service.ts#L153-L222)

因此，预览时要说明哪些工具会真实调用，哪些只做模拟。模拟成功仍需另查线上账号的权限。

**恢复到草稿与切换线上版本。** 把 v1 恢复成草稿会产生新版本编号，保留当前凭据渠道并恢复 v1 固定的 Skill。直接重发 v1 则校验 v1 的配置与当前连接，核对 Skill 是否仍可用，再切换指针。两次使用同一个 v1 快照可以对应两段不同的上线时间。[恢复草稿](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-publish.service.ts#L573-L633) · [重发校验](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-publish.service.ts#L225-L266) · [Skill 版本与授权](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-skill-refs.service.ts#L498-L548) · [发布时间线](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-publish.service.ts#L789-L815)

**下架保留草稿和发布记录。** 重复发布正在使用的 v1 时跳过重复切换。下架后重新启用 v1，可以复用原有快照并新增上线事件。归档另外限制编辑，解除归档不会自动上线。[重复发布和下架测试](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/__tests__/agent-publish.service.test.ts#L844-L896) · [归档测试](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/__tests__/agent-publish.service.test.ts#L1873-L1909)

### 新委派、续聊和恢复各自如何选版本

| 入口 | 源码能证明的行为 |
| --- | --- |
| 生产环境新委派 | 父助手引用子助手编号，不预先固定版本，委派时重新解析其线上版本。子助手已下架则拒绝。恢复时可以传已有快照或历史版本。[父助手构建](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-runtime-reconstruction.service.ts#L1335-L1356) · [解析顺序](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/sub-agents/sub-agent-source-resolver.ts#L49-L147) |
| Public API 旧会话发新消息 | 校验会话归属，用旧线程和用户记忆范围进入发布版路径。运行环境重建时读当前发布版，发布后清缓存。这里看不到把整段会话长期固定到第一版的规则，也未验证多节点缓存失效时延。[旧会话](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-test-run.service.ts#L347-L390) · [生产运行](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-execution-orchestrator.service.ts#L2152-L2192) · [加载发布版](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-runtime-cache.service.ts#L348-L360) · [重建来源](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/utils/agent-published-snapshot.ts#L45-L66) · [提交与清理](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-publish.service.ts#L176-L205) |
| 工作流调用助手，等待工具审批后恢复 | 支持暂停的调用会保存配置、运行资源和记录参数。恢复前核对线程，缺快照就报错，再用快照重建运行环境。这条证据仅限工作流调用路径。[保存内容](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-workflow-execution.service.ts#L1092-L1104) · [写入与恢复](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-workflow-execution.service.ts#L957-L1006) |

## 在 OrchMesh 里复用什么

已有[助手定义和版本](../../apps/server/src/orchmesh/storage.py#L88-L113)、[试跑快照](../../apps/server/src/orchmesh/platform/admission.py#L115-L139)、[任务版本和执行配置](../../apps/server/src/orchmesh/platform/admission.py#L266-L298)。保留 FastAPI 和 PostgreSQL 的业务事务，继续由 DBOS 恢复原 Task。以下是可验收的设计建议，尚未改动运行代码。

| 情况 | 建议与预期行为 |
| --- | --- |
| 昨天试跑成功，今天作者或管理员改了草稿 | [现有发布入口](../../apps/server/src/orchmesh/platform/catalog.py#L299-L335)接受确认标志，查找任一成功且定义匹配的试跑。建议让确认携带具体试跑 Task 和候选版本，核对归属、成功结果、依赖及作者看到的线上修订。旧确认不能发布后来改动的内容。重复提交同一确认只生成一次上线记录 |
| 报价模板、库存连接或资料发生变化 | 保留[固定 Skill 修订](../../apps/server/src/orchmesh/platform/skills.py#L437-L468)与[知识副本](../../apps/server/src/orchmesh/platform/catalog.py#L87-L103)。[发布定义中的 MCP](../../apps/server/src/orchmesh/platform/mcp.py#L130-L149) 目前只记编号和名称。建议把[受理时才记录的连接修订](../../apps/server/src/orchmesh/platform/admission.py#L142-L149)提前到试跑和发布，目标或授权范围变化要求重新确认。密钥不进入定义。发布前再按实际使用者所需的权限检查，明确哪些连接需自行绑定。[本地双账号实验](resource-grants-experiments-20261221.md) |
| v2 上线后恢复旧工作，随后再找库存助手 | 恢复和原委派重放保留原版本。新委派选择当前可用版，若发现时的编号已经过期，重新发现后再受理。新增复用者仍需核权，不能借旧任务绕过下架。[重放与新建委派](../../apps/server/src/orchmesh/platform/coordination.py#L159-L239) · [版本冲突](../../apps/server/src/orchmesh/platform/admission.py#L131-L139) |
| 用户在旧对话继续，v2 新增外部接收方 | 新 Task 标出即将使用的版本与新增接收方。授权未扩大前禁止新增外发。可沿用[对话分支](../../apps/server/src/orchmesh/platform/session_forks.py#L11-L54)筛选历史和文件，另查旧消息、工作区保存点是否适合带入。分支本身不能清除已写入的敏感数据 |
| 需要回滚、下架或紧急停用 | 首版可先支持把历史定义恢复到草稿，再试跑确认。需要快速回滚时再加直接重发，重新查依赖并追加上线事件。[现有归档](../../apps/server/src/orchmesh/platform/catalog.py#L337-L375)只设归档标志，评论入口仍按发布指针检查。若增加下架，应统一关闭新增调用及新增复用，另行决定评论可见性。紧急撤权还需拦截原工作后续访问与交付，参见[撤权规则](resource-grants-20261221.md) |

[产品约定](../product/agent-platform-discovery.md#L45-L51)把下架和删除列为待定能力。恢复、重新发布、停止新调用、删除历史应作为不同操作讨论。

**复用边界。** [Dify 许可](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/LICENSE#L3-L18)在 Apache 2.0 基础上另有多租户和前端标识条款。[n8n 许可](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/LICENSE.md#L3-L35)列出分支限制、企业代码适用范围及 Sustainable Use License 的用途和分发限制。本次只借鉴版本选择、写入条件和测试场景。直接复用的是 OrchMesh 已有的版本、试跑、任务和对话分支实现，无需接入另一套执行引擎。
