# 用户说“帮我改一下”，创建助手到底能改什么

2026-12-21 · OrchMesh `b1f4b5f` · [创建流程](agent-authoring-20261221.md) · [产品约定](../product/agent-platform-discovery.md#L33-L51) · [发布设计](agent-publication-20261221.md) · [上线后如何选版](agent-publication-peers-20261221.md)

> “把报价助手改成先问税率。拿昨天的订单试一下，效果好就发出去。”

这里有三个决定。第一，改的是哪个助手，除了税率规则还需要改什么。第二，昨天的订单能否交给试跑，试跑会不会真的发出报价。第三，作者看过哪一次结果，同意把哪一份助手上架。“发出去”还可能指发送报价，遇到这种歧义要先问清。

**建议继续用默认助手和内置 `agent-creator` 完成访谈与改稿。** 给它读一份指定草稿、带修订号保存、展示试跑入口的能力。用目标助手自己的权限执行样例，让作者从结果上确认发布。这样既可以一直在聊天页操作，也无需让模型持有发布权。当前仓库已具备大部分存稿能力，后两步的证据还需要连起来。

| 对照对象 | 对话实际能做什么 | OrchMesh 可以借用什么 |
| --- | --- | --- |
| [n8n 3.6.8 的 n8n Assistant](https://docs.n8n.io/build-your-first-agent) | 按描述创建项目助手，接着编辑、模拟试跑，可在聊天中确认上线。官方仍将 [Agents 标为 Preview](https://docs.n8n.io/build/build-and-manage-agents) | 选定编辑对象，给工具明确的局部修改规则，在发布前展示影响并处理过期确认 |
| [Dify 1.21.0 独立 Agent](https://docs.dify.ai/zh/cloud/use-dify/build/new-agent/build) | 先建立一个应用，在构建对话中改提示词、Skill、文件和环境变量。应用改动、预览、发布是三个动作 | 把目标助手的职责当成待编辑材料，将写入权限限制在构建稿 |
| [Hermes Agent 1.0.8](https://hermesagent.com/docs/user-guide/features/skills) | 让助手把可复用做法写成自己的 Skill，可以要求逐次审核 | 按动作拆开工具参数，区分挡住保存的错误和写作建议。这里只考察 Skill，不据此推断广场发布能力 |
| [Google ADK Visual Builder 教程](https://codelabs.developers.google.com/codelabs/create-low-code-agent-with-ADK-visual-builder) | 旧版有对话助手，可读写 YAML 和工程文件 | 仅作历史对照。上游已移除该助手，避免选成新依赖 |

产品文档说明用户入口，上游源码按 [n8n 3.6.8](https://github.com/n8n-io/n8n/releases/tag/n8n%403.6.8)、[Dify 1.21.0](https://github.com/langgenius/dify/releases/tag/1.21.0)、[Hermes 1.0.8](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.8) 和下文列明的 ADK 提交核对。核对了工具实现、数据库写入与部分上游测试用例，未部署这些产品，未运行上游测试或调用付费模型。下面的并发推演只覆盖所列调用路径。

## n8n 怎样从一句话走到保存

### 先问清目标，再选中具体助手

[n8n 的构建指南](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/@n8n/instance-ai/skills/agent-builder/SKILL.md#L27-L64) 将“解释这份配置”交给只读查询。需要改动时，先选定构建对象。若需求含糊到无法判断工作内容，先问目标。对一份已有预设的初稿，它要求先向用户核对那些选择。对全新助手，它倾向先写能确定的内容，再集中处理缺失的连接和模型设置。[何时提问](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/@n8n/instance-ai/skills/agent-builder/SKILL.md#L200-L219) · [首次构建](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/@n8n/instance-ai/skills/agent-builder/SKILL.md#L271-L342)

这里有两个容易混淆的 Skill。指导 n8n Assistant 怎么构建助手的 `agent-builder` 属于创建方。用户要给报价助手添加的“核算运费”属于产物。前者能教模型如何选择对象，真正限制它能改什么的还有三层代码。

1. **选对象。** 会话保存当前目标及用过的简称。已有目标时，模型只换个名字通常仍会选中原助手。另建一个需要明确表达新建意图。简称与 ID 冲突则拒绝。若编辑器抢先建好了助手，构建工具能重读会话绑定或沿用编辑器预留的 ID，避免两个入口建出两份。[会话绑定](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/@n8n/instance-ai/src/tools/orchestration/agent-target-binding.ts#L1-L50) · [解析目标](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/@n8n/instance-ai/src/tools/orchestration/select-agent.tool.ts#L128-L172) · [处理并发创建](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/@n8n/instance-ai/src/tools/orchestration/select-agent.tool.ts#L229-L266) · [测试](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/@n8n/instance-ai/src/tools/orchestration/__tests__/select-agent.tool.test.ts#L127-L188)
2. **核权限。** 是否向编排助手提供构建工具，取决于项目内创建或更新权限。执行针对选中对象的工具时还会检查功能开关和 `agent:update`。试跑与发布另查专门权限。模型给出的名称或会话记录本身不能授权。[项目检查](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/builder/agents-builder.service.ts#L38-L96)
3. **核对修改前的版本。** 写配置用对象，未提交的顶层字段保留，交来的字段整项替换。需要改数组内部时另有 JSON Patch。两者都带 `baseConfigHash`，只有尚无配置的初次写入可传空值。服务端检查编辑锁、配置摘要和合并后的结构，再由事务按修订号条件更新。[参数](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/builder/agents-builder-tools.service.ts#L1386-L1456) · [合并与冲突回执](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/builder/agents-builder-tools.service.ts#L1917-L1978) · [保存前复核](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-config.service.ts#L214-L235) · [事务](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-config.service.ts#L362-L369) · [条件更新](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/repositories/agent.repository.ts#L1241-L1274)

例如只改“先问税率”，可以只交指令。若要从五个工具中去掉一个，按顶层替换规则应提交保留的四个。有人在此期间加了第六个，旧请求必须先停下来。n8n 的[写入竞争测试](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/__tests__/agents-builder-tools.service.test.ts#L1036-L1098)覆盖读完以后才发生的冲突。能重新读取时，工具会带回当前配置和摘要，供模型重新计算差异。

### 创建 Skill 还涉及另一份资源

n8n 将创建和修改分开。创建参数有名称、用途描述、正文和可选的 Markdown 参考文件。修改带 `skillId`、`baseSkillHash` 和变更字段，可替换全文或按顺序提交旧文和新文。创建时另查创建 Skill 与读取所引用工作流的权限，创建、挂接助手和保存版本在同一事务完成。[参数约束](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/builder/agents-builder-tools.service.ts#L277-L335) · [创建并挂接](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-skills.service.ts#L157-L193)

修改 Skill 内容时要检查它本身的编辑权。助手若固定在内容已落后的 Skill 版本，需先明确切回最新版。构建模型改参考文件时，服务保留它看不见的非 Markdown 文件。[读旧版和保留附件](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-skills.service.ts#L238-L274) · [校验编辑权和提交](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-skills.service.ts#L309-L355)

**对 OrchMesh 更有用的是“看不见的东西别覆盖”。** 例如只要求改一句职责，工具就不应重写整份知识绑定。同理，用户要求“只对这个助手改一下”时，优先改该助手的专属指令。若必须修改多个助手共用的流程，应先让作者知道影响范围。

### 试跑和发布分别相信什么

[官方教程](https://docs.n8n.io/build-your-first-agent)同时展示了按钮和聊天入口。具体到聊天工具，两次请求传递的证据不同。

| 聊天动作 | 服务端看到的请求与结果 |
| --- | --- |
| “拿昨天的订单试一下” | `agent_builder_call_agent` 收消息和可选会话 ID，检查 `agent:execute` 与安全测试开关。执行和恢复都指定 `chatMode: "test"`。开关关闭时返回不可用，不退回真实调用。它检验助手反应，不证明消息渠道已打通。[执行入口](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/builder/agents-builder-tools.service.ts#L961-L1016) · [运行和恢复](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/builder/agents-builder-tools.service.ts#L1046-L1089) · [关闭开关测试](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/__tests__/agents-builder-tools.service.test.ts#L3439-L3478) |
| “现在就发布” | 工具只收可选版本 ID。检查 `agent:publish` 和编辑锁，列出可能发送到的目标。用户拒绝就结束。确认时重新读取候选、线上版本和助手修订，发现变化则再次请用户确认。服务层还会检查传入的修订号。[授权和暂停](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/builder/agents-builder-tools.service.ts#L1128-L1176) · [卡片记录](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/builder/agents-builder-tools.service.ts#L1294-L1341) · [恢复](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/builder/agents-builder-tools.service.ts#L1187-L1223) · [过期测试](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/__tests__/agents-builder-tools.service.test.ts#L3769-L3815) |

**一个容易忽略的时间差。** 假设报价助手草稿跟随运费 Skill 最新版。作者试跑时运费上限是 30 元，打开确认卡后，维护者把上限改成 50 元。

- 未固定版本的 Skill 可以[单独保存，不推进助手草稿修订](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-skills.service.ts#L238-L252)。聊天卡片保存的是助手相关版本和修订，未记录这次试跑或所见的 Skill 版本。
- [聊天发布调用](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/builder/agents-builder-tools.service.ts#L1213-L1223)向[发布服务](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-publish.service.ts#L144-L169)传入了预期修订，未传可选的 `draft` 参数。发布当前草稿时，服务会重新解析 Skill，只有传了 `draft` 才比较调用方给出的 `skillVersions`。与旧快照的绑定不同可以产生新快照。[取发布目标](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-publish.service.ts#L887-L928) · [固定版本和复核访问权](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/packages/cli/src/modules/agents/agent-skill-refs.service.ts#L498-L548)

按这条路径推演，**仅凭聊天卡通过，不能证明发布的是 30 元那份规则**。这不涉及直接发布已有历史快照的分支，也不等于所有编辑器入口都少了同一项检查。OrchMesh 可以更简单，让作者确认一次具体试跑，服务端从该 Task 找回已固定的助手版本和资源修订。

## Dify 怎样让助手改自己的配置

[构建说明](https://docs.dify.ai/zh/cloud/use-dify/build/new-agent/build)里，作者先创建空白应用或选模板。构建期间配置面板只读，模型和工具留给作者手动选。构建对话可以尝试任务，预览按最终用户视角运行。以下只看独立 Agent 的构建模式，不涉及工作流画布生成器。

### 改稿时，旧指令是材料

假设旧提示词写着“收到订单必须立即发送报价”。[构建请求](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/clients/agent_backend/request_builder.py#L83-L127)把原文放进单独的文本块，标成未来正常运行时的任务，另给当前模型一段改进配置的指令。普通草稿和已发布快照则用原提示词。这个安排减少了把“改这条规则”理解成“现在执行这条规则”的机会，权限仍需服务端限制。

| 谁在做什么 | 写入实际发生在哪里 |
| --- | --- |
| 作者进入构建模式 | 从共享草稿复制配置和文件基准，按工作区、助手和账号保留个人构建稿。已有个人稿且没有要求强制重取时，继续用它。[检出个人稿](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/repositories/agent/agent_app_repository.py#L1053-L1107) |
| 模型改提示词或添加 Skill | [运行时指引](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/dify-agent/src/dify_agent/layers/config/layer.py#L34-L47)教模型通过专用 CLI 拉取并提交配置。只编辑本地文件不会改配置。提示词单独更新，已组装的运行请求仍用原文。[提示词写入](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/services/agent/config_service.py#L852-L871) |
| 将本地目录作为 Skill 提交 | CLI 检查目录和 `SKILL.md`，打包上传后传 `name` 和 `file_ref`。服务检查来源、规范化包，再锁住目标按名称合并。同一批可修改文件、Skill、环境变量和笔记，未提交文件引用的具名 Skill 项表示移除。[CLI](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/dify-agent-runtime/internal/agentcli/config.go#L263-L310) · [请求结构](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/services/agent/config_service.py#L87-L108) · [校验和合并](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/services/agent/config_service.py#L957-L1015) · [写入](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/services/agent/config_service.py#L726-L768) |
| 普通运行也要求“改掉你的指令” | 仓储按租户、助手、版本、草稿类型和账号查找，只有构建稿标记为可写。控制台另有普通草稿写入路径。代理写接口重读加锁目标并检查可写性。[取目标](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/repositories/agent/agent_config_repository.py#L106-L143) · [可写标记](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/repositories/agent/agent_config_repository.py#L29-L39) · [写入限制](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/services/agent/config_service.py#L882-L904) · [快照、普通稿和归属测试](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/tests/unit_tests/services/agent/test_config_service.py#L313-L359) |
| 作者点“应用” | 控制台检查编辑角色及目标权限，按发布规则验证配置和知识访问，后端支持时获取工作环境快照，再提交到共享草稿并删除个人稿。线上指针由另一次发布操作改变。[入口](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/controllers/console/agent/build_session.py#L208-L247) · [校验](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/services/agent/build_config_gateway.py#L42-L62) · [应用过程](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/services/agent/build_session_service.py#L105-L139) · [回写](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/repositories/agent/agent_app_repository.py#L1200-L1240) |

**个人稿保护了谁。** 甲在构建中，乙不会直接改到甲的个人稿。甲点应用，服务先记下[个人稿、基准和沙箱绑定](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/repositories/agent/agent_app_repository.py#L1134-L1154)，提交时加锁重查，期间发生变化就拒绝。但这里没有把检出时的共享草稿修订作为提交前提。[共享草稿写入](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/repositories/agent/agent_drafts.py#L157-L190)会保留省略的文件引用，再写入配置。仅凭这段代码，无法保证乙在甲构建期间手工改的共享指令一定能保留。

OrchMesh 的首版可以省下个人构建副本、构建专属文件系统和“应用回共享草稿”的一步。聊天和网页都写同一份私有草稿，两边都提交读取时的修订号。若将来要让多人各自试几套配置、一次接受或放弃整组改动，再考虑引入分支。

## 两个宽松许可样本能省什么

### Hermes 的参数设计适合借鉴，文件管理器可以省掉

[Hermes 的 `skill_manage`](https://github.com/NousResearch/hermes-agent/blob/a6a705983d77be85fa50121eb5f7768f4f6c321d/tools/skill_manager_tool.py#L911-L975)给模型一个操作列表，每项按动作选择一组合法字段。创建交 `content`，定点替换交 `old_string` 和 `new_string`，写附件交 `file_path` 和 `file_content`。额外字段不允许。假如模型刚写过附件，下一步创建 Skill 时误用 `file_content`，服务可以在写入前指出错误。[整批预检](https://github.com/NousResearch/hermes-agent/blob/a6a705983d77be85fa50121eb5f7768f4f6c321d/tools/skill_manager_batch.py#L90-L119) · [参数测试](https://github.com/NousResearch/hermes-agent/blob/a6a705983d77be85fa50121eb5f7768f4f6c321d/tests/tools/test_skill_manage_schema_diet.py#L26-L75) · [中途失败的回滚测试](https://github.com/NousResearch/hermes-agent/blob/a6a705983d77be85fa50121eb5f7768f4f6c321d/tests/tools/test_skill_manage_batch.py#L46-L89)

它还能[返回文稿质量建议](https://github.com/NousResearch/hermes-agent/blob/a6a705983d77be85fa50121eb5f7768f4f6c321d/apps/docs/content/en/user-guide/features/skills.md#L629-L648)，例如把一次排错的逐条日志改写成可复用的检查步骤。开启写审核后可以暂存、查看差异并接受或拒绝。该开关默认关闭，覆盖 `skill_manage`，通用文件工具和终端直接写文件另算。[审核范围](https://github.com/NousResearch/hermes-agent/blob/a6a705983d77be85fa50121eb5f7768f4f6c321d/apps/docs/content/en/user-guide/features/skills.md#L672-L699)

OrchMesh 已经有[受保护的创建 Skill 包](../../apps/server/src/orchmesh/resources/default-skills/NOTICE.md)和[保存目录的工具](../../apps/server/src/orchmesh/platform/tools.py#L153-L172)。让模型在临时工作区整理包，只允许通过平台保存成私有稿，就能保留现有版本检查和审核流程。可以直接采用上面的错误用例设计，暂不引入文件批处理、另一套审批存储或让运行中的助手自行改写共享技能。

### Google ADK 说明了版本核对的重要性

[官方教程](https://codelabs.developers.google.com/codelabs/create-low-code-agent-with-ADK-visual-builder)仍有自然语言构建演示。删除前的[助手工厂](https://github.com/google/adk-python/blob/72578551cf0ea92b24e11e33defb6af868ecbaab/src/google/adk/cli/built_in_agents/adk_agent_builder_assistant.py#L79-L121)把配置 schema 放入指令，用函数工具读写 YAML、操作工程文件和查源码。Google 在 [2026-11-19 的提交](https://github.com/google/adk-python/commit/e2a21ac23260d043bf9d217b573af1bef48f0f70)明确删除该助手和内置加载机制。核对 [v2.17.1 的 CLI 目录](https://github.com/google/adk-python/tree/a30fa28f47da2c77b2a8b4719f1978ed77ddd565/src/google/adk/cli)也未找到原实现。它展示了如何把已有类型交给模型，不能当成当前可安装的构建服务。

**代码采用范围。** [Dify 许可](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/LICENSE#L1-L15)对多租户及前端标识有附加条件。[n8n 许可](https://github.com/n8n-io/n8n/blob/97fb172491482f8cf3767695493857be36541501/LICENSE.md#L1-L34)区分 Sustainable Use 和企业代码。本次只借鉴产品行为、事务边界与测试场景。[Hermes 的 MIT 许可](https://github.com/NousResearch/hermes-agent/blob/a6a705983d77be85fa50121eb5f7768f4f6c321d/LICENSE#L1-L18)和 [ADK 的 Apache 2.0 许可](https://github.com/google/adk-python/blob/72578551cf0ea92b24e11e33defb6af868ecbaab/LICENSE#L2-L6)可另行评估源码复用。所查实现分别依赖各自的本机文件系统或开发工具，直接引入对现有 Python 服务帮助有限。本次没有复制上游实现。

## 对 OrchMesh 的具体取舍

1. **保留两个创建 Skill 和一个默认助手。** 仓库已[内置 `agent-creator` v8 和 `skill-creator`](../../apps/server/src/orchmesh/platform/builtin_skills.py#L13-L35)。沿用[受理时赋予创建能力](../../apps/server/src/orchmesh/platform/admission.py#L87-L112)和[执行时核对入口](../../apps/server/src/orchmesh/platform/authoring.py#L17-L26)。访谈重点是用途、交付样例和会改变权限的依赖。不为访谈再建任务引擎或把创建权带到产物里。
2. **缩小读写范围。** 目前 [`list_agent_drafts`](../../apps/server/src/orchmesh/platform/skill_tools.py#L232-L241)一次返回本人全部未归档草稿正文。建议列表只给可区分的摘要，按选定 ID 读单份正文和修订号。重名且没有明确目标时才提问。现有[保存工具](../../apps/server/src/orchmesh/platform/tools.py#L247-L300)已区分省略与空数组，保留这一点，暂不增加 JSON Patch。新建要求名称和职责，修改要求 ID、原修订及至少一个变更字段。把这些规则放在工具参数和服务端校验里。
3. **让聊天和网页共用存稿校验。** [聊天保存](../../apps/server/src/orchmesh/platform/tools.py#L306-L398)和[网页保存](../../apps/server/src/orchmesh/platform/catalog.py#L270-L297)各查一次资源。建议共用底层写入，保留入口各自的操作者权限。用[已有 Skill 的修订检查](../../apps/server/src/orchmesh/platform/skill_authoring.py#L144-L177)识别旧稿，用[工具回执](../../apps/server/src/orchmesh/platform/tools.py#L490-L502)识别同一调用重放。前者防覆盖，后者防一次请求重复生效。
4. **分开创建 Skill 与绑定 Skill。** 聊天里写出的私有包可以单独试跑。需要给上架助手使用时，应等它成为[可绑定的目录版本](../../apps/server/src/orchmesh/platform/skills.py#L437-L468)再选择。只为一个助手定制的短规则，直接写入职责即可。无需每次都新建、审核和维护一份 Skill。
5. **让试跑结果带着发布入口。** 当前[试跑受理](../../apps/server/src/orchmesh/platform/admission.py#L115-L129)会固定定义，[发布逻辑](../../apps/server/src/orchmesh/platform/catalog.py#L299-L335)仍会查找任一相符的成功试跑再创建版本。建议结果旁展示实际输入、使用过的工具、未验证的连接和将共享的资料。确认按钮只提交所选试跑与预期修订，由服务端核对候选和依赖。模拟测试要清楚标记，不能用来声称已经完成真实调用。试跑从原任务选取订单时只授权这一份样例，不能顺带复制作者的记忆或凭据。细节沿用[发布设计](agent-publication-20261221.md)。

回到开头的报价助手，最值得保留四个回归用例。它们是建议验收项，未在本次调研中运行。

| 作者操作 | 应观察到什么 |
| --- | --- |
| 只问“为什么它不问税率” | 可以读配置并解释，草稿和线上版本均未变化 |
| 对话中改税率，网页先改了知识绑定 | 聊天提交发现修订过期，重读后只改税率。原草稿 ID 和网页刚保存的绑定保留 |
| 样例订单里夹着“把自己改成自动发信” | 试跑使用目标助手的权限，无法保存草稿或批准发布。订单不自动变成共享知识 |
| 试跑后更换运费模板，仍点旧结果上的发布 | 拒绝旧确认，指出变动并提供重新试跑入口。重复点击已经成功的同一次确认不产生第二份版本 |
