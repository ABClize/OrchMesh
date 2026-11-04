# Agent Loop 的长工具等待、超时与后台任务

调研日期：2026-11-04。范围：官方文档与固定提交源码；没有改产品代码、配置、依赖或 `.data/`，没有启动服务、执行长命令或真实模型验收。当前项目实际装配单列，不能用上游默认 bundle 推断项目已经启用全部保护。

## 结论

一个前台工具一小时不返回，**可以让调用它的 Agent 这一轮一小时无法进入下一次模型推理**。`async/await` 释放线程/事件循环，不等于结束这个 Agent 的等待；同批工具并行也不等于模型能绕过尚未完成的结果。DSH 与 Pi 的循环都先等待工具批次，再进入下一步，这是读取循环源码得出的结论。[DSH step](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/agent.ts#L549-L555)、[DSH 工具调度](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent-loop/src/tool-calls.ts#L199-L246)、[Pi 循环](https://github.com/earendil-works/pi/blob/676af1d777ef6f04b6bc8daf4cf3b9b1799cff4d/packages/agent/src/agent-loop.ts#L251-L295)

主流 harness 有各种保护，但不存在“用了成熟 harness，每一个工具就保证不会卡住”的统一保证。是否有期限、到期是停止等待还是停止工作、取消是否被执行、后台结果如何返回，都要看具体工具与运行装配。

这里说的“阻塞”首先指单个 Agent 的逻辑进度；是否影响其他 Agent、HTTP 请求或整个服务，还取决于进程隔离、事件循环与资源限制，不能仅凭一个工具未返回就推定全局卡死。

## 先分清几种期限

| 机制 | 到期/返回意味着什么 | 不能据此推断什么 |
| --- | --- | --- |
| 前台等待期限 | 将句柄/任务 ID 交回模型，工作可在后台继续 | 工作已停止、资源已释放 |
| 单工具执行期限 | 请求取消，或由执行后端终止进程，再返回超时结果 | 远端副作用被撤销；协作取消一定能及时结束 |
| idle timeout | 一段时间没有新数据/进度才超时 | 持续有数据的调用受到总时长限制 |
| 整轮/整任务总预算 | 所有模型、工具、重试、等待合计有截止时间 | 单靠某个工具的 timeout 或配置字段名称就已实现 |

后台任务需要显式的“启动 → 立即返回 ID → 查询/通知 → 取消/清理”协议。仅把函数写成 `async`，或仅把命令放进容器，不构成这种协议。以下上游机制分别体现了这些区别。

## Claude Code：前台等待与后台工作分开管理

以下为 2026-11-04 读取的可变官方文档，能力与默认值随版本变化，没有把在线最新版等同于本机安装版本。

- Bash 前台默认两分钟，默认可请求上限十分钟；长命令可以显式 `run_in_background`。前台到期通常转为后台并返回任务信息；`sleep`、关闭后台功能或 bare mode 等情况走停止路径。后台另有生命周期：本地交互会话通常没有后台时限；无人值守默认三十分钟，文本提示的单次 `-p` 默认十分钟，可配置。[Bash 工具官方说明](https://code.claude.com/docs/en/tools-reference#bash-tool-behavior)
- MCP 主会话工具默认超过两分钟转后台；子代理、IDE 服务器、通常的非交互调用等有例外。调用本身仍受 wall-clock/idle 期限约束：`MCP_TOOL_TIMEOUT` 默认约二十八小时，idle 默认网络五分钟、stdio 三十分钟。停止后台调用会取消请求，**不保证服务器停止或尚未产生副作用**。[MCP 官方说明](https://code.claude.com/docs/en/mcp#time-limits-on-mcp-tool-calls)、[自动后台化及其例外](https://code.claude.com/docs/en/mcp#automatic-backgrounding-of-long-tool-calls)
- `MCP_TIMEOUT` 是服务器启动期限，不能当作工具执行期限；工具执行用 `MCP_TOOL_TIMEOUT` 或服务器 `timeout`。MCP 自动后台化至少要求 v2.1.212，不能泛化为所有历史版本的行为。[官方环境变量](https://code.claude.com/docs/en/env-vars)

这里的核心是：到期先释放会话前台，不必杀掉合法长工作；但后台也需要状态、结果与取消管理。这是产品明确实现的机制，不能从“底层请求异步”推出。

## Pi：内置 Bash 支持可选超时，但默认没有超时

官方旧地址 `badlogic/pi-mono` 当前重定向到 `earendil-works/pi`。本次固定提交为 [`676af1d777ef6f04b6bc8daf4cf3b9b1799cff4d`](https://github.com/earendil-works/pi/commit/676af1d777ef6f04b6bc8daf4cf3b9b1799cff4d)，提交时间 2026-11-03 22:56:31 UTC；不代表 OrchMesh 锁定的 Pi AI 适配库拥有整套 Pi coding-agent 行为。

- 内置 Bash 参数只有 `command` 与可选的秒数 `timeout`；不传时 `resolveTimeoutMs()` 返回 `undefined`，没有默认 deadline。传入超时或收到 abort 时，本地执行后端调用 `killProcessTree()`；Unix 路径对进程组发送 SIGKILL，并有单进程 fallback。[Bash schema 与执行](https://github.com/earendil-works/pi/blob/676af1d777ef6f04b6bc8daf4cf3b9b1799cff4d/packages/coding-agent/src/core/tools/bash.ts#L21-L42)、[超时与取消实现](https://github.com/earendil-works/pi/blob/676af1d777ef6f04b6bc8daf4cf3b9b1799cff4d/packages/coding-agent/src/core/tools/bash.ts#L98-L162)、[进程终止实现](https://github.com/earendil-works/pi/blob/676af1d777ef6f04b6bc8daf4cf3b9b1799cff4d/packages/coding-agent/src/utils/shell.ts#L218-L263)
- 官方交互用法支持 Escape 停止当前任务；普通 Enter 输入要等当前响应及工具调用结束后才引导下一次响应。因此“可以打断”与“模型等待期间仍在独立推理”是两件事。[官方用法](https://github.com/earendil-works/pi/blob/676af1d777ef6f04b6bc8daf4cf3b9b1799cff4d/packages/coding-agent/docs/usage.md#L31-L40)
- 通用工具调度直接 `await tool.execute(...)`；并行模式也等待 `Promise.all` 的整批结果。这里没有替所有扩展工具套一层强制 deadline，忽略取消且不返回的自定义工具仍可拖住循环。[单工具执行](https://github.com/earendil-works/pi/blob/676af1d777ef6f04b6bc8daf4cf3b9b1799cff4d/packages/agent/src/agent-loop.ts#L831-L866)、[并行批次](https://github.com/earendil-works/pi/blob/676af1d777ef6f04b6bc8daf4cf3b9b1799cff4d/packages/agent/src/agent-loop.ts#L596-L676)

上述内置 Bash schema 没有 Claude Code 式 `run_in_background` 或任务句柄参数；这只是内置工具的边界，不能据此否认扩展包或用户自己的 tmux/任务管理工具可以实现后台执行。[官方扩展定位](https://github.com/earendil-works/pi/blob/676af1d777ef6f04b6bc8daf4cf3b9b1799cff4d/packages/coding-agent/README.md#L13-L21)

## DSH 0.2.1-rc.3：有官方机制，协作取消有明确限制

固定官方 release [`dsh-v0.2.1-rc.3`](https://github.com/deepseek-ai/deepseek-harness/releases/tag/dsh-v0.2.1-rc.3)，源码提交 [`1f81c047fc48fa190a683e469daa699857e9afe8`](https://github.com/deepseek-ai/deepseek-harness/commit/1f81c047fc48fa190a683e469daa699857e9afe8)。以下是该提交能力，项目是否挂载另查。

| 上游机制 | 实际语义 |
| --- | --- |
| `dsh-tool-call-timeout-policy` | 官方基础 bundle 启用；只处理工具定义声明的 `timeoutMs`，没有全工具默认值。deadline 到期 abort 派生 signal；仍在 `await next()`，下游结束后才替换成 `TOOL_TIMEOUT`。不理会/迟缓处理取消的工具能继续拖住调用者。[官方合约](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/guard/timeout-policy/README.md#L26-L46)、[实际 await](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/guard/timeout-policy/src/index.ts#L55-L81) |
| Bash 执行后端 | `bash-local` 默认 120,000ms，上限 600,000ms；`bash-sandbox` 继承其进程机制。无 jobs 时使用 executor 自己的 deadline-kill，不依赖上述通用 policy；Bash 本身也不声明 policy 的 `timeoutMs`。[默认值](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/shell/bash-local/src/index.ts#L97-L106)、[deadline](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/shell/bash-local/src/index.ts#L206-L226)、[sandbox 继承](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/shell/bash-sandbox/README.md#L76-L78) |
| Bash 后台/超时转后台 | 需要 jobs runtime 与控制工具；可立即返回 job ID，也可在前台等待超时后返回同一个 job ID。jobs 缺失、拒绝注册或关闭 promotion 时退回执行超时终止；后台工作本身无 executor 总期限，需要 `job_kill`/owner disposal。[官方后台合约](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/shell/tool-bash/README.md#L60-L74)、[已知期限边界](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/shell/tool-bash/README.md#L217-L218) |
| MCP 客户端 | 自带 `toolCallTimeoutMs`，默认 60,000ms；调用 SDK 时传入该 timeout 与 execution signal。不能因为未挂通用 timeout-policy 就说 MCP 也完全没有期限。[官方配置](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/mcp/mcp-client/README.md#L56-L62)、[传给 SDK](https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/mcp/mcp-client/src/tools.ts#L133-L142) |

**单工具期限不等于整轮总预算。** 多次顺序调用、模型输出、重试和等待仍可能累积很久；“配置里写了 timeout”也不足以证明实际路径消费了它。通用 policy 的不足不能用简单 `Promise.race` 后丢弃旧工作来掩盖：调用者虽可提前返回，旧写操作或远端副作用仍可能继续，这需要能力后端与平台生命周期共同处理。此段为上述控制流推导出的工程判断，不是上游提供的额外保证。

## OrchMesh 当前装配核查

本节是 2026-11-04 对当前工作区和已安装锁定包的静态核查，没有把源码检查称为各类故障的运行验收。产品逻辑、配置和依赖均未修改。之前五分钟提问的真实验收仅证明该条路径，不能推导所有工具都有相同保护。

| 环节 | 当前实际装配 / 证据 | 判断 |
| --- | --- | --- |
| 模型循环 | `apps/runtime/task-worker.mjs` 逐项挂载官方 `Loop`、`Tools` 等，而非整个默认 DSH bundle | 沿用官方循环，但默认 bundle 的插件不自动全部出现 |
| 通用工具超时 | `task-worker.mjs` 未挂 timeout-policy；从运行目录执行 `require.resolve('@deepseek-ai/dsh-tool-call-timeout-policy')` 为 not-installed；`dsh-tools/README.md` 明确声明值不自行执行 | 当前没有全工具 deadline；单独给 definition 写 timeoutMs 也不会生效 |
| Bash | `task-remote.mjs` 挂 `Bash` 时只配置 cwd，已安装 bash-sandbox 继承 bash-local 的 120,000ms 默认与 600,000ms 上限 | 正常执行路径默认两分钟、模型覆盖最多十分钟；这是 executor 的期限，与通用 policy 无关 |
| Bash 后台 | `dsh-jobs-local`、`dsh-tool-jobs` 均无法在当前 runtime resolve，composition 也未挂载 | 当前没有官方 job ID / job_output / job_kill 体系；不能宣称长命令自动转后台 |
| MCP | `task-mcp.mjs` 挂官方 MCP client，SSE 适配 `mcp-sse.mjs` 同样向 SDK 传 signal 和默认 60,000ms | 两种传输有请求期限；不保证远端副作用随本地超时终止 |
| 网页与搜索 | FetchHttp 挂载默认 30,000ms provider backstop；ToolWeb 的 searchTimeoutMs/fetchTimeoutMs 是工具定义声明预算，需要未挂载的 timeout-policy；DeepSeek search provider 的 fetch 只转发调用方 signal | web_fetch 仍有独立 provider 期限；web_search 不能把声明的 30 秒称作已执行的截止时间，存在长时间等待风险 |
| LLM 流 | `model-route.mjs` 未覆盖 streamIdleTimeoutMs/retryPolicy；本机 pi-ai 源码默认 300,000ms idle watchdog，Retry 挂载且使用 normal 五次重试 | 五分钟无模型流数据会超时，但 idle watchdog 不是总时长预算，多次重试也会累积时间 |
| 提问 | `task-questions.mjs` 强制 300 秒，续接通过现有 DBOS 截止时间，超时后收束 waiting_message | 这条路径已有专门保护和真实五分钟验收，不是全局工具策略 |
| 平台 RPC | `task-worker.mjs` 的平台 spec.execute 直接 await request(spec.name, args, exec.callId)，未传 exec.signal，也没有 deadline；Python engine.handle_tool await invoke | request_execution、协作等待等平台调用可能一直占住该 Agent 的前台步骤；取消传播也不是全链路统一的 |
| 容器操作 | `platform/sandbox.py::command` 直接 await process.communicate()，没有外围 timeout；SSH ConnectTimeout 10 秒只约束连接阶段 | Docker CLI、启动或清理卡住不受 Bash 的执行期限保护 |
| 整任务 | `Settings.run_timeout = 1800` 在当前 server src 中仅有定义，无读取/应用；`engine.py` 的 worker stdout 循环及 proc.wait 没有整体 deadline；官方 agent-loop 文档也明确没有内置 turn budget | 不能声称任务三十分钟会自动截止。DBOS 的持久受理/恢复不会替代缺失的期限 |
| 停止/隔离 | 当前每 Task 独立 Node worker，Engine.stop 取消 DBOS workflow 并释放任务容器；_run.finally 取消 handler、回收子进程，launch_child 配父进程死亡信号 | 有停止和隔离路径，但尚不能据此保证任何不配合取消的 handler、外部命令及清理操作都能在固定时间内结束 |

与节点事件循环还要再分一层：异步远端调用一小时未返回，通常只是该任务一直等待；若工具在同一 Node 线程跑同步死循环，连该进程内的 JS 计时器都无法及时执行，需进程外监督来终止。Node 对长同步回调阻塞事件循环的边界有明确说明。[Node 官方说明](https://nodejs.org/learn/asynchronous-work/dont-block-the-event-loop)

## 对当前项目的建议（尚未实施）

1. 接入匹配版本的官方 timeout-policy，核对每项工具是否声明合理预算、是否观察 signal；尤其补上 web_search 的声明与实际执行之间的缺口。Bash 继续由自身 executor 控制，不叠加冲突期限。
2. 给平台 RPC、Docker/SSH 准备和清理操作设置各自的可执行截止时间，并补齐跨进程取消协议；只包装 Promise.race 会遗留仍在执行的写操作，不能视作完成清理。
3. 按任务级 Docker/SSH provider 能力核对官方 jobs runtime 的适配，再为合法长命令提供 job ID、结果通知、查询与取消；不使用未跟踪的 shell 后台进程假装已有 job 生命周期。
4. 在 FastAPI/DBOS 所拥有的执行生命周期上增加可审计的总预算和进程外看门狗；先协作取消，宽限期后再回收实际 Task worker/沙盒。人工等待、持久协作等待、正在执行与 idle 需分别定义计时语义，不因采用硬限就另造一套 agent loop 或恢复队列。
5. 超时表示结果可能未知，先核查副作用与已保存日志再决定是否重试；针对不返回的工具、忽略取消、失联远端、启动/清理挂住及多次模型重试做独立故障注入验证。本轮没有运行这些新故障验收。
