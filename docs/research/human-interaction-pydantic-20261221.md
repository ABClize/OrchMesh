# 助手等人回答时，怎样确保最后执行的就是人同意的事

2026-12-21 · OrchMesh `b1f4b5f` · [实验脚本](../../.scratch/task-data-model/human_ai.py) · [发布确认的相关实验](agent-authoring-pydantic-20261221.md)

**建议保留现有的暂停和整批恢复。** 缺信息时用 Harness 的 AskUser。准备执行有影响的操作时，让平台根据真实工具、对象和范围展示审批。每个决定可以单独保存，等同批结果齐全，再把它们一次交给 Pydantic AI。授权和操作回执仍由平台核实。

## 用户看见的三件事

假设助手要分享第三版报告。这份报告和分享工具是实验样例。以下区分了[框架的三类等待][kinds]和[现有平台的处理方式](../../apps/server/src/orchmesh/platform/agent.py#L288-L336)。

| 用户看见什么 | 框架怎样接 | 平台现状 |
| --- | --- | --- |
| “这份报告给谁看？附哪些图？” | `question`。模型提问，平台校验答案，用 `calls` 把内容交回模型 | 已接 AskUser。选项就算叫“同意发送”，也只是一条回答 |
| “把第三版报告发给全员，是否允许？” | `approval`。用 `approvals` 决定是否进工具执行，拒绝可带理由 | 当前遇到审批会抛出 `Unexpected approval request`，实验已复现。需新增事前审批 |
| “另一系统已办妥，编号 R7”或“无法核实上次操作，已知悉” | `external`。通过 `calls` 提供结果，无需再执行原工具 | 平台已处理等待子任务和结果未知的 `review`，任意外部回执仍需专门对接。现有[知悉操作](../../apps/server/src/orchmesh/platform/pauses.py#L204-L240)会留下未知记录并禁止重发 |

**如果收件人还没定，先问清再提交分享审批。** 在[混合批次实验][batch]中，故意把问题和两项审批放在同一条模型回复。回答“仅项目负责人”不会自动改变同批工具参数。只有明确传入修改后的参数，模拟分享才按修改值执行。界面应展示实际目标，避免让用户以为前面的选择已经改掉后面的操作。

## 分开填写，何时继续

1. **一份问卷内要答全。** [AskUser](https://pydantic.dev/docs/ai/harness/ask-user/) 的一次调用允许 1 至 10 题，每题 2 至 6 个选项，题头在同一份问卷内唯一。可单选、多选，或用自填内容代替选择。[题型与校验][questions]、[答复转换][answer]可以直接复用。[实测][form]用项目的 `validate_answer` 提交两道题，逆序回答也能匹配。少答、重复题头、单选题勾选两项、选项不存在、选择和自填并用、直接提交取消，这六种情况均抛出 HTTP 422。Harness 支持 `AskUserResponse(cancelled=True)`，产生“用户拒答”的工具结果，助手可继续。[现有答题接口](../../apps/server/src/orchmesh/platform/pauses.py#L167-L201)尚未接受拒答。
2. **不同调用可以分别接收答案。** [实验][batch]在一个模型回复里放入已完成读取、问卷、外部工单和两项审批。经项目的[会话压缩和还原](../../apps/server/src/orchmesh/platform/history.py#L69-L75)后，`requests.kind(id)` 仍能区分三类等待。先用 [`build_results` 和 `remaining`][build] 收一份问卷，还剩三个调用。直接带部分结果恢复抛出 `UserError`，要求补齐。用 `update` 合并剩余结果后才能恢复。已完成读取没有重跑，强行覆盖它已有的结果也会被拒绝。[恢复时检查全部调用][all]，并[跳过已完成项][skip]。
3. **平台负责保存和解决冲突。** [现有推进逻辑](../../apps/server/src/orchmesh/platform/lifecycle.py#L200-L241)已等待同批未决项，问题过期会结束任务。建议在事务内逐项记录，沿用[三列主键](../../apps/server/src/orchmesh/storage.py#L403-L430)和[锁内答复检查](../../apps/server/src/orchmesh/platform/pauses.py#L204-L240)，给审批规定独立的拒绝与到期行为。框架的 [`update`][update] 只合并字典，同一个键后写覆盖前写，不能用于判断重复点击是否冲突。

[现有运行入口](../../apps/server/src/orchmesh/platform/agent.py#L326-L336)仅构造 `DeferredToolResults(calls=answers)`。引入审批后，建议从受信任的原会话重建两类结果，流程示意如下。这里只展示传参，省略查库、校验权限及保存回执。

```python
pending = conversation.deferred_tool_requests
results = pending.build_results(
    calls=validated_answers_and_receipts,
    approvals=decisions,
    metadata=server_approval_metadata,
    answered_by=verified_actors,
)
if pending.remaining(results) is None:
    result = await agent.run(conversation=conversation, deferred_tool_results=results, deps=deps)
```

## 哪些接法会错配或重复执行

以下均用真实 DBOS 工作流和动态工具实测。反例故意让实验程序传错数据，未经过生产接口。

| 实验 | 观察结果 | 设计含义 |
| --- | --- | --- |
| [错放结果类别][bad] | 直接把审批编号和假回执放进 `DeferredToolResults.calls`，记录的状态为 `success`，分享函数没有执行。改用原请求的 `build_results` 会拒绝错类和陌生编号 | 必须按类型组装。只有服务端核实的回执可以表示业务成功 |
| [跳过问卷校验][bad] | `build_results` 接受了缺题且带不存在选项的字典，模型历史原样收到 | 编号正确仍要调用 `ask_user_result` 校验内容 |
| [两个会话恰好同号][cross] | A 提案是“组内”，B 提案是“全员”。把 A 生成的同意结果传入 B 的会话，实际记录“全员” | 普通工具的同意结果凭调用编号匹配。服务端须绑定任务、暂停、调用、工具、目标、版本及确认过的参数 |
| [拒绝和改参][edit] | `False` 和 `ToolDenied("仅存草稿")` 均得到 `denied`，后者保留理由。传 `ToolApproved(override_args=...)` 把“全员”改为“组内”，实际执行组内，历史原调用仍写全员。只传范围、遗漏必填修订号，结果为 `retried`，没有分享 | 改参是[整份替换并重新校验][override]。平台应同时保存原提案、确认值和执行回执。受保护字段变化时重新预览。经框架 gate 工具转发的调用按源码禁止这种改参 |
| [恢复时没给任何结果][bad] | 只传暂停时的会话，不带答案也不带新提示，已完成的读取没有重跑，外部工单申请函数和条件审批函数再次进入 | [无结果续跑会重进未答工具][again]。刷新页面应读待办。收到部分答案时也不应空跑 |
| [批准后重进工具][edit] | `requires_approval=True` 在首次暂停前未进分享函数。另一函数在内部抛 `ApprovalRequired`，批准后从函数头重进，判断前计数两次，判断后一次。工单用 `CallDeferred` 带回外部结果，申请函数共进入一次 | 条件审批判断前只能做可重复的检查。已由外部执行的操作只回填结果 |
| [同意结果重复使用][edit] | 同一份保存会话和同意结果，在同一工作流编号下完成两次调用，分享计数为 1。再启动新工作流，计数变成 2 | 跨工作流仍需平台去重。保留[业务操作身份与回执](../../apps/server/src/orchmesh/platform/operations.py#L21-L65)并绑定原批准动作 |

[官方文档](https://pydantic.dev/docs/ai/tools-toolsets/deferred-tools/)介绍了批准、拒绝和外部结果。动态工具另有一个注意点。[此前的 DBOS 对照实验](agent-authoring-pydantic-20261221.md#审批之前真的校验了吗)发现，只有类型注解时，非法参数可能先出现在待审项，批准后才报错。审批前应由服务端核对目标和参数，必要时增加显式 `args_validator`，执行前还要复查授权与对象版本。

## Permissions 能直接套到现有工具上吗

[实测][permissions-test]采用项目的 [`workspace_tools.catalog`](../../apps/server/src/orchmesh/platform/workspace_tools.py#L86-L118) 和 [`platform.tool`](../../apps/server/src/orchmesh/platform/agent.py#L167-L205) 创建 `run_command`。只在调用工作区服务前换成计数器。结果有三点。

- `Permissions("read-only")` 下，`run_command` 到达模拟执行层。标记 `ToolAnnotations(read_only=False)` 的另一项工具暂停等待批准，明确命中 `deny` 的第三项未执行。[权限模式][mode]按工具种类、行为标注和[命令参数的元数据][shell]识别调用。名称叫 `run_command` 并不足以触发命令识别。
- 增加 `managed_rules=[PermissionRule("ask", tools=["run_command"])]` 后，命令进入 `approvals`，但 `permission_requests()` 返回空列表。[该辅助函数][requests]只提取含规范化动作与对象的请求。这个普通工具走[普通审批路径][plain]，可用 `person_only_request(metadata)` 识别仅限真人。展示审批时应遍历完整的 `approvals`。
- 仅传 `True` 和 `answered_by="owner"` 得到拒绝。增加 `approval_metadata("agent")` 后仍待人确认，改用 `approval_metadata("person")` 后执行一次。[`answered_by`][actor]记录答复者，[真人标记][settle]供策略判断。两者都应由服务端在鉴权后填写。[官方 Permissions 说明](https://pydantic.dev/docs/ai/harness/permissions/)也明确要求核实来源。

建议由平台先决定谁可使用哪些工具。工具本身每次都要确认时可用 `requires_approval=True`，涉及管理员强制规则时可复用 `managed_rules`。实际接入前应逐项盘点工作区、MCP 和业务工具的受信身份与标注，保留现有资源授权、隔离和执行前检查。

## 是否让 DBOS 在 Agent 内等人

[两种写法都跑通了][handlers]。

- `HandleDeferredToolCalls(approval_ask(...))` 立即拒绝了一项有标注的写入并带回理由。同批未答的问卷仍作为输出返回。随后只补问卷即可完成。这是[运行内先解决部分调用][inline]，与另起一次运行只传部分答案的报错可以同时成立。锁定版本的 [`approval_ask` 注释][requests]对持久化引擎的支持描述滞后，本次以 DBOS 实测为准。
- `AskUser(answerer=三参数回调)` 让回调取得恢复令牌并返回空值，当前工作流继续等待。用 [DBOS 的 `resolve_external_event`][token] 连续送入有效答案和取消，返回第一份答案。该路径接收 `AskUserResponse`。平台使用的 `answerer=None` 则先结束本轮，交回用 `ask_user_result` 转好的内容，不能同时设置 AskUser 的 `timeout`。[两条路径的源码][ask]及[官方 DBOS 文档](https://pydantic.dev/docs/ai/harness/dbos/)均有说明。

**对 OrchMesh 的推论。** 如果只替换回答回调，长时间等待仍会留在 [`app.model_slots` 范围内](../../apps/server/src/orchmesh/platform/durable.py#L147-L182)，推迟[工作区封存和待办发布](../../apps/server/src/orchmesh/platform/durable.py#L218-L231)，还会受[单轮超时](../development/task-runtime-v2.md#L18-L21)影响。保留 `answerer=None`，等消息和待办写入后，由[外层任务工作流](../../apps/server/src/orchmesh/platform/durable.py#L245-L268)等待通知并重读数据库，能沿用现有容量控制和超时逻辑。无需同时维护两套唤醒入口。

## 复现与证据范围

在仓库根目录运行，使用已安装的服务端开发依赖。

```sh
PYDANTIC_AI_NO_BANNER=1 apps/server/.venv/bin/python -B .scratch/task-data-model/human_ai.py
```

脚本断言、Ruff 格式与检查、Pyright 通过。锁定 Pydantic AI Slim 2.83.0、Harness 0.83.0 和 DBOS 3.9.0。通过 GitHub 的 [v2.83.0 提交树](https://github.com/pydantic/pydantic-ai/tree/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7) 逐文件核对，本地 AI 的 590 个和 Harness 的 532 个 Python 文件均与上游对应文件一致。

实测使用 FunctionModel、真实动态工具集、DBOSDurability、临时 SQLite 及项目会话序列化。禁止请求真实模型。分享、外部工单、命令执行由内存计数或模拟回执代替。未启动 OrchMesh 服务或 PostgreSQL，未检验服务端并发事务、崩溃恢复、真实模型行为、浏览器和虚拟机。本次未修改业务实现。

[form]: ../../.scratch/task-data-model/human_ai.py#L263-L289
[batch]: ../../.scratch/task-data-model/human_ai.py#L292-L327
[edit]: ../../.scratch/task-data-model/human_ai.py#L312-L358
[bad]: ../../.scratch/task-data-model/human_ai.py#L360-L385
[cross]: ../../.scratch/task-data-model/human_ai.py#L388-L401
[permissions-test]: ../../.scratch/task-data-model/human_ai.py#L404-L434
[handlers]: ../../.scratch/task-data-model/human_ai.py#L437-L462
[kinds]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_deferred.py#L36-L47
[questions]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/ask_user/_types.py#L29-L134
[answer]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/ask_user/_toolset.py#L44-L75
[ask]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/ask_user/_capability.py#L100-L123
[build]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_deferred.py#L112-L179
[update]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_deferred.py#L277-L310
[actor]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_deferred.py#L257-L274
[all]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_tool_execution.py#L889-L926
[skip]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_agent_graph.py#L2259-L2305
[again]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_agent_graph.py#L2104-L2124
[override]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_tool_execution.py#L1316-L1348
[inline]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_tool_execution.py#L2094-L2159
[mode]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/permissions/_capability.py#L705-L762
[shell]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/_shell_command.py#L10-L24
[plain]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/permissions/_capability.py#L963-L979
[requests]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/permissions/_capability.py#L1071-L1135
[settle]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/permissions/_capability.py#L512-L534
[token]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_external_events.py#L61-L175
