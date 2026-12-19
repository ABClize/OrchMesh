# 聊天提问组件与五分钟无人回答超时

调研日期：2026-11-04。范围：官方组件/API 与本地锁定源码；下文调研结论及本地行为描述为实施前的读取快照。后续已实现平台强制五分钟期限及 waiting_message 收束，实际验证见项目根目录 design-qa.md 的“提问入口精简与五分钟超时”，区分确定性探针与真实五分钟模型验收。

## 结论

- assistant-ui 已有真正的提问组件 `OptionList`、`QuestionFlow`，但只收集选项 ID，没有自由文本字段。它们不是审批卡；也不能直接替换 OrchMesh 当前“单选/多选 + 自由文本 + 整批提交 + 保留草稿”的界面。按“有适配组件才换”的要求，保留现有表单合理；若只替换纯选择题，可使用独立 `OptionList`，但必须接受其提交语义。详见下表与官方源码。[OptionList](https://www.assistant-ui.com/elements/option-list)、[QuestionFlow](https://www.assistant-ui.com/elements/question-flow)
- DSH timed/continued 已在本地锁定版本中，但官方超时只结束前台提问等待，允许模型继续独立工作；它不承诺停止后续提问、终止 Turn、回收 worker 或 Docker。固定五分钟且模型写 `timeout: -1` 仍生效，需要平台额外策略。[DSH timed 工具](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/interaction/tool-ask-user/src/timed.ts)、[提问服务](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/interaction/user-questions/README.md)
- 建议顶层任务在超时后正常收束当前运行，封存 Task 日志区间、释放资源，下一条普通用户消息按现有规则创建新 Task，并继续同一 DSH Session。把普通消息塞回原 waiting Task 需要新增持久输入与恢复协议，范围更大。这是根据当前架构作出的实现建议，不是 DSH 自带产品行为。[本地架构](../architecture/agent-platform-v1.md)

## 核查版本

| 项目 | 本地锁定/实际读取 | 依据 |
| --- | --- | --- |
| assistant-ui | `@assistant-ui/react 0.15.31`、`react-markdown 0.14.24`、`react-pi 0.0.32`、CLI `assistant-ui 0.0.126` | `apps/web/package-lock.json`；仓库现有复制组件与 `node_modules` |
| DSH | `dsh-user-questions`、`dsh-tool-ask-user`、`dsh-tools` 等 `0.2.1-rc.3` | `apps/runtime/package-lock.json` 和已安装包 `README.md`/`lib/index.js`；官方 `dsh-v0.2.1-rc.3` 指向 `1f81c047fc48fa190a683e469daa699857e9afe8` |
| DBOS Python | `3.3.0` | `apps/server/pyproject.toml`、`uv.lock` 和 `.venv/lib/python3.12/site-packages/dbos` |
| AffectUI | 复制源码模式，没有 npm 版本；本地 registry 为 `https://www.affectui.com/r/{name}.json` | `apps/web/components.json`；[官方说明](https://www.affectui.com/docs/introduction) |

assistant-ui Elements 是复制进项目的源码，不是安装 `@assistant-ui/react` 后自然获得的组件。本次目录和源码核查使用官方仓库快照 `081d5b3a0f9cf9dd1e2d5060af2863fe5460ff13`；不把在线最新目录等同于本地已安装组件。[官方目录](https://www.assistant-ui.com/elements)、[官方源码](https://github.com/assistant-ui/assistant-ui/tree/081d5b3a0f9cf9dd1e2d5060af2863fe5460ff13/packages/ui/src/components/react/assistant-ui/elements)

## 可复用组件的实际边界

| 候选 | 真实能力 | 与本需求的差距 |
| --- | --- | --- |
| assistant-ui `OptionList` | 现成选择题输入，支持 single/multiple；异步提交、失败显示、完成回执 | 单选点击即确认并转回执，多选在其 Confirm 后转回执；只有 `defaultValue`，没有受控编辑值或 `custom`。无法直接实现整批提交前持续编辑选择和文本。[文档](https://www.assistant-ui.com/elements/option-list)、[源码](https://github.com/assistant-ui/assistant-ui/blob/081d5b3a0f9cf9dd1e2d5060af2863fe5460ff13/packages/ui/src/components/react/assistant-ui/elements/option-list.tsx) |
| assistant-ui `QuestionFlow` | 现成逐题选择流程，末题后提交所有答案，支持 Back 和回执 | `QuestionFlowStep.options` 必填；结果仅 `Record<string,string[]>`，无自由文本；最后一题单选仍在点选时提交。[文档](https://www.assistant-ui.com/elements/question-flow)、[源码](https://github.com/assistant-ui/assistant-ui/blob/081d5b3a0f9cf9dd1e2d5060af2863fe5460ff13/packages/ui/src/components/react/assistant-ui/elements/question-flow.tsx) |
| assistant-ui `ElicitationForm` | MCP elicitation/普通受控字段表单；字段为 text、choice、toggle | 每个字段只保存一个 string；不是 DSH 题目协议，没有一题多选并附加自由文本的原生答案结构。可做其他字段收集，不是本需求的直接替代品。[文档](https://www.assistant-ui.com/elements/elicitation-form)、[源码](https://github.com/assistant-ui/assistant-ui/blob/081d5b3a0f9cf9dd1e2d5060af2863fe5460ff13/packages/ui/src/components/react/assistant-ui/elements/elicitation-form.tsx) |
| AffectUI `ApprovalCard` / `PermissionRequest` | 对操作/能力进行允许、拒绝；ApprovalCard 有 UI 倒计时 | 审批包装，不是任意问题输入；ApprovalCard 超时调用 deny，悬停/聚焦还会暂停倒计时，不能承担服务端固定五分钟规则。[目录](https://www.affectui.com/components)、[ApprovalCard](https://www.affectui.com/components/approval-card) |
| AffectUI Combobox / Stepper Form 等 | 通用选择或分步表单 | 需自行设计问题、自由文本、批提交和回执协议；不能据此声称发现现成问答组件。[官方分类](https://www.affectui.com/docs/introduction) |

当前 `ActivityCards.tsx` 的 `RequestCard` 已实现题目与补充文本，`ChatQuestions.tsx` / `TaskQuestions.tsx` 负责真实 pending 身份与服务器提交。assistant-ui 官方示例的 `addResult` 面向其 human-tool runtime；OrchMesh 应继续由服务器 pending task/call 身份授权，不能仅根据流式工具参数允许提交。即使采用 standalone 选择组件，也只替换展示/输入，保留现有业务提交边界。[本地表单](https://github.com/ABClize/OrchMesh/blob/87c554f/apps/web/src/features/chat/ActivityCards.tsx)、[本地内联卡](../../apps/web/src/features/chat/ChatQuestions.tsx)、[官方 human-tool 示例](https://www.assistant-ui.com/elements/option-list)

## DSH 与 DBOS 的等待语义

| 机制 | 官方语义 | 对五分钟需求的影响 |
| --- | --- | --- |
| DSH blocking / timed `timeout: -1` | 等回答或取消；`-1` 走 `ask()` | 仅改插件默认值为 300 无法硬性限制模型覆盖。[timed.ts](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/interaction/tool-ask-user/src/timed.ts) |
| DSH 正数 timed | `askTimed()` 到期返回 pending；不是 skipped，也不是用户授权 | 原生 pending 文案要求继续独立工作，不能直接表达本产品“结束本轮、等普通消息”。[timed.ts](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/interaction/tool-ask-user/src/timed.ts) |
| DSH UI wait claim | 无 claim 时 Host 按原 deadline 计时；有 claim 时由 Client 管计时与编辑，claim 不持久化 | 不能依赖客户端活动作为硬期限。重启后的严格业务期限还应由持久任务记录/DBOS 保存。[wait 实现](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/interaction/user-questions/src/timed-wait.ts) |
| DSH continued | pending 或原进程结束后，投影仍保存可回答问题；`answer()` 通过 `agent.steer` 送入一条具 callId 的 user message | 不会重开已完成 tool call；普通聊天文本也不会自动完成结构化问题。关闭 UI 本身不放弃问题。[服务源码](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/interaction/user-questions/src/index.ts) |
| DBOS `recv_async(topic, timeout_seconds)` | 等待消息或超时返回 `None`；消息及 deadline 持久化，可在重启后继续等 | 适合持久等待，不负责结束 Node/容器。改成 300 后必须显式处理 `None`，否则只是再次等待。[Python API](https://docs.dbos.dev/python/reference/contexts#recv)、[HITL](https://docs.dbos.dev/ai/hitl)、[3.3.0 源码](https://github.com/dbos-inc/dbos-transact-py/blob/3.3.0/dbos/_sys_db.py) |

本地读取快照：`task-worker.mjs` 用 timed 默认 1 秒；`Engine.wait_question()` 以 0.2 秒轮询 `Answer`；worker 完成后 `execute_task()` 的 question 分支反复 `DBOS.recv_async(...86400)`。`Engine.run()` 的 finally 才清理 `live` 与 sandbox。因此“持久等用户”与“持有运行资源”应分别检查，不能用界面 waiting 标签推断资源仍占用或已释放。[worker](https://github.com/ABClize/OrchMesh/blob/87c554f/apps/runtime/task-worker.mjs)、[engine](https://github.com/ABClize/OrchMesh/blob/87c554f/apps/server/src/orchmesh/platform/engine.py)、[sandbox](https://github.com/ABClize/OrchMesh/blob/87c554f/apps/server/src/orchmesh/platform/sandbox.py)

## 实现建议与边界

1. 将五分钟设为平台不可覆盖的提问上限，包含模型 `timeout: -1`。在提问实际进入服务端等待时登记期限；回答和超时在同一授权/幂等边界竞争，以持久事实决定胜者。服务重启不能重置五分钟。超时不要返回 `answers: []` 冒充用户跳过。
2. 到期向 DSH 返回明确的“无人回答、请说明等待并结束本轮”反馈；本次任务内禁用后续 ask，避免模型连续重问。官方 `tools/execute` 支持 dispatch 包装，`tools.guard()` 支持不可被后续 listener 推翻的拒绝，agent-scoped `tools.restrict({deny:[...]})` 可移除后续工具可见性；使用这些公开边界，不另建 Agent Loop。策略状态必须在恢复时重建，不能只放内存 boolean。[官方 tools 合约](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/tools/README.md)
3. 等正常 idle/flush、进程退出、容器清理、日志 end_seq 封存后，当前顶层 Task 进入明确的等待新消息结果。此状态在产品上须区别于失败、用户停止及目标已完成；旧结构化问题卡变为只读，晚到 answers 应拒绝，不能唤醒已结束 workflow。
4. 下一条普通消息沿现有 `admit()` 创建新 Task，保留 Conversation 的 Session；该消息用新 Task 的稳定输入 ID 进入原生日志。现有 `questionsOf()` 只筛当前 Task 日志区间中的调用，能避免旧 pending 重新成为当前 Task 的阻塞。继续使用既有 Conversation 锁和 writer/live 排他，必须先完成旧 Task 封存，防两个 writer。[任务驱动](https://github.com/ABClize/OrchMesh/blob/87c554f/apps/runtime/task-session.mjs)、[受理与封存](https://github.com/ABClize/OrchMesh/blob/87c554f/apps/server/src/orchmesh/platform/engine.py)
5. 若保留同一 Task，则须新增普通用户输入的持久身份、DBOS 通知、重启对账和原始 prompt 不变的语义；不能把 DBOS answer 通道中的任意字符串伪装为结构化答案。当前架构明确每次用户受理创建独立 Task，故此路径不是最小改动。[架构](../architecture/agent-platform-v1.md)
6. Published 子 Task/A2A 要单独处理：父级 `TaskWait` 不能把“子任务等用户”误作已成功产出；新状态需贯穿协议投影、依赖等待、观测、历史与 UI。仅把新状态从 `ACTIVE` 移除不足以完成该语义。[架构](../architecture/agent-platform-v1.md)、[本地协议](https://github.com/ABClize/OrchMesh/blob/87c554f/apps/server/src/orchmesh/platform/protocol.py)

验收重点：五分钟前回答成功；五分钟后卡冻结且可普通发言；`timeout:-1` 不绕过；重启不延长期限；回答/超时竞争只有一个结果；后续 ask 被限制；旧 workflow 不再等 answer；Node/live/容器均释放；新消息同 Session 新 Task、输入不重放；迟到答案与其他用户无权唤醒；子 Task 不被错误归为成功。

本轮只做源码/文档研究并新增本文件；没有改产品代码、依赖、配置或 `.data/`，没有启动服务或执行真实模型/浏览器验收。
