# 主对话怎样在后台任务完成前继续接单

2026-12-29 · **已选 Orca 的对话与派工方式，后台跟进已在本机验证** · [现行架构](../architecture/agent-platform-v2.md) · [前期委派对照](collaboration-peer-systems-20261221.md) · [共享任务的归属](shared-work-ownership-20261221.md)

用户在原对话派 A 查报价，随即讨论预算，再派 B 查库存。A 追问“含税吗”时，用户能在原对话回答，只有 A 收到答案。即使 B 先完成，A 的报告也会主动回到这里，用户无须切换窗口或追问进度。

**决定采用 Orca 的对话组织方式。** 同一个助手可以有多个独立对话，各自协调、派工、验收。用户在一个入口处理所有对话的待办。沿用平台已有的助手配置、技能和偏好授权，不增加跨对话的个人管家。

[Orca 的对话说明][o-chats]把共享助手配置和独立上下文分开。[Activity][o-activity]汇集多处产生的事件，能回到来源。[回报路由][o-report]优先找同一 Run 内还能收信的派工方，否则交给 Run。OrchMesh 采用其中的归属关系。具体落地用对话定位回报，用任务、暂停批次和调用号定位答复。前台已有回复时仍串行发送，不把用户新消息直接插入模型正在生成的内容。

## 在 OrchMesh 里怎样使用

1. 在原对话说“后台核算订单，让执行者先问我地区”。有协作权限的主助手可使用内置执行者，也可指定已发布助手。派出后本轮即可结束。
2. 用户可继续讨论预算、上传库存表或另派工作。问题卡显示在来源对话，也能从顶部「任务」处理。默认收起待办，一次展开一项。可以在卡片上回答，也可以告诉主助手“把华东转告给核算员”。界面显示对应任务的「回答已提交」后，说明原问题已收到答复。停止当前回复不会连停已派出的工作。
3. 工作结束后，主助手在来源对话主动回报。前台忙时先保存结果，空闲后合并验收。同一用户的其他对话不会接收这份结果。点任务卡中的对话标题可查看对应任务详情。合并回报只计一次未读，回到聊天看到回报才清掉标记。
4. 需要下级完成后才能继续的工作，仍可在任务内部委派、等待、领取。未来如接入 Langflow，可让工作流成为可选执行方，再单独约定它如何调用助手、回传结果及响应停止。首版没有接入工作流服务。

## 四个项目怎样接回工作

| 项目与证据 | 派出后怎样继续 | 借鉴点与边界 |
| --- | --- | --- |
| MiniMax Bunny · [12 月 25 日架构图][b-map]、[作者长文 §2、§4][b-post] | 主对话只派一层，独立任务会话执行。用户输入和任务回报先存入 Inbox，主对话忙时暂存回报，密集完成时合批验收 | 用户输入优先。Outbox 控制静默、仅在对话展示或主动通知。属于公开设计，未核对内部实现 |
| DeepSeek Super-Agent · [研究原型 `8c32a9d`][d-repo] | [一个消息线程可关联多个工单][d-flow]。已有订阅能把后续消息直接送到执行者，减少主会话转发 | 适合明确指向 A 的补充材料。订阅只提供上下文，不扩大授权。同一线程可能有多个订阅者，私密答复仍需单独指定接收者 |
| T3 Code · 发布版 `v0.1.18` | 平台的 [`delegate_task` 默认异步][t-mode]，记录[父线程和发起轮次][t-start]。父轮结束后，提问和完成都能触发后续处理 | 最接近上述场景。但[停止父线程会连停委派任务][t-ui]。模型供应商自行启动的子智能体另有规则 |
| Orca · `v1.4.326`，[编排功能仍标实验性][o-doc] | Run 保存收件箱，Task 表示工作，Dispatch 标识一次派工。协调者派完即结束本轮，工作者提问、汇报或停止时唤醒它 | [聊天按队列收信][o-mail]。同一工作重派时能区分新旧执行者。[交接测试][o-test]覆盖重开数据库后保留投递标记，未确认各客户端可用性 |

[Orca 允许向派工对象发送消息][o-send]，[T3 Code 提供针对既有线程的后续消息处理][t-send]。在 OrchMesh，补充要求和回答待办分别走两条路径。例如“算上运费”只增加执行说明，原来的地区问题仍然等待用户回答。这样可以在原对话继续协作，也能保留审批由用户亲自完成的边界。

**T3 Code 把提问和完成分开处理。** 子线程提出用户问题时，服务用父线程号和请求号[排到当前轮之后][t-question]，问题已处理时[撤销排队提醒][t-cancel]。完成结果可[合并到待发送的唤醒消息][t-merge]。同批中已读的一项可以移除，其他结果仍会送达。

[上游场景测试][t-tests]覆盖父轮先结束、后续再派工、合批和中断。[重试用例][t-retry]区分模型接收提示前后失败，避免接收后盲目重发。[发布 CI][t-ci] 记录该文件 23 项通过，使用模拟的模型事件。本地未运行上述客户端或重跑上游测试。

## 改动前怎样挡住了 B

本地基线为 v0.3.0（`c191a8a`）。等待依赖能[释放模型名额][m-capacity]，但父任务已有答复时仍会[等待全部活跃子任务收尾][m-join]。同一对话只允许[一个未结束的根任务][m-index]，[下一次受理会返回 409][m-admit]。即使放开唯一索引，[聊天快照][m-chat]也只从最后一棵任务树取待办，A 的问题可能被 B 遮住。

**本地复现。** 用[测试夹具][m-fixture]创建报价任务 A 和一个询问地区的子任务。主助手尝试交付“已交办”后，A 仍为 `waiting`，对话中有一个待答问题。此时在原对话提交库存任务 B 和[上传库存表][m-upload]均返回 409。同一条 B 请求换到新对话后返回 202。停止 A 后，A 和它的子任务均进入 `cancelling`，另一对话的 B 仍为 `accepted`。本次使用临时 SQLite 库和进程内 HTTP 请求，模拟 DBOS 调度，未调用模型，未验证重启恢复或新方案。

可以复用每项任务的[独立模型历史][m-history]、现有任务树和[业务事务内的 DBOS 入队与唤醒][m-dispatch]。主对话需要能在旧轮已经结束后启动新轮。当前[每个根任务都会显示一条用户消息][m-bubble]，因此要区分用户发言与后台回报，避免把自动唤醒显示成用户说的话。

## 两条存储路径的取舍

| 路径 | 收益 | 代价 |
| --- | --- | --- |
| A、B 各用独立的内部对话记录（不同的 `conversation_id`），关联到原对话 | 保留每个对话的单根约束和任务树内的等待、停止。用户可以始终在原对话处理两项工作 | 需要跨对话汇总待办、领取结果、核对授权。侧栏、搜索和归档也要区分内部记录与用户对话 |
| 同一对话允许多个活跃根任务，单独记录主对话轮次 | A、B 天然归在原对话下，便于统一查询和展示 | 要重做受理、历史继承、待办查询和停止定位。必须明确谁能推进主对话历史，防止晚完成的 A 覆盖 B 之后的上下文 |

**本轮选择同一对话里的独立根任务。** 受理、文件上传和聊天历史都能明确识别前台任务。复用现有授权、任务详情和 DBOS 事务，省去另一套隐藏对话的归档、搜索、授权和跨对话投递。相应地，凡是原来把“根任务”等同于“用户发言”的地方，都要区分前台、后台和自动回报。

- [后台派工与回报](../../apps/server/src/orchmesh/platform/background.py)把派工来源记为 `background_for`。工作者的 `parent_id` 为空，停止和等待只沿自己树内的关系传播。通用执行者不继承私有连接、个人记忆、对话历史和工作区。用户明确授权转交的文件还须由派工方逐一选取。
- 当后台工作完成时，结果和待投递状态一起持久化。根任务结算提交后，原 DBOS 工作流用独立事务锁定同一对话。前台空闲才创建验收轮次，同时登记 `reported_by` 并交给原 DBOS 队列。投递异常只重试这个事务。每轮最多合并 4 项，验收只可生成文字。若验收中断，页面仍展示后台工作本身的结局和可用摘要。
- [任务入口](../../apps/server/src/orchmesh/platform/activity.py)显示当前账号所有待办、正在进行的后台工作、尚未阅读的回报及最近结束的 20 项。只读取有权查看的对话。主助手能查询本对话尚未回答的普通问题。回报材料包含派工摘要、标题、执行者、交付内容和结局。提问批次、直接答复、转交次数和用户停止标记分别统计，卡片答复原文不会随统计返回。
- [聊天视图](../../apps/server/src/orchmesh/platform/chat.py)只显示用户原话、前台回复和自动回报。验收以最新前台历史为起点。后续对话从验收完成的位置继续，不拼接执行者的模型历史。

## 跟进已有工作的复测

2026-12-29 在 Mac mini 的 `research` 工作区验收，使用隔离数据库和临时账号，未连接生产系统。

- **原体验问题**。首版的主助手能用文字声称已转达，工作者实际还停在原问题。多张问题卡挤掉最新回复。用户停止后，助手还可能把没有答案说成从未提问。
- **真实模型和浏览器**。用 Qwen4-Max 分别给同一复核员派松果店 38 杯和红叶店 23 杯。Ego Lite 看到两条折叠待办，红叶店草稿在任务抽屉里仍在，松果店输入框为空。在聊天里只回答松果店每箱 9 杯，原任务返回 5 箱、尾箱 2 杯、空 7 位。用户停止红叶店，回报说明已停止，没有再次追问。离开对话后看到两条未读，任务抽屉保留标记，回到对话后两条已读时间均写入。
- **指定助手的派工选择**。一轮 Qwen4-Max 复测中，用户要求后台复核，模型却用了 `start_agent_task`。原对话等子任务答复，验收脚本等待 110 秒后超时。检查模型实际收到的说明，发现查找助手后仍被引导去创建子任务。已修正[协作能力指引](../../apps/server/src/orchmesh/platform/tools.py)和[工具说明](../../apps/server/src/orchmesh/platform/collaboration_tools.py)。[回归测试](../../apps/server/tests/test_capability_loading.py)覆盖按需加载后的说明和函数签名。
- **修正后两次真实模型复测**。相同的 38 杯请求连续两次跑通，每次都只创建一项后台工作，原问题由 `list_background_tasks` 和 `answer_background_question` 转交。第二次还核对了派工工具为 `start_background_task`，仅有一条自动回报。工具选择仍由模型决定，不能从两次成功推断所有模型始终选对。部分回报仍会附带用户未要求的明细建议。平台回执核实的是投递。
- **脚本模型和真实服务**。[服务验收](../../scripts/acceptance/background_tasks.py)验证转交到原问题，停止和超时都保留提问事实。在最后一次模型请求返回前追加含税要求，旧报价未被交付，原任务修订后只回报一次。用 Ego Lite 在生产构建页面核对「核对区域 · 回答已提交」和「核价 · 补充已记录」两种独立回执。
- **授权和恢复**。问题编号指向特定任务、暂停和调用。转交只取当轮用户明示的文字，审批与结果核实需要用户操作卡片。补充要求不解除等待、不打断已开始的操作。参考[单元与接口用例](../../apps/server/tests/test_background.py)和[切换说明](../development/task-runtime-v2.md)。

## 首轮验收与边界

| 证据 | 本轮观察 |
| --- | --- |
| [工具及 API 测试](../../apps/server/tests/test_background.py) | 重放同一次派工不会多建任务。前台忙时合并回报，回报入队失败时保留已提交的结果，重复投递只创建一个回报。核对了跨账号、跨对话、文件授权、分支、停止和嵌套提问 |
| [服务恢复验收](../../scripts/acceptance/background_tasks.py) | 临时 PostgreSQL、实际服务与 DBOS，脚本模型。两个任务同时提问，逆序答复，中途重启服务，回到原对话后新消息能接续历史。另一次让两个任务在前台回复期间同时结束，前台回复后只生成一份合并回报。另用数据库触发器拒绝回报入队，重启后原结果只交付一次。本机测试 MCP 收到一次并发请求，另一项被拦截 |
| 本机浏览器，脚本模型 | 在原对话派订单核算、讨论会议标题、再派库存核对。打开待办，单停库存、查看订单详情、回答地区。两条回报都归入原对话，未发送的草稿仍在 |
| 本机 Qwen4-Max，合成订单 | 首次试验发现主助手把“没有答复原文”误判成用户未作答。补充由平台核实的答复次数后，重跑同一场景。后台等待时前台回复了会议标题，用户选华东后自动回报 95 元 |

补充复测中，Qwen4-Max 在合成订单派出后回复了会议标题，回报与后续追问一致为 95 元，合计 7 次模型请求。脚本模型浏览器复测确认草稿保留，聊天和详情都标记了后台回报。

后台派工由主助手依据指令和权限选择。仅主助手可访问的私有连接、未授权文件、创作工具仍由前台处理。自动验收会额外调用一次模型，期间占用前台。尚未验证满载时的响应延迟、所有模型的派工稳定性和外部工作流接入。验证环境均为本机临时实例。

[o-send]: https://github.com/stablyai/orca/blob/v1.4.326/src/main/runtime/rpc/methods/orchestration/messaging/send-dispatch-target.ts#L81-L101
[t-send]: https://github.com/pingdotgg/t3code/blob/v0.1.18/apps/server/src/mcp/toolkits/thread/handlers.ts#L343-L387
[o-chats]: https://github.com/stablyai/orca/blob/v1.4.326/docs/site/content/docs/bots/index.mdx#L67-L82
[o-activity]: https://github.com/stablyai/orca/blob/v1.4.326/docs/site/content/docs/activity.mdx#L6-L24
[o-report]: https://github.com/stablyai/orca/blob/v1.4.326/src/main/runtime/orchestration/workers/reports/dispatch-report-mailbox.ts#L25-L45
[b-map]: https://x.com/Shijie_MiniMax/status/2136271293553197533
[b-post]: https://x.com/Shijie_MiniMax/status/2135958034560291222
[d-repo]: https://github.com/deepseek-ai/dsh-superagent-prototype/tree/8c32a9dc5d72c033816c6a8110b37f40cf94fba4
[d-flow]: https://github.com/deepseek-ai/dsh-superagent-prototype/blob/8c32a9dc5d72c033816c6a8110b37f40cf94fba4/docs/001-domain.md#flow
[t-mode]: https://github.com/pingdotgg/t3code/blob/v0.1.18/packages/contracts/src/orchestratorMcp.ts#L210-L220
[t-start]: https://github.com/pingdotgg/t3code/blob/v0.1.18/apps/server/src/mcp/OrchestratorMcpService.ts#L3690-L3715
[t-ui]: https://github.com/pingdotgg/t3code/blob/v0.1.18/docs/user/subagents.md
[t-question]: https://github.com/pingdotgg/t3code/blob/v0.1.18/apps/server/src/orchestration-v2/DelegatedTaskQuestionReactor.ts#L37-L64
[t-cancel]: https://github.com/pingdotgg/t3code/blob/v0.1.18/apps/server/src/orchestration-v2/DelegatedTaskQuestionReactor.ts#L188-L231
[t-merge]: https://github.com/pingdotgg/t3code/blob/v0.1.18/apps/server/src/orchestration-v2/Orchestrator.ts#L17961-L18065
[t-tests]: https://github.com/pingdotgg/t3code/blob/v0.1.18/apps/server/stories/DelegatedTasks.story.ts#L55-L205
[t-retry]: https://github.com/pingdotgg/t3code/blob/v0.1.18/apps/server/stories/DelegatedTasks.story.ts#L643-L761
[t-ci]: https://github.com/pingdotgg/t3code/actions/runs/51869328663/job/160362528096
[o-doc]: https://github.com/stablyai/orca/blob/v1.4.326/docs/site/content/docs/cli/orchestration.mdx#L8-L86
[o-mail]: https://github.com/stablyai/orca/blob/v1.4.326/src/main/runtime/orchestration/mailbox/chat-mail-delivery.ts#L18-L52
[o-test]: https://github.com/stablyai/orca/blob/v1.4.326/src/main/runtime/orchestration/mailbox/structured-pointer/structured-mail-in-doubt-handover.test.ts#L308-L402
[m-capacity]: ../development/task-runtime-v2.md#L81
[m-join]: https://github.com/ABClize/OrchMesh/blob/c191a8ae72/apps/server/src/orchmesh/platform/lifecycle.py#L182-L215
[m-index]: https://github.com/ABClize/OrchMesh/blob/c191a8ae72/apps/server/src/orchmesh/storage.py#L366-L372
[m-admit]: https://github.com/ABClize/OrchMesh/blob/c191a8ae72/apps/server/src/orchmesh/platform/admission.py#L468-L479
[m-chat]: https://github.com/ABClize/OrchMesh/blob/c191a8ae72/apps/server/src/orchmesh/platform/chat.py#L317-L340
[m-history]: https://github.com/ABClize/OrchMesh/blob/c191a8ae72/apps/server/src/orchmesh/platform/admission.py#L293-L303
[m-dispatch]: https://github.com/ABClize/OrchMesh/blob/c191a8ae72/apps/server/src/orchmesh/platform/dispatch.py#L42-L81
[m-slots]: https://github.com/ABClize/OrchMesh/blob/c191a8ae72/apps/server/src/orchmesh/platform/tasks.py#L23-L37
[m-grant]: https://github.com/ABClize/OrchMesh/blob/c191a8ae72/apps/server/src/orchmesh/platform/coordination.py#L447-L482
[m-fixture]: https://github.com/ABClize/OrchMesh/blob/c191a8ae72/apps/server/tests/test_task_coordination.py#L126-L180
[m-upload]: https://github.com/ABClize/OrchMesh/blob/c191a8ae72/apps/server/src/orchmesh/platform/inputs.py#L98-L108
[m-bubble]: https://github.com/ABClize/OrchMesh/blob/c191a8ae72/apps/server/src/orchmesh/platform/chat.py#L106-L132
[m-files]: https://github.com/ABClize/OrchMesh/blob/c191a8ae72/apps/server/src/orchmesh/platform/admission.py#L188-L197
[m-memory]: https://github.com/ABClize/OrchMesh/blob/c191a8ae72/apps/server/src/orchmesh/platform/preferences.py#L59-L91
[m-delegate]: https://github.com/ABClize/OrchMesh/blob/c191a8ae72/apps/server/src/orchmesh/platform/collaboration_tools.py#L45-L75
