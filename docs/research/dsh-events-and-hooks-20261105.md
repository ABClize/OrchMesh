# DSH 0.2.1-rc.3 的事件、Session 节点与 hook 扩展

日期：2026-11-05。本文先解释官方能力及用途，不提出另一套 trace、计时或 agent loop，也不修改运行代码。本次只做静态源码研究；没有启动模型、写会话历史、改数据库、安装依赖或提交代码。

## 结论先读

DSH 已提供三层不同接口：**Session 日志保存可回放的事实，实时通知发布当前进展，原生 hook 在明确边界参与决策。** 它们经常使用相似名称，但权限不同。例如，`tool/result` 是持久结果节点，`tools/result` 是只读结果通知；`request/header` 是配置快照，`agent/request` 才是请求配置的干预点。不能从“能收到事件”推导出“能拦截动作”。〔L1:256–406、490–513；L2:51–69；L5:36–102〕

官方 rc.3 **确实已有用户 command hook 的兼容包**：`dsh-hooks-claude-code` 和 `dsh-hooks-codex`，位于 `packages/experimental/`。它们读取指定 `hooks.json`，把支持的命令 hook 接到同一批原生扩展点；不是完整复制 Claude Code/Codex 产品行为，也不是所有 SDK 宿主自动具备的功能。当前 OrchMesh 依赖清单未列出这两个包。〔R1、R2；L0:5–55〕

`traceSession()` / `traceEvent()` 是**关系追踪**：前者查 Session 血缘，后者查事件替换与来源引用。它们不是带起止时间的性能 span API。已有边界事件和嵌入 stream 可解释部分过程，但不能把这些关系查询称为调用耗时追踪。〔L9:57–109；L10:129–143〕

## 1. 版本与证据边界

- 本机 `apps/runtime/package.json` 将相关 DSH 包锁定为 `0.2.1-rc.3`，Cordis 为 `4.0.5`；安装包自己的 `package.json` 与此一致。下文 `L*` 是本机安装包的公开 `.d.ts`、随包实现或 Cordis 源码，**不是在线 latest 文档**。〔L0:6–55〕
- 官方 Git tag `dsh-v0.2.1-rc.3` 已通过 GitHub tag-ref API 核验，指向 `1f81c047fc48fa190a683e469daa699857e9afe8`；[官方 release](https://github.com/deepseek-ai/deepseek-harness/releases/tag/dsh-v0.2.1-rc.3) 也链接到该提交。在线补查全部固定到这一 SHA；未把 master 的新能力混入结论。
- 本机没有安装实验 hook 桥接器，故这部分用同一 rc.3 的官方固定源码补证。主代理另以 `npm view @deepseek-ai/dsh-hooks-codex@0.2.1-rc.3 version dist.integrity --json`，以及同版本 `dsh-hooks-claude-code`、`dsh-hook-protocol` 两条等价命令核验公开元数据；三项均退出 0，返回精确版本及 dist.integrity，确认**该版本已发布**。本次未安装或运行 hook，也未验收在 OrchMesh SSH 环境中的效果。
- 本文列出核心交互相关接口及代表性 policy。其他包还会通过 TypeScript declaration merging 增加 `fs/*`、compaction、subagent 等词汇；这不是所有 DSH 插件事件的穷尽目录。〔L1:251–256；L14:79–94〕

## 2. 三层接口各自解决什么问题

| 层 | 例子 | 适合的用途 | 不能据此推断的能力 |
|---|---|---|---|
| 持久 SessionEvent | `turn/start`、`assistant/message`、`tool/call`、`request/header` | 还原历史、查看当时输入与输出、恢复、定位已记录结果 | 追加成功不等于磁盘已刷；没有对应边界不等于存在完整耗时 span |
| 进程内通知 | `session/event`、`agent/status`、`agent/assistant-stream`、`tools/result` | 页面实时状态、流式输出、观察已提交事实或最终结果 | 不能靠返回一个值撤销已发生的事；进程退出后通知自身不回放 |
| 可干预扩展点 | `agent/pre-step`、`agent/request`、`tools/pre-execute`、`tools/post-execute` | 准入、替换合法配置、增加上下文、结果策略、失败恢复 | 只能使用该扩展点声明的 Decision；不是任意改写历史和参数 |

持久层依据 L1:256–406、490–513；通知依据 L2:51–69、L3:243–292、357–369、L5:85–102；干预层依据 L3:293–356、370–391、L5:37–70。

`session/event` 在 append **提交之后**调用观察者，观察者失败被隔离，不会让已提交 append 失败。`Session.append()` 是内存日志的同步接纳，I/O 不在热路径上；`session/flush` 才是要等待所有持久化监听器的检查点。没有挂载后端时，Session 仍可只存在于内存。故“日志事件”指官方可持久化事实，不能把每次 append 都描述成已落盘。〔L2:51–69；L11:1480–1486；本机 `dsh-agent-loop/README.zh.md`:116〕

Session 生命周期另有 `session/created` / `session/disposed`：前者是同步发布边界，同步 throw 可让发布回滚，返回 Promise 的拒绝不能事后否决；后者是退出通知，失败被隔离。这也说明不能只看 emit 名称判断具体服务是否另设回滚规则。〔L2:30–50〕

## 3. Session 节点：事实如何组织

| 节点或概念 | 记录什么、何时出现 | 适合回答的问题 |
|---|---|---|
| `agent/inbox/spliced` | pending input 的规范化增删改；不是已经发送给模型的消息 | 哪些输入排队、被领取或取消 |
| `turn/start` / `turn/end` | 在领取输入、pre-step 前开启 turn；结束原因含完成、阻止、取消、失败等 | 一轮为什么结束；有的轮次可没有 step |
| `step/start` / `step/end` | 通过 pre-step 后进入一步；包含模型尝试及其请求的工具处理 | 同一轮进行了几次推进；失败恢复可能让同一步有多个模型 attempt |
| Input / `user/message` | `user/message` 是已准入的 user role 消息，来源可为真人、注入上下文或 goal continuation | 模型实际收到了什么；Input 是产品分组概念，不是核心映射中独立的 `input` 事件 |
| `system/message` / `developer/message` | 记录系统提示词，以及工具集合等增量改变 | 当时生效的指令、工具可用性为何变化 |
| `request/header` | 配置、适配器默认值、工具 schema 的完整规范快照；不含消息历史和系统提示词副本 | 用什么 provider/model/采样配置及工具声明发出请求 |
| `request/context` | route、contextWindow、systemPromptUpdate 能力变化后的元数据 | 当时路由宣告什么能力；不是上下文消息正文 |
| `assistant/message` | 已组装输出、可选 usage、紧凑带时间 stream；进入后续模型历史 | 模型说了什么、用了多少 token、输出如何逐片产生 |
| `assistant/attempt` | 结算了却没有 surface message 的失败、重试、取消或流错误 attempt，含 stream | 为什么没形成最终回答；失败前收到了哪些 chunk |
| `tool/call` / `tool/result` | 调用原始 JSON 参数与配对结果；以 callId 关联，结果含模型内容与可选 UI meta | 请求了什么工具、最终向模型返回什么 |
| `tool/ptc-dispatch-start` / `tool/ptc-dispatch` | `run_code` 内实际开始的子调用及结算，使用 subCallId 配对，只进日志 | PTC 内部子调用及其结果；不重复进入模型上下文 |
| `hook/invoked` / `hook/result` | 实验桥接器在开放 turn 内记录执行与决策，handlerId 配对，结果另含 durationMs | 哪个 command hook 运行过、决定了什么 |

来源：inbox〔L4:79–92〕；核心节点〔L1:256–406〕；step 内重试〔L12:1050–1052、1129–1146〕；PTC〔L8:30–61〕；hook〔R7:8–48、R8:70–103〕。

**消息 surface 与原始日志是两个视图。** 只有 `system/message`、`developer/message`、`user/message`、`assistant/message`、`tool/result` 产生模型历史，替换也以新事件记录。边界、header/context、失败 attempt、PTC 子调用、hook 审计不会自动变成模型消息。`sourceEventSeqs` 和 `surfaceOp` 用来说明来源与替换，不能当 span parent id。〔L1:435–513；L9:90–103〕

**一个 step 不保证只有一个物理请求。** `agent/request-error` 返回 retry 时，官方 loop 留在同一步中再做 attempt；同一 step 可以先记录 `assistant/attempt`，再记录成功的 `assistant/message`。`request/header` 只在 initial、resume、change 或新 series 时追加，未变化的后续请求继承最新快照；`request/context` 也仅在路由或能力变化时追加。不能按 header 节点数量统计物理请求数。〔L1:241–249、390–406；L12:1129–1146、1213–1271〕

### seq 和 time 的实际含义

- 所有 SessionEvent 信封都有 `seq` 和 `time`。append 以日志长度生成从零开始连续的 seq，以 `Date.now()` 生成 epoch 毫秒 time；seq 表示日志顺序，time 是记录发生时的本机时钟，不是 provider 内部执行时间，也不是单调时钟。〔L1:251–254、490–496；L11:1527–1533〕
- `assistant/message.time` / `assistant/attempt.time` 是**结算节点追加时间**，不是模型请求起点。嵌入 stream 另保存每个 chunk 的原始时间；delta run 用 `time0 + dt` 压缩并保留分片边界，官方提供展开和首 token 读取函数。〔L1:331–348；L6:10–40、65–78、111–116〕
- 实时 `AssistantStreamFrame.start` 有 attemptId、revision、turn、step，**没有 time**；chunk 有 index/time；end 有 committed seq 或 abandoned，但也没有 time。revision/attemptId 都受当前 Agent 生命周期约束，不能假设跨 resume 全局唯一。实现确实在消费 chunk 时用 `Date.now()`，之后先追加结算节点，再发布 committed end。〔L3:106–137；L12:353–445〕
- `step/start → step/end` 包含配置准备、模型尝试、重试等待、工具与策略；`tool/call → tool/result` 包含前置策略、执行和后置处理，且并发工具结果按模型顺序提交，可能包含等前面结果的时间。它们适合解释官方边界内的经过时间，**不能直接改名为纯模型推理耗时或纯工具 body 耗时**。〔L12:970–1007、1043–1167、542–582〕
- 如果进程在 attempt 结算前硬退出，实时 chunk 可能已经发出，但没有该 attempt 的持久 stream；这是官方数据形态的边界。〔本机 `dsh-session/README.zh.md`:100；L3:357–360〕

## 4. 原生 hook：能观察、修改、阻止哪些动作

### Agent 与 LLM

| 公开名称 / 模式 | 时点 | 能做什么 | 明确限制 |
|---|---|---|---|
| `agent/created` / serial | factory setup 完成、返回创建结果之前 | 等待初始化；注册 agent 范围插件、注入上下文；失败可使创建失败 | 不要在这里等自己的 `whenIdle()` 或 owner disposal |
| `agent/pre-step` / waterfall | input 已从 inbox 领取，step/start 之前 | 返回 reject；返回 enter 的消息批次；声明新 request series；先做压缩等准备 | reject 的输入不会自动重入模型历史；不是修改已经提交的消息 |
| `agent/request` / waterfall | step/start 和 assembly 后，系统提示词/输入提交前；每个 attempt 重新经过 | 替换 LlmCallConfig，包括 provider/model 等 | 不能修改 messages；日志后的模型输入必须保持可重建 |
| `agent/request-error` / waterfall | 适配器失败 attempt 结算之后、同一步重试或关闭之前 | 读 failure/retryPolicy，返回 retry，或 next 委托 | 默认不重试；不是所有插件、工具、消费端错误的万能 catch |
| `agent/turn-stopping` / serial | 模型不欠响应、无新 steering，准备关闭 turn | 等待检查；用 `agent.steer()` 加下一步工作 | 返回 boolean 不能否决结束；loop 重新读 inbox 决定是否继续 |
| `llm/stream` / waterfall | 每次流式模型调用周围，包括 loop 外的直接 LLM 调用 | 观察完整请求，包裹 `next()` stream；可不调用 next 而提供自己的 chunk 流；可做回放和分发策略 | loop 请求深冻结，不能就地改 messages/config；底层适配器选择与已准备配置绑定 |

来源：Agent 表〔L3:214–231、293–391；L12:1050–1052、1174–1208〕；LLM〔L7:33–45、92–115、414–433〕。线上官方对应[Agent 签名与说明](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent/src/runtime-types.ts#L309-L381)、[LLM stream 扩展点](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/llm/llm/src/index.ts#L62-L75)。

`llm/stream` 的“能包装流”是强扩展能力，但不等于允许绕过会话日志暗改 loop 请求。LLM 核心会把最终适配器选择、dispatch、迭代失败转成 terminal finish chunk；middleware、清理和 consumer 自己抛出的异常仍作为插件错误传播。官方 loop 仅在它识别出的 failed finish 分支调用 `agent/request-error`，不能承诺所有错误都会进入自动重试。〔L7:414–433；L12:1083–1146〕

Agent 的只读通知另有 `agent/status`、`agent/inbox/inserted`、`claimed`、`discarded`、`agent/assistant-stream`、`agent/error`、`agent/disposed`。`agent/error` 可报告没有可用持久位置的错误；通知本身没有策略 Decision。`agentEvents.emit` 对各监听器的同步异常和异步拒绝分别隔离，和裸 Cordis emit 的一般行为不能混为一谈。〔L3:232–292、357–407；L13:44–61〕

LLM 另有无 payload 的 `llm/adapters-updated`，供路由目录变更后重新读取 provider/model 列表；它不能否决已提交的注册变更。〔本机 `dsh-llm/lib/types/types.d.ts`:10–21〕

### 工具流水线

官方顺序是：**记录 tool/call → pre-execute → 单调 guard → execute/body → 定义自己的 projectContent → post-execute → finalizeContent → tools/result → 记录 tool/result**。拒绝可跳过 body；前置/管道异常有些直接走最终失败，不能要求 post-execute 看见每一种异常。官方已有[流水线图](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/docs/tool-execution-pipeline.zh.md#L8-L65)，无需再构造工具执行循环。〔L15:875–916、973–1059〕

| 公开名称 / 模式 | 能做什么 | 真正边界 |
|---|---|---|
| `tools/pre-execute` / waterfall | allow、deny、cancel、ask | name、callId、已解析参数属于不可改身份；**无输入重写**。ask 需要 approval service；缺少服务或 agent 时降级为拒绝 |
| `ToolRuntime.guard()` | allow 后执行单调的 deny-or-abstain 检查 | 没有 allow 结果，不能由后续监听器把硬拒绝翻回许可；不是普通 waterfall |
| `tools/execute` / waterfall | 包装 dispatch，用于超时、重试、checkpoint 或观测；可返回规范结果 | 仅 exec.signal 可临时替换；caller signal 会重新合并。包装后的成功 value 仍按工具 output schema 校验与渲染 |
| `tools/post-execute` / waterfall | accept；替换 content **或**成功 value；增加 additionalContexts；block 为模型反馈错误 | 不可同时替换 value/content；不能用 value 把失败结果变成功；block 发生在 body 之后，不能撤销已经发生的外部副作用 |
| `tools/result` / emit | 观察冻结且 JSON 无损的最终执行结果 | 不是 veto/修改点；此时 loop 尚需追加 durable tool/result。独立 `ctx.tools.execute()` 也会通知，不代表一定有 agent Session 节点 |
| `tools/ptc-dispatch-log` / waterfall | 改 PTC 子调用日志副本的 content，例如保留预览与全文 locator | 程序已收到完整 value，模型不看这条子日志；不修改程序实际结果 |

来源：〔L5:37–102、114–158、216–242、275–321、437–478、515–522；L15:1091–1098、1152–1188、1232–1252〕。

工具输出的 canonical `value` 是执行期值，**不会直接存进普通 durable tool/result**；持久的是模型-facing content、错误、可选 meta。需要“页面用结构化结果”时应使用官方输出/presentation 契约，不能假设 tools/result 实时对象就是完整的历史存储格式。〔L5:192–204、412–435；L1:362–389〕

`tools/execute` 可做协作取消，但官方明说不能硬杀同进程且忽略 signal 的代码；异步策略和工具都要传播 signal，并在拥有的工作停稳后才 resolve。超时不是丢弃 Promise 继续运行。〔L5:38–64、118–123；L15:936–970〕

## 5. emit、serial、waterfall、范围和释放

| 机制 | 官方语义 | 写插件时的含义 |
|---|---|---|
| emit | 同步依次调用，不等待 Promise | 一般不用于需等待的准入。裸 Cordis emit 可能受同步 throw 影响；DSH 多个通知点另做逐观察者隔离 |
| serial | 按顺序 await，遇到非 null/false/undefined 返回值停止余下监听器 | 事件自己的类型决定能返回什么；`agent/turn-stopping` 声明 void，不应返回自定义 veto |
| waterfall | 监听器围住最后的 next；最外层先进入 | 不调用 next 会截断后续链；`await next()` 后可保留/调整下游 Decision。不是自动“合并所有结果” |
| parallel | 等待所有监听器完成，收集拒绝 | `session/flush` 用它等待所有后端，不提供 waterfall veto |

依据：〔L16:7–14、177–243〕。监听器默认按注册顺序，`prepend` 可前置；`global` 绕过 context filter。**原生 waterfall 并不天然采用最严格决策合并**，`deny > ask > allow` 是 command-hook 协议库自己的折叠规则。〔L16:111–117、165–174、254–259；R9:65〕

`agent.ctx` 挂的贡献只属于该 agent，随释放撤销。`dsh-scope` 按对象身份路由，未标记监听器可全局观察；带 scope 的监听器收到自身及后代范围事件，不向子范围反向传播。不是所有事件都按 agent 过滤：`tools/change` 明确全局，`llm/stream` 绑定 LlmRuntime；应根据 options.sessionId 等相关信息选择观察范围。〔L3:148–149；L17:56–97；L5:93–102；L7:33–45〕

`ctx.on()` 返回移除函数，并由当前 fiber 拥有，fiber 卸载会自动移除，卸载后不能再注册。**移除监听器不等于已开始的异步工作已经结束**；例如官方 llm-retry 额外取消 lifetime、移除监听器并等待 active recovery，scope 也提供等待共同完成的 dispose。原生插件可以拥有资源，但须遵守官方停稳边界。〔L16:254–259、277–301；L18:183–195；L17:56–78〕

持久扩展还有 `appendPluginRecord()`，但官方明确将它限定为实验机制：`plugin:` 记录标为 ignorable，不进入消息 surface，未知读取器保留并跳过，格式迁移只作 best-effort 保留；上游检查还限制生产调用者为 `packages/experimental/`。它不能被表述成适用于任意业务核心状态的稳定存储 API。〔L2:94–115；L1:514–543〕

## 6. 已有 policy 如何使用这些扩展点

| 官方插件 | 使用的接口 | 已经实现的行为与用途 |
|---|---|---|
| `dsh-session-checkpoint-policy` | llm/stream、tools/execute、agent/pre-step | 请求/顶层工具的已记录前缀先 flush，再分发；flush 失败阻止下游。解决 durable 边界，不是计时插件 |
| `dsh-tool-call-timeout-policy` | tools/execute | 读取工具 timeoutMs，临时替换 signal，等待 next 完成，归一化自身超时，再恢复 signal；不能硬中断不合作代码 |
| `dsh-llm-retry` | agent/request-error | 读取 provider retryPolicy，持久记 retry、可取消退避、retry-started，然后返回 retry；自身 dispose 会取消并排空 |
| `dsh-compaction-basic` | agent/pre-step、agent/request-error，辅以通知 | pre-step 检测压力，overflow 后通过官方 compaction 改善 surface 并在有进展时重试；不是另一个 agent loop |
| `dsh-spill-policy` | tools/post-execute、tools/ptc-dispatch-log | 在保留下游决定的基础上限制内联内容、提供全文定位；PTC 日志副本也可缩减 |
| `dsh-repeat-tool-reminder` | tools/post-execute、agent/pre-step | 对重复调用附加上下文提醒；源码保留下游 block/accept 决定，新真人消息重置链；不是硬拒绝器 |
| `dsh-fs-observation-policy` | fs/write-intent、fs/edit-intent、fs/observed | 对工具文件变更施加观察版本约束；是更下层的 fs seam，不能宣称 Bash 写文件也经过它 |

来源依次为〔L19:17–30、49–75；L20:110–141；L18:129–133、135–195；L21:834–886；L22:237–259；L23:2247–2264；L14:79–94〕。这些是可直接研究和复用的官方实现证据；实际生效仍取决于宿主装配、注入服务与配置，安装包存在本身不构成运行证明。

## 7. Claude Code / Codex command hook 兼容层

这是官方 rc.3 已有的**可选实验插件**，不是从 Cordis 的一般能力推测出来的未来功能。两个包的版本、源码位置与公开名称见 [Claude 桥接 package.json](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/experimental/hooks-claude-code/package.json#L1-L22) 和 [Codex 桥接 package.json](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/experimental/hooks-codex/package.json#L1-L22)。

| 能力 | Claude Code 桥接 | Codex 桥接 |
|---|---|---|
| 配置入口 | 必填 configPath；可读 bare hooks 或 settings.hooks；可配 pluginRoot/projectDir 替换 | 必填 configPath；可读 bare hooks 或 hooks wrapper；可配 payload 的静态 model |
| SessionStart | 在 agent/created 中等待命令后注入 JSON 上下文 | 同一边界等待命令，可接受纯 stdout 或 JSON 上下文 |
| UserPromptSubmit | 阻止该步输入或附加 JSON 上下文 | 阻止该步输入或附加纯 stdout/JSON 上下文 |
| PreToolUse | deny / ask；allow 仍向下委托 | 只对 deny 施加阻止，其他向下委托 |
| PostToolUse | block 为反馈错误或附加上下文 | 同样；参数只提供 `{ command }`，不保真展示非 Shell 工具参数 |
| Stop | 阻止结果转换为 steer，从而再执行一步 | 同样 |
| SubagentStart / SubagentStop | 有：同进程仍活跃 child 可注入；stop 只观察 | 不支持 |

配置、事件范围：〔R3:11–19、64–119；R4:10–11、34–82；R5:49–70、188–273；R6:50–83、209–302〕。Codex payload 简化见〔R5:311–329〕。

### 运行、记录和权限边界

- 配置通过 **Node `readFileSync(configPath)` 在插件加载时读取一次**，相对路径基于启动进程；没有按每个 Session 自动发现 `.claude/.codex` 配置，也没有产品级配置分层或热更新。这和“用户把文件放进工作区便自动启用”不同。〔R5:49–57、92–103；R6:50–59、106–122〕
- command 不在桥接器里自行 `spawn`；共享 runner 把 command、stdin JSON、timeoutMs、signal、workdir/env 交给注入的 **`ctx.shell.resolve()` / `execute()`**。它跑在哪个机器或容器、用什么权限，取决于实际 shell provider，不能仅凭包名认定沙盒隔离。两个桥接都注入 shell/sessionProjections/workingDirectory；工作目录由 Session 的 workingDirectory 服务决定，Claude child stop 读取最终已提交目录。〔R10:67–104；R5:46–48、129–152；R6:45–48、148–179〕
- 默认每条 hook 期限是 600000ms，可由配置或每条 timeout 秒值覆盖；配对的 hook/result 有该命令自身 durationMs，计时由官方 runner 完成。**这是命令 hook 的审计耗时，不是任意原生插件都会自动获得的 span。**〔R10:13–20、49–74；R7:26–48〕
- 同一 hook 点匹配的命令按配置顺序串行执行；退出码 2 具有阻止语义，其他失败一般记录后继续，匹配结果按协议折叠。只有带开放 turn 的点写 hook/invoked/result；SessionStart 不在 turn 内，改为记录注入上下文；Claude subagent 的脱离通知也不写这一对。〔R9:63–78；R5:129–172；R6:134–138、287–302〕
- **不要把一般插件 hook 和 `hook/*` 节点画等号。** 普通原生 Cordis 插件不会自动记录这两个审计节点；它们是桥接协议明确写出的记录。〔R7:43–48；R8:75–103〕

### 已交付子集的限制

这些限制来自 rc.3 源码和该版本 README，不能把参考产品的其他能力一并承诺：只运行 command handler，Codex 还跳过 `async:true`；`updatedInput` 不应用；`continue:false` 记录后没有运行级停止效果；`systemMessage` 不作为模型内容呈现。Stop 通过 steer 继续同一 turn 的下一步，`stop_hook_active` 固定 false，没有连续阻止上限。Claude 的工具前 ask 仍依赖宿主 approval seam。〔R3:94–106；R4:61–72；R5:164–175、259–271；R6:181–185、243–281；R9:126–130〕

两份 README 有一处需明确的**同版本文档漂移**：仍将 SessionStart 描述成 detached、可能错过首请求；但 rc.3 两个 `src/index.ts` 均注册 async `agent/created` 并 `await run`，核心合约也规定 serial 等待初始化。因此本报告以实现为准：SessionStart 在创建完成前等待；脱离执行仍适用于 Claude subagent emit 点，且有 drain 清理。不能照抄 README 的旧限制。〔R1:99–101、176；R2:172；R5:188–199；R6:209–220、287–302；L3:214–231〕

## 8. trace 查询的用途与已证实范围

`traceSession(id)` 给 target、ancestors、descendants；若父 Session 不在可见 corpus 内，返回不完整血缘及 unresolvedParentId。`traceEvent({sessionId,seq})` 给 replacedBy、replacementChain、replacedEventSeqs、sourceEventSeqs、derivedEventSeqs；`readEvent` 则给目标与前后窗口。这些适合解释“它从哪里来、哪条替换了哪条、派生内容引用什么”，不是 request/工具 body 的开始结束时间树。〔L9:57–128；L10:129–150；[官方固定查询实现](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/session-query/session-query/src/index.ts#L319-L346)〕

| 状态 | 本次结论 |
|---|---|
| 已证实 | rc.3 的日志词汇、seq/time 分配、消息 surface、紧凑 stream、原生干预点、scope/dispose、官方 policy 实例、两个实验 command-hook 桥接器及其限制 |
| 已证实 | header/context 不是每次请求节点；通知不是 durable 日志；tools/result 不是修改点；关系 trace 不是性能 span |
| 未做动态验证 | 各 provider 的实际流片频率、时钟差异；command hook 在当前 SSH Task 沙盒中的落点、取消和文件可达性；实验包安装运行与 OrchMesh 适配；精确版本发布状态已由 npm 元数据单独确认 |
| 不能从本文推出 | OrchMesh 页面已展示 SDK 全部节点；用户已能在本项目配置 shell hook；任何工具都可被硬中断；全部失败都有持久 attempt；任意插件都会自动记录 hook 耗时 |

## 9. OrchMesh 当前接到哪里，后续怎样扩展

### 当前已接入的部分

| 项目中的接法 | 对应官方能力 | 当前实际用途 |
|---|---|---|
| [task-worker.mjs:110](https://github.com/ABClize/OrchMesh/blob/e953866/apps/runtime/task-worker.mjs) 的 110–157 行 | 官方 Session、Projection、Agent Loop、Checkpoint、Skills、LLM、工具及策略插件 | 按任务组合运行能力。当前不是直接加载完整 sdk profile，也没有第二套模型循环 |
| [task-worker.mjs:187](https://github.com/ABClize/OrchMesh/blob/e953866/apps/runtime/task-worker.mjs) 的 187–202 行 | `agent/assistant-stream`、`session/event` | 把当前 Session 的实时输出和已提交日志事件转给平台 |
| [prompt-observation.mjs:4](https://github.com/ABClize/OrchMesh/blob/e953866/apps/runtime/prompt-observation.mjs) 的 4–35 行 | `llm/stream` | 只读保存实际模型输入快照，再继续 `next()`；这是现成 hook 的使用实例 |
| [task-output.mjs:120](https://github.com/ABClize/OrchMesh/blob/e953866/apps/runtime/task-output.mjs) 的 120–130 行 | `tools/post-execute` | 保留提问工具的结构化结果，尊重后续策略的拒绝和替换；大结果留存主体复用官方 SpillPolicy |
| [task-questions.mjs:28](https://github.com/ABClize/OrchMesh/blob/e953866/apps/runtime/task-questions.mjs) 的 28–40 行 | `user-questions/request` | 把官方问题接到网页回答入口，保留调用 ID 和取消信号 |
| [task-policies.mjs:29](https://github.com/ABClize/OrchMesh/blob/e953866/apps/runtime/task-policies.mjs) 的 29–60 行 | 官方超时、token、压缩、图片和重复工具插件 | 已经通过官方扩展点参与执行，不能仅凭没有页面开关就说 SDK 能力未启用 |

**SDK 有的节点，不等于网页已经能看到。** [observation.py:181](../../apps/server/src/orchmesh/platform/observation.py) 的 181–241 行仅公开 turn、step、真人输入、assistant、tool 和 retry 等指定类型及字段；request/header/context、system/developer、其他来源的 user/message 和未来 hook 审计节点不在这个通用接口的当前白名单里。它保留公开记录的原始 seq/time，过滤后 seq 有空号是正常现象，不应重新编号。模型输入另有任务授权的 effective-prompt 接口。这是产品展示和字段选择，不代表 SDK 没有记录。

当前 [Agent Definition](../../apps/server/src/orchmesh/platform/catalog.py) 的 28–37 行只有职责、工具、知识和 Skill 等字段，且拒绝额外字段；[runtime 依赖](https://github.com/ABClize/OrchMesh/blob/e953866/apps/runtime/package.json) 和上述 worker 没有挂载两个实验 command-hook 桥接器。因此 **当前用户尚不能在 OrchMesh 为智能体配置 hooks.json**，不能把 SDK 的可扩展性写成项目已上线功能。

### 适合复用的扩展方式（建议，尚未实施）

1. **平台自身的规则写成 DSH 原生插件。** 例如工具前检查、工具后整理结果、结束前检查成果，直接用已有扩展点和对应 Decision，不增加另一个 EventBus、HookRunner、模型循环或恢复队列。只需看过程的功能使用只读通知，不占用执行门禁。
2. **需要导入已有 hooks.json 时复用官方兼容包。** 保留其明确支持的事件子集；若未来按智能体配置，应将配置随发布版本冻结，在该 Task worker 中装配，而不是让进程读取一份不断变化的全局用户配置。此项需要新增产品/API 配置，当前尚未实现。
3. **脚本执行沿用任务已有 Shell。** 官方 runner 走 ctx.shell，当前 [task-remote.mjs](https://github.com/ABClize/OrchMesh/blob/e953866/apps/runtime/task-remote.mjs) 的 13–42 行把执行能力接到 SSH Task 沙盒；有 execution 才挂载 Bash，纯聊天并不因此自动获得脚本能力。桥接器的 configPath 则由可信 Node 进程读取，不能把它误当远端工作区文件的自动发现。具体注入、路径和取消需在接入时动态验收。
4. **平台任务状态继续由平台处理。** [协作工具](../../apps/server/src/orchmesh/platform/tools.py) 的 49–70 行通过 A2A 发起独立的已发布智能体任务；这不是 DSH 进程内 subagent service。不能默认 Claude 桥接的 SubagentStart/Stop 会捕获这些 A2A 子任务。跨任务完成、等待与恢复仍由现有 DBOS/A2A/Task 路径负责；DSH hook 只处理它实际拥有的执行边界。职责划分见[当前架构](../architecture/agent-platform-v1.md)。

从当前需求出发，扩展能力已经足够覆盖输入补充、工具门禁、结果整理、结束检查和模型配置选择。先按这些明确用途选官方入口，再决定页面是否需要展示其日志；无需为每个 hook 发明一个计时节点。

## 证据索引

表内 L1 至 L23 链接到当时锁定的 npm 版本，链接文字给出包内文件路径。文内行号对应 [e953866 的依赖锁](https://github.com/ABClize/OrchMesh/blob/e953866/apps/runtime/package-lock.json) 安装出的文件。新版任务运行环境已移除这些依赖。

| 编号 | 本机文件 |
|---|---|
| L0 | [apps/runtime/package.json](https://github.com/ABClize/OrchMesh/blob/e953866/apps/runtime/package.json) |
| L1 | [dsh-session/lib/types/types.d.ts](https://www.npmjs.com/package/@deepseek-ai/dsh-session/v/0.2.1-rc.3) |
| L2 | [dsh-session/lib/types/index.d.ts](https://www.npmjs.com/package/@deepseek-ai/dsh-session/v/0.2.1-rc.3) |
| L3 | [dsh-agent/lib/types/runtime-types.d.ts](https://www.npmjs.com/package/@deepseek-ai/dsh-agent/v/0.2.1-rc.3) |
| L4 | [dsh-agent/lib/types/types.d.ts](https://www.npmjs.com/package/@deepseek-ai/dsh-agent/v/0.2.1-rc.3) |
| L5 | [dsh-tools/lib/types/index.d.ts](https://www.npmjs.com/package/@deepseek-ai/dsh-tools/v/0.2.1-rc.3) |
| L6 | [dsh-llm/lib/types/assistant-stream.d.ts](https://www.npmjs.com/package/@deepseek-ai/dsh-llm/v/0.2.1-rc.3) |
| L7 | [dsh-llm/lib/types/index.d.ts](https://www.npmjs.com/package/@deepseek-ai/dsh-llm/v/0.2.1-rc.3) |
| L8 | [dsh-tools/lib/types/types.d.ts](https://www.npmjs.com/package/@deepseek-ai/dsh-tools/v/0.2.1-rc.3) |
| L9 | [dsh-session-query/lib/types/types.d.ts](https://www.npmjs.com/package/@deepseek-ai/dsh-session-query/v/0.2.1-rc.3) |
| L10 | [dsh-session-query/lib/types/index.d.ts](https://www.npmjs.com/package/@deepseek-ai/dsh-session-query/v/0.2.1-rc.3) |
| L11 | [dsh-session/lib/index.js](https://www.npmjs.com/package/@deepseek-ai/dsh-session/v/0.2.1-rc.3) |
| L12 | [dsh-agent-loop/lib/index.js](https://www.npmjs.com/package/@deepseek-ai/dsh-agent-loop/v/0.2.1-rc.3) |
| L13 | [dsh-agent/lib/types/dispatch.js](https://www.npmjs.com/package/@deepseek-ai/dsh-agent/v/0.2.1-rc.3) |
| L14 | [dsh-fs-observation-policy/lib/index.js](https://www.npmjs.com/package/@deepseek-ai/dsh-fs-observation-policy/v/0.2.1-rc.3) |
| L15 | [dsh-tools/lib/types/index.js](https://www.npmjs.com/package/@deepseek-ai/dsh-tools/v/0.2.1-rc.3) |
| L16 | [cordis/src/events.ts](https://www.npmjs.com/package/@deepseek-ai/cordis/v/4.0.5) |
| L17 | [dsh-scope/lib/types/index.d.ts](https://www.npmjs.com/package/@deepseek-ai/dsh-scope/v/0.2.1-rc.3) |
| L18 | [dsh-llm-retry/lib/types/index.js](https://www.npmjs.com/package/@deepseek-ai/dsh-llm-retry/v/0.2.1-rc.3) |
| L19 | [dsh-session-checkpoint-policy/lib/index.js](https://www.npmjs.com/package/@deepseek-ai/dsh-session-checkpoint-policy/v/0.2.1-rc.3) |
| L20 | [dsh-tool-call-timeout-policy/lib/index.js](https://www.npmjs.com/package/@deepseek-ai/dsh-tool-call-timeout-policy/v/0.2.1-rc.3) |
| L21 | [dsh-compaction-basic/lib/index.js](https://www.npmjs.com/package/@deepseek-ai/dsh-compaction-basic/v/0.2.1-rc.3) |
| L22 | [dsh-spill-policy/lib/index.js](https://www.npmjs.com/package/@deepseek-ai/dsh-spill-policy/v/0.2.1-rc.3) |
| L23 | [dsh-repeat-tool-reminder/lib/index.js](https://www.npmjs.com/package/@deepseek-ai/dsh-repeat-tool-reminder/v/0.2.1-rc.3) |

以下 `R*` 全部是官方仓库同一 rc.3 commit 的永久链接，文内行号对应这些 `.ts` / Markdown 文件；不以两份桥接 README 中关于参考产品“当前事件总数”的描述代表 Claude Code/Codex 今日产品能力。

- R1：[hooks-claude-code/README.zh.md](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/experimental/hooks-claude-code/README.zh.md)
- R2：[hooks-codex/README.zh.md](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/experimental/hooks-codex/README.zh.md)
- R3：[hooks-claude-code/src/config.ts](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/experimental/hooks-claude-code/src/config.ts)
- R4：[hooks-codex/src/config.ts](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/experimental/hooks-codex/src/config.ts)
- R5：[hooks-codex/src/index.ts](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/experimental/hooks-codex/src/index.ts)
- R6：[hooks-claude-code/src/index.ts](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/experimental/hooks-claude-code/src/index.ts)
- R7：[hook-protocol/src/types.ts](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/experimental/hook-protocol/src/types.ts)
- R8：[hook-protocol/src/events.ts](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/experimental/hook-protocol/src/events.ts)
- R9：[hook-protocol/README.zh.md](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/experimental/hook-protocol/README.zh.md)
- R10：[hook-protocol/src/runner.ts](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/experimental/hook-protocol/src/runner.ts)
