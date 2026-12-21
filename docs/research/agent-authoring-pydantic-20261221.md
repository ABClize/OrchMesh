# 默认助手怎样边聊边改稿，发布时谁来确认

2026-12-21 · OrchMesh `b1f4b5f` · [创建流程](agent-authoring-20261221.md) · [实验脚本](../../.scratch/task-data-model/authoring_output_probe.py) · [试跑与发布](agent-publication-20261221.md) · [AgentSpec 的适用范围](agent-publication-spec-20261221.md)

**沿用默认助手的同一轮对话。用 Harness 的 AskUser 澄清需求，用 Pydantic AI 的函数工具保存修改。发布保留作者点击的独立操作，按钮可以放在对话里。** 这样，作者说“只改个名字”时，工具可以改完、返回修订号，助手还能继续解释改了什么。等作者试过样例，按钮直接提交他看见的那次试跑。

[已确认的产品要求](../product/agent-platform-discovery.md#L33-L51)包括自然语言访谈、可编辑草稿、认可示例和明确发布。以下是接入建议和小实验。业务代码仍是原版。

## 一次改稿怎么走

1. 入口沿用[默认助手的授权](../../apps/server/src/orchmesh/platform/admission.py#L87-L112)和[任务归属判断](../../apps/server/src/orchmesh/platform/authoring.py#L6-L26)。新助手、试跑和子任务不会因为写了一句指令就获得创建权限。已有旧创建器分支，首版无需再增一个专用 Agent。
2. “做个报价助手”缺少影响报价的条件时，沿用 [AskUser](https://pydantic.dev/docs/ai/harness/ask-user/) 询问是否含税。当前 [`answerer=None`][ask] 让本轮先返回，平台保存问题，用户作答后再带回结果。访谈顺序、哪些事项可以从已有信息推断、何时展示提议，需要平台提供指令和可选资源。
3. 要改已有助手时，先用[现有查询](../../apps/server/src/orchmesh/platform/skill_tools.py#L232-L241)找本人可编辑的草稿。建议增加修订号，重名时先澄清对象。保存只传改过的字段。服务端在锁内查当前稿、比对修订、合并和校验。返回真实草稿编号、修订和变更摘要。
4. 用户看见的“已保存”以存稿回执为准。试跑用单独受理的 Task。发布按钮展示候选、试跑结果和共享范围，提交助手编号、`trial_task_id` 和 `expected_revision`。服务端核对所有者、候选、成功试跑和资源授权，再切换线上版本。[当前发布接口](../../apps/server/src/orchmesh/platform/catalog.py#L299-L335)仅收确认标记，仍需落实[上轮建议](agent-publication-20261221.md)。

## 结构化数据放在哪里

[普通函数工具](https://pydantic.dev/docs/ai/tools-toolsets/tools/)把调用结果送回模型。[输出模型或输出函数](https://pydantic.dev/docs/ai/core-concepts/output/)在成功时结束这次运行。以下使用固定回答的 FunctionModel，验证框架实际处理的参数和返回值。

| 实测方式 | 发生了什么 | 适用范围 |
| --- | --- | --- |
| [现有动态工具与裸 `Tool.from_schema`](../../.scratch/task-data-model/authoring_output_probe.py#L106-L150) | 给 Skill 绑定加一个非法的 `admin` 字段。裸工具原样收到了它。现有 OrchMesh 在调用业务代码前拦截，返回 `INVALID_ARGUMENTS`。Pydantic AI 记录的工具状态为 `success` | 现有检查确实有用。工具协议上的成功只表示函数返回了，仍要看回执里的错误 |
| [保留 `[str, DeferredToolRequests]`，只给存稿工具加类型](../../.scratch/task-data-model/authoring_output_probe.py#L202-L217) | 在真实 DBOS 工作流中，相同非法字段触发 `retried`，指出 `skills[0].admin`。随后创建、改名、清空权限三次进入模拟存稿，修订为 1、2、3。改名保留 web，传空数组才清空。再传旧修订只返回冲突。模型读到了存稿回执，最后正常返回文本 | 默认助手可以继续问答和使用其他工具。参数错误由框架要求模型修正，过期编辑交给用户核对。[断言](../../.scratch/task-data-model/authoring_output_probe.py#L346-L365) |
| [在输出类型中增加 `Definition` 或输出函数](../../.scratch/task-data-model/authoring_output_probe.py#L153-L184) | 两组先漏掉指令，再给完整定义。两组都调用了两次 `final_result`。成功即结束，前者返回模型对象，后者返回函数产生的字符串。两者保留 `str` 时也允许直接回答文本 | 可用于明确要求一份最终结构化结果的场合。输出函数可以处理数据，但本轮没有下一次请求让模型读取处理结果。保留文本分支也无法强制每次存稿 |

**推荐改动集中在工具注册和存稿服务。** [现有工具集](../../apps/server/src/orchmesh/platform/agent.py#L167-L205)由权限目录逐项生成。[手写参数](../../apps/server/src/orchmesh/platform/tools.py#L247-L301)兼顾新增与局部修改，顶层无必填项，工具名称枚举仅写在描述里。[官方实现][schema]给 `Tool.from_schema` 使用通用校验器，平台自己再用 JSON Schema 检查。完整稿的字段约束要到[合并后校验](../../apps/server/src/orchmesh/platform/tools.py#L342-L383)才生效。

- 保留 `DynamicToolset(id="catalog", per_run_step=False)`。获得创建权限时，在服务端按受信的内置工具身份注册 `Tool(save_agent_draft, sequential=True)`，利用[函数签名生成 Schema 和校验器][function]。替换该项的手写参数描述，保留用途、查找 ID 和清空规则。其他动态工具特别是 MCP 继续用各自的参数校验。授权目录存可序列化数据，避免在动态工厂里做数据库查询。
- [实验的变更模型](../../.scratch/task-data-model/authoring_output_probe.py#L62-L94)只含少数字段。创建要求名称和指令，编辑要求编号、预期修订和至少一项修改。按 `model_dump(exclude_unset=True)` 区分省略与空数组，明确拒绝空值。示例把空值限制放在模型校验器里，生成的字段 Schema 仍显示可空。实际接入可拆分创建和编辑的输入类型，使模型更容易填对。
- 网页和工具共用完整稿及嵌套绑定的严格校验，保留[所有权检查](../../apps/server/src/orchmesh/platform/tools.py#L306-L340)和[事务内回执](../../apps/server/src/orchmesh/platform/tools.py#L490-L502)。类型校验无法判断作者是否拥有某份知识。对能自行修正的格式错误使用自动重试或 `ModelRetry`，次数[受预算限制][retry]。无权、旧修订及未知写入结果应返回明确状态，禁止靠自动换编号或重发覆盖。
- 现有 [`RunResult` 和完成事务](../../apps/server/src/orchmesh/platform/durable.py#L84-L99)把非延迟结果作为最终摘要。保留现有输出类型能直接沿用这条路径。改成输出模型需要同时设计持久化、摘要、界面及完成条件。

## 审批之前真的校验了吗

**只在普通 Agent 上验证会漏掉一个区别。** [同一个实验](../../.scratch/task-data-model/authoring_output_probe.py#L295-L395)给普通函数工具设置 `requires_approval=True`，修订严格要求整数，却传字符串 `"17"`。下表三组使用同一个动态工具工厂。

| 运行方式 | 人工确认之前 | 后续 |
| --- | --- | --- |
| 无 DBOSDurability，只有类型注解 | 参数错误，返回 `retried` | 没有待审批项 |
| DBOSDurability，只有类型注解 | 工作流只记录 `get_tools → request`，已产生审批，`validated_args` 仍含字符串 | 模拟同意后才发现类型错误，返回 `retried`，发布函数体没执行 |
| DBOSDurability，另设 `args_validator` | 记录 `get_tools → request → validate_args → get_tools → request` | 非法修订在审批前被拦下。另一个类型正确但选错助手的样例由自定义检查抛出 `ModelRetry`，也没有审批 |

[DBOS 官方文档](https://pydantic.dev/docs/ai/harness/dbos/)说明动态工具只有显式提供 `args_validator` 才安排额外校验步骤。[发现工具时][discover]只传定义和是否存在该校验器。[工作流侧][durable]先解析参数，[真实工具侧][validate]在校验或调用步骤中运行类型校验。对普通存稿，调用步骤已经能在写入前拦错。对需预先审批的工具，应该加显式检查，并由服务端根据存储记录重新构造待确认内容。直接相信 `validated_args` 会遗漏这一差别。

## 发布按钮与两种对话内接法

**首版优先保留独立发布接口。** 可以在聊天里展示试跑结果和确认按钮，由浏览器按当前账号直接调用接口。作者点完即可看到提交结果，平台不必等待模型再次运行。即使模型写出“同意发布”，也不会触发操作。若对话必须等到发布结果才能继续，有两种已验证的框架接法。

| 方式 | 本地 DBOS 实测 | 平台要补的部分 |
| --- | --- | --- |
| [外部处理后返回回执](../../.scratch/task-data-model/authoring_output_probe.py#L451-L470) | 工具只发出 `CallDeferred`，携带目标。模拟发布接口已成功提交，把回执放进 `calls`，恢复后模型收到结果。申请工具共执行一次，模型没有发布工具 | 增加明确的发布待办，只有已授权的发布接口能填实际结果。提交发布、解决待办和通知在同一事务内完成。拒绝、超时或冲突也要结束等待。沿用现有 `calls` 路径即可 |
| [官方延期审批](https://pydantic.dev/docs/ai/tools-toolsets/deferred-tools/) | [同批提问和审批](../../.scratch/task-data-model/authoring_output_probe.py#L396-L436)经平台会话压缩和还原仍能区分。用现有答题函数选“含税”，提交 `calls` 和 `approvals`。拒绝得到 `denied`，同意才执行工具。把审批填到普通答复或传错误调用编号，`build_results` 拒绝 | 需要按类别保存待办，恢复时分别传普通结果和批准决定，重新进入发布工具，复查原始选择和最新权限。界面还要区分“已同意”和“已上线” |

[原版 `actions` 和 `run`](../../apps/server/src/orchmesh/platform/agent.py#L288-L336)遇到审批会抛出 `Unexpected approval request`，遇到实验的外部发布请求会抛出 `Unexpected deferred tool`，只会用 `calls` 恢复。以上两条异常均已实测。[表约束](../../apps/server/src/orchmesh/storage.py#L403-L430)、[分派与答复](../../apps/server/src/orchmesh/platform/pauses.py#L204-L240)、[截止时间和整批恢复](../../apps/server/src/orchmesh/platform/lifecycle.py#L200-L241)及[待办展示](../../apps/server/src/orchmesh/platform/views.py#L28-L53)还需联动。现有 `review` 表示知悉操作结果无法核实。AskUser 的选项由模型撰写，答复只作为访谈内容。两者均不具备发布授权语义。

### 怎样确保确认的就是 T42

[对照实验](../../.scratch/task-data-model/authoring_output_probe.py#L418-L449)在独立工作流中反复使用同一份已保存的待确认会话，比较模拟发布记录。

- 同意 T42，两次使用同一个 DBOS 工作流编号，记录一次。更换工作流编号后再次传入相同会话与决定，T42 又记录一次。框架可以复用已完成的工作流，跨请求去重要靠平台回执。
- 普通函数工具允许 [`ToolApproved(override_args=...)`][override]。把 T42 换成另一组合法参数 T43，执行的是 T43。加入模拟的服务端原始选择比对后，替换被拒绝。此项针对直连函数工具，官方 gate 工具有单独限制。
- [`build_results`][results]检查类别和编号。[答复者字段][identity]用于记录，登录身份仍需平台核实。按 `task_id + pause_id + call_id` 读取唯一待办，核对未过期、未取消和有权操作。服务端固定原助手、预期修订、试跑、候选和资源范围，客户端只提交决定。恢复时如果缺少绑定、参数变动或资源失效，拒绝并要求重新预览。相同确认的重发返回原回执，不能重复切换版本。

## 复现与范围

在仓库根目录使用已安装的服务端开发依赖。

```sh
PYDANTIC_AI_NO_BANNER=1 apps/server/.venv/bin/python -B .scratch/task-data-model/authoring_output_probe.py
```

脚本断言、Ruff 格式和检查、Pyright 均通过。锁定 Pydantic AI Slim 2.83.0、Harness 0.83.0、DBOS 3.9.0。通过 GitHub 树记录核对了下列引用涉及的上游 Python 文件与本地包一致。模型为 FunctionModel，禁用真实模型请求。工作流使用临时 SQLite 和真实 DBOS 步骤。会话往返使用[项目序列化函数](../../apps/server/src/orchmesh/platform/history.py#L69-L75)。草稿和发布记录为内存计数，外部发布回执为模拟数据。未启动 OrchMesh 服务、PostgreSQL、外部 MCP 或虚拟机，未验证生产事务、崩溃恢复、浏览器交互及真实模型的访谈质量。

[schema]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/tools.py#L612-L666
[function]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/toolsets/function.py#L934-L965
[retry]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/tool_manager.py#L726-L745
[discover]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_toolset.py#L307-L325
[durable]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_toolset.py#L1388-L1426
[validate]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_toolset.py#L417-L460
[results]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_deferred.py#L112-L162
[identity]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_deferred.py#L257-L274
[override]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_tool_execution.py#L1324-L1348
[ask]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/ask_user/_capability.py#L100-L114
