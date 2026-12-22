# 多智能体观测接口（前端接入契约）

本接口只读，不改变调度、恢复或工具执行。前端可以自行设计树、节点连线、泳道和执行详情。无需 Affect UI，也不依赖其数据类型。

## 数据来源与边界

- 平台 `Task` 提供调用身份、归属、父子调用关系和最终状态；图由这些记录按 Agent 聚合。`TaskWait` 提供详情中的**当前**等待依赖。
- DSH 官方 `sessionPersistence.open(id, "read")` / `handle.read(offset, length)` 提供经过官方校验的真实日志，保留 `seq`、`time`、`type`。不直接解析 JSONL，不写第二套事件数据库，不抢占写句柄。
- 不使用冷读取器补出的虚拟中断事件作为游标。重启后同一 task 的真实事件序号不变；新读进程无需内存缓存即可回放。
- 实时快照复用运行器已经接收的官方流式事件及聊天投影。历史事件在官方持久化可见后出现；实时文本可能领先于日志。未持久化的流式片段不保证崩溃后可回放。
- `resuming_or_transitioning` 只表示活动任务当前没有本 API 进程的 worker 投影，不能据此断言刚刚发生重启或 worker 故障。
- 不提供虚构进度百分比、费用或精确恢复次数。Token 仅在官方 `assistant/message.usage` 存在时可用。`step/start` 是一步模型调用和工具执行的起点，不等于精确模型请求开始时间。

## 认证

所有请求使用 `Authorization: Bearer <access_token>`。普通用户只允许查看自己所属任务；管理员可通过管理后台跨用户只读查看任务、调用图、历史与实际提示词。此权限不授予停止任务、回答问题或访问其他用户文件的能力。管理员也可以查看已删除对话留下的任务链路。不存在和无权限均返回 404。SSE 在响应头发送前校验归属和游标，并在连接中持续校验令牌。

### 最近一次模型输入

`GET /api/tasks/{task_id}/effective-prompt` 允许任务所属用户和管理员读取，复用任务访问范围校验；未登录返回 401，不存在或无权访问返回 404。返回 `{available, snapshot}`；无记录时 `snapshot` 为 `null`。新快照包含 `captured_at`、`task_id`、`session_id`、`model`、`boundary: "dsh-llm-stream"` 和 `input`：

- `input.system`：可选请求级系统文本，没有则为 `null`。
- `input.messages`：官方 `llm/stream` 收到的完整消息数组，保留角色、重复条目、工具调用/结果及每条消息内部内容块的原始顺序。
- `input.tools`：同一请求的独立工具定义数组，保留原始定义和顺序，不插入消息序号。

观察器在继续执行前同步序列化，原样传递请求与模型流；只保留当前主 Session 最近一次普通模型请求，不让标题生成或上下文压缩覆盖记录，不保存认证头或提供商配置。这里是模型适配器输入，提供商适配后可能合并系统消息或投影内容，不能作为最终 HTTP 报文。读取上限仍为 16MiB。新界面不解析旧分类快照，不迁移历史。

浏览器用支持自定义 headers 的 fetch SSE 客户端；不要把令牌放 URL。原生 EventSource 不能设置本项目需要的 Authorization header。

## 接口目录

### 甘特图的时间口径

甘特图沿用任务与 DSH 原始事件的时钟。每个任务组内的原生执行记录按 DSH `seq` 升序排列，聚合行使用所含首条事件的 `seq`，不再按类型或时间重新编排。`time` 仅用于时间轴位置和耗时。`seq` 只在所属 Session 内有效，不跨 Session 比较大小；各任务仍分别成组，不把各行耗时相加当成总耗时。

| 显示内容 | 时间来源 | 含义 |
| --- | --- | --- |
| 智能体任务 | `Task.created_at → finished_at` | 平台接收任务至完成，包含等待、执行及结束处理 |
| 创建任务 | `Task.created_at` 至第一条 `user/message.time` | 合并任务等待、执行准备和首次输入写入；首个 Input 不再单列，选中后在下方显示原始输入 |
| 后续 Input | 后续 `user/message.time` | 追加输入写入会话的时间点，不是点击发送时间，没有持续时间 |
| Model | `step/start` 至模型回复或尝试记录 | DSH 步骤开始至回复的耗时，包含输入整理与重试，后续工具另计；并非模型网络请求的精确耗时。首个输出时间取 DSH 原始记录，等待时长从步骤起点计算 |
| 工具 | `tool/call → tool/result` | 按调用 ID 配对，保留并行关系 |
| 结束处理 | 最后 `turn/end` 至任务完成 | 平台记录完成前的区间，未进一步细分 |

DSH 会先写入 `step/start`，随后在步骤内整理并写入输入，最后才调用模型流。合并为「创建任务」只改变甘特图分组，Model 的原始步骤起点和耗时保持不变，因此两个区间可能有少量交叠，不能按行相加。其余记录在流式数据或历史分页更新后仍按原始 `seq` 恢复顺序；时间缺失或倒退也不改变 `seq` 顺序、不补造时间。执行轨迹保留首个 Input 及其原始序号。

灰色「创建任务」和「结束处理」是 OrchMesh 根据平台 Task 时间与 DSH 记录计算的补充区间，分别放在原生记录区域的前后。它们不是 DSH 原生事件，没有也不伪造 `seq`；创建任务仅引用原始输入作为查看详情的跳转目标。

只有已加载记录从 `turn/start` 开始，且首条输入的时间处于有效 Task 范围时才合并「创建任务」。首条输入尚未读到、时间缺失或越界时不补造区间，也不隐藏原始 Input；后续输入保持独立。结束处理要求历史已完整读完且末条记录为 `turn/end`。

进入或重新切入甘特图时，任务执行记录默认展开并按需读取；新出现的任务同样默认展开。手动收起在本次图表打开期间保留，数据刷新不会强制重新展开；尚未打开甘特图时不为它预读历史。历史读取继续复用分页和每个图表内的并发限制。

智能体任务行（例如 OrchMesh）点击整行展开/收起其执行记录，名称、任务总时间条及行内空白均使用这一行为；旁边箭头使用同一展开状态，不打开任务详情卡片。Model、工具、创建任务、追加输入与结束处理等具体记录则统一在图表下方展示只读详情，适用于当前和历史任务。选中记录不自动切换执行过程或替换当前请求，关闭详情返回对应行的键盘焦点。工具详情显示原始参数和结果，生命周期区间显示其真实耗时与说明。

### 只读接口

| 方法与路径 | 用途 |
| --- | --- |
| GET `/api/conversations/{conversation_id}/graph?root_id=…` | 获取调用图；省略 root_id 返回该对话的全部运行 |
| GET `/api/conversations/{conversation_id}/graph/events?root_id=…` | 图的 SSE 更新，包含新子任务和状态变化 |
| GET `/api/tasks/{task_id}` | 根任务或任意子任务的详情和当前消息 |
| GET `/api/tasks/{task_id}/history?after=-1&limit=100` | 分页回放官方持久事件 |
| GET `/api/tasks/{task_id}/session-history?after=-1&limit=100` | 从任务的真实存储绑定读取完整 Session 的分页轨迹和 Task 范围 |
| GET `/api/tasks/{task_id}/events?after=-1` | 任务快照与可续读历史的 SSE |

交互沿用现有 `/api/tasks/{task_id}/answers` 和 `/api/conversations/{id}/stop`。本次没有增加独立取消子任务、重试或修改计划接口；不要仅因为界面有按钮就假设后端支持。

## 管理任务的 Session 分组（2026-11-02）

仅管理员可使用 `GET /api/admin/task-sessions`，筛选参数与 `/api/admin/tasks` 相同：`search/status/period/kind/worker/agent_id/owner_id`。先筛选、按 Session 分组，再以 `offset` 分页，每页 50 组。响应 `total` 为符合筛选的 Session 数，`task_total` 为任务数，`items` 包含会话标题、所属用户、Session 身份、匹配任务数、状态计数以及首次/最近活动时间。

分组 `key` 是不透明身份，区分原生/旧存储、owner、Conversation 和有效 Session ID。同名标题不能作为分组键。旧 Task 的空 Session 映射回退到其独立 Task ID，不把同一旧 Conversation 的多个独立日志伪装成一个 Session；子任务自己的 Session 仍单独显示，并保留 `parent_id`。标题只从 owner 匹配的 Conversation 读取，来源已移除时保留任务组及安全回退标题。

展开一组时请求 `/api/admin/tasks?session_id=…&legacy_session=…&conversation_id=…&owner_id=…&order=oldest`，同时保留当前筛选，任务页每页 50 项。Session 按最近一次已知创建/结束活动倒序；组内按 `created_at` 正序，同一时间以原生 `session_start_seq`（NULL 在后）及 Task ID 稳定排序。结束时间或恢复重试不改变 Task 的创建顺序。

指定 Session 范围时，Task 行额外返回稳定 `session_order`：排名在该 Session 全部原始 Task 上计算，早于搜索、状态等筛选，并包含已从管理列表隐藏的 Task。因此筛选第二项仍显示序号 2，隐藏第一项后后续序号也不会重排。未指定 Session 的旧平铺接口保留原有默认倒序及字段兼容，`session_order` 为 null。

分组接口不改变执行或日志所有权。`anchor_task_id` 是当前筛选范围内最早的可见任务，作为会话标题直接进入观察工作台的授权锚点；内层“管理任务”保留独立分页和批量操作。管理列表的删除继续针对选中的已结束主任务及其子任务，不删除原生日志。

## 原生 Session 轨迹（2026-11-03）

`GET /api/tasks/{task_id}/session-history` 先按 Task 校验本人或管理员权限，再派生固定的 owner、Conversation、存储根和 Session ID。客户端不能指定任意存储根。旧 Task 的空 Session 使用自己的独立旧日志，不与同名原生 Session 或其他旧 Task 合并。

响应 `session_id/legacy/conversation_id` 标识物理日志；`tasks` 给出同一绑定的全部 Task 的 `id/ordinal/prompt/status/start_seq/end_seq/parent_id/root_id/created_at/finished_at/management_hidden`。ordinal 在原始顺序上计算。管理隐藏记录保留身份和范围占位，`management_hidden=true`、`prompt=""`，避免清空管理列表后使原有执行历史失去定位路径。管理列表和统计仍排除隐藏记录，后续序号保留缺口；完整 Session 的历史内容仍保留。

`events` 保留原生 `seq/type/time/data`，增加可空 `task_id` 与 `ownership`：`task` 表示唯一匹配 Task 的 `[start_seq,end_seq)`；`inherited` 是官方 fork 继承前缀；`maintenance` 是范围间的原生维护事件；无法安全归属则 `unmapped`。Task 可以覆盖零个或多个原生 Turn。Turn 以其 start 身份建立归属；恢复关闭旧 Turn 的 end 可能落在维护间隙，不能因此把它当成下一次请求。

游标 `after` 默认 -1，`limit` 为 1–500。`next_after`、`has_more` 在公开过滤之前按物理日志推进，因此纯私有事件页也必须继续读取。Task 范围元数据在日志物理切片之后读取，避免写入器封口并启动下个 Task 时使用过时的开放区间。未开始的 Task 可以出现在元数据中，但不伪造 Turn。

公开事件沿用白名单；用户问题回答 `user-question-reply` 属于可见的人工输入，不是新的用户请求 Task。系统提示词、请求头、provider 诊断和未知事件仍不公开。`turn/end.reason.kind` 区分完成、错误、中断、停止、受阻、输出上限和分支截断；`step/end` 只表示步骤结束，不能推导执行成功。

前端默认以用户请求为导航，从同一物理 Session 的真实事件投影执行轨迹，之前的上下文按需展开；协作子任务进入自己的 Session 并可返回。长历史应根据选中 Task 的边界定位，不能要求用户从最老记录反复翻页才能看到最近请求。Task 级 `/history` 和 SSE 的原有范围与游标语义保持不变。

## 图：Agent 节点与调用关系边

响应 `{ "nodes": [...], "edges": [...], "calls": [...] }`。同一 Agent 只显示一个节点，多次调用聚合；调用记录仍独立保留。

**聚合范围**：默认仅当前对话，root_id 指定后仅该轮根任务；不是账号全局统计。节点计数包括用户直接启动的根调用，边计数仅包括由父任务创建的子调用。

### nodes：Agent

| 字段 | 语义 |
| --- | --- |
| id | 稳定且带命名空间的图节点 ID，前端作为不透明标识使用 |
| agent_id | 普通 Agent 定义 ID；内置助手为 null |
| name | 所选范围中最新调用的冻结名称；各次历史名称仍在 calls 中 |
| version_ids | 此范围出现的版本 ID 去重列表 |
| task_ids | 该 Agent 的所有调用 ID，可逐个打开详情 |
| call_count / active_count | 总调用数 / queued、running、waiting 的调用数 |
| status_counts / activity_counts | 各状态的调用数，缺失键按0处理 |

按 Agent 定义 ID 聚合，不按名称或版本聚合；草稿 `draft:<id>` 与发布版本属于同一 Agent。内置助手固定为 `builtin:assistant`，创建助手为 `builtin:builder`；无法识别身份的历史记录用 `unknown:<task_id>`，避免误合并。普通节点 ID 为 `agent:<definition_id>`。

一个 Agent 可以同时有完成、失败和运行中的调用，因此不提供含糊的单一节点 status；前端使用计数决定展示。

### edges：Agent → Agent 调用关系

```json
{
  "id": "call:[\"builtin:assistant\",\"agent:translator\"]",
  "source": "builtin:assistant",
  "target": "agent:translator",
  "kind": "call",
  "task_ids": ["child-task-1", "child-task-2"],
  "call_count": 2,
  "active_count": 1,
  "status_counts": {"completed": 1, "running": 1}
}
```

相同 source、target 聚合为一条有向边，反向调用单独成边，Agent 调用自身保留自环。source/target 始终引用 nodes.id。边的 task_ids 是被调用任务 ID；在 calls 中按 ID 找到 parent_id，即可识别每次调用的父任务。点击边可列出每次调用，再打开 `/api/tasks/{task_id}`，其历史和实时流接口不变。

计数代表实际创建的任务调用，不把同一任务的恢复或重复工具请求计为新调用。调用完成后边仍保留。等待依赖**不再画成另一类边**，它仍通过任务详情 waiting_for 和 calls.activity 表达。

### calls：独立调用摘要

按 created_at、task ID 排序，节点及边的 task_ids 引用这里的 id。无需额外请求就能列出每次调用的目标、状态、版本和父任务；完整消息、文件和日志按需读取详情。

每次调用（calls 元素）的字段：

| 字段 | 语义 |
| --- | --- |
| id / root_id / parent_id | 本次调用 / 根调用 / 创建它的父调用；根调用 parent_id 为 null |
| conversation_id | 对话归属 |
| agent_id / version_id | 智能体与冻结版本；内置助手可为 null |
| name / prompt | 冻结的智能体名称 / 本次任务目标 |
| status | queued、running、waiting、completed、failed、stopped |
| activity | 下述面向观测的状态，不替代 status |
| worker_attached | 当前 API 进程是否持有实时消息投影，不是进程健康保证 |
| created_at | ISO 时间字符串；不是实际执行开始时间 |
| error | 平台的失败摘要，可为 null |
| sandbox_requested | 是否请求过执行环境，不表示容器当前仍在运行 |
| revision | 已有任务检查点版本；不是完整变化计数或缓存依据 |

activity：存在待答问题为 `waiting_user`，存在等待依赖为 `waiting_dependency`，有实时投影为 `executing`，其他活动且非 queued 为 `resuming_or_transitioning`，否则等于 status。

图 SSE 的 `graph` 事件每次发送完整替换快照（包含 nodes、edges、calls），约每秒检查，只有内容变化才发送。第一次必发；任务结束后连接继续保留以观察下一轮。断线重新连接即可获得最新图，不需要图游标。`unauthorized` 后重新登录。

浏览器仅在调用图含有活动任务时保持图 SSE 订阅。全部任务结束后立即关闭该订阅，空闲期间每 3 秒通过图 GET 检查新请求；发现其他窗口发起的活动任务后重新订阅。这样保留跨窗口更新能力，避免已完成对话长期占用 HTTP/1 连接，阻塞历史读取和 Mermaid 图表资源加载。离页时同时取消订阅、待处理读取和空闲检查。

## 任务详情

返回 calls 中调用摘要的全部字段，另含：

- `messages` 展示当前任务的公开步骤，保留独立的工具调用与回执。活跃任务可包含流式预览，刷新时整体替换。对话页面使用[聊天快照](../development/task-runtime-v2.md#聊天同步与断线恢复)，工具结果内联在对应的调用中。
- `questions`：现有 DSH 提问批次，使用原 answers 接口作答。
- `waiting_for`：当前依赖任务 ID。
- `artifacts`：`{id,name,size,path}`；path 为已有文件接口支持的 `@artifacts/<id>/<name>`，不是宿主机文件路径。

点击 Agent 节点或调用边后，先通过 task_ids 和 calls 列出调用，再选择一次调用 GET 详情并订阅该 task 的 events。无需对所有调用同时建立日志流，调用图流已提供聚合状态和调用摘要。

## 历史分页与事件格式

`after` 为排他的官方事件序号，初始 -1。`limit` 为扫描的原始事件数（1–500，默认100）。

```json
{
  "events": [{
    "id": "task-id:12",
    "task_id": "task-id",
    "seq": 12,
    "time": 1793050000000,
    "type": "tool/call",
    "data": {"turn": 1, "step": 2, "callId": "call-1", "name": "start_agent_task", "arguments": "{}"}
  }],
  "next_after": 15,
  "has_more": true,
  "log_available": true
}
```

`time` 为 Unix 毫秒。游标属于单个任务，不可跨任务使用。**必须使用 next_after，而非最后一个可见事件的 seq**：内部事件被过滤后，空 events 也可能推进游标。has_more=true 时继续读取；false 仅表示这次读取已追上，并不表示任务结束。log_available=false 通常表示尚未生成日志，不代表任务失败。

公开事件及用途：

- `turn/start`、`turn/end`：轮次及结束原因；reason 只公开 kind。
- `step/start`、`step/end`：步骤区间，按 `(task_id,turn,step)` 关联。
- `tool/call`、`tool/result`：参数及输出；用 callId 与 result.message.source.callId 关联，检查 message.isError。中断后没有结果不能当作成功。
- `assistant/message`：最终消息、可选 usage、可选 interrupted；不重复返回原始逐 token stream。
- `assistant/attempt`：记录未形成最终消息的尝试边界，不暴露 provider 原始诊断。
- `llm/retry`、`llm/retry-started`：retryId、次数和可选延迟，用于呈现模型请求重试，不等于整个任务恢复次数。
- `user/message`：仅用户来源的消息，排除平台内部继续执行上下文。

屏蔽 system/developer prompt、request/header、工具内部 meta、provider failure 原始诊断及未知事件。工具参数和结果仍属于用户内容，可能包含用户主动交给模型的信息；前端不要将其未经转义作为 HTML 渲染。

## 任务 SSE 与断线恢复

发送 `Last-Event-ID: <task_id>:<seq>` 可覆盖 query after；错误格式或其他任务的 ID 返回422。

```text
event: snapshot
data: { ...TaskDetail }

event: history
id: task-id:15
data: { ...EventPage }

event: done
data: {"after":15}
```

- snapshot 无持久事件 ID，只表示最新可替换详情。首次必发，之后变化才发。
- history 是一页真实日志；记录其 id/next_after，按 task_id+seq 去重，重连时续读。
- done 表示任务已结束、当前 worker 投影已释放且本次日志已读完；客户端关闭连接。
- unavailable 表示读取失败，保留游标并退避重连；unauthorized 表示重新登录。不要清空已展示历史。
- 服务重启导致网络断开时，重连会先返回最新快照，再从已有日志游标继续；不要把断线本身渲染为任务失败。
- 仅历史事件可持久续读，过去每秒的状态快照并未另行存档。

## 性能与接入建议

首版状态推送为约1秒轮询；选中任务的日志通过只读 Node 进程调用官方 SDK，最多4个并发读取、单次15秒超时。无额外数据库或服务。日志分页限制返回事件数量，但官方 JSONL 校验仍可能扫描较大日志；大量同时订阅或超长日志尚未做负载验收。优先只订阅当前可见节点，页面退出时取消 fetch。

建议先做调用图＋节点详情，再用 turn/step/tool 事件做执行时间线。需要更多精确模型耗时、费用、历史等待跨度时再扩展契约，不应从 UI 组件样例数据推断后端事实。

## 验证与代码位置

- `apps/server/tests/test_observation.py`：跨用户保护、图边、游标校验、真实官方日志分页、全新读取实例回放、SSE 续读。
- `apps/runtime/observe-session.mjs`：官方只读持久化适配。
- `apps/server/src/orchmesh/platform/observation.py`：授权、公开字段、图和 SSE。
- `/openapi.json`：类型化的节点、边、详情、事件分页；SSE 事件名和语义以本文为准。

### 本次验收（2026-10-27）

后端确定性测试覆盖5个新增观测场景，包含真实 DSH persistence 写入及独立 Node 读取进程。未闭合 turn 的读取不会虚构中断事件，读取前后日志字节不变。

另使用已配置管理员账号，通过新应用的 ASGI HTTP 接口读取此前真实模型重启验收任务：当时任务图2节点、1条委派边（此后已改为本文的 Agent 聚合语义）；根任务读取到13条公开事件，扫描至官方 seq=23，子任务历史同样可读。没有执行新模型任务，没有终止或重启现有服务。因此本次证据是官方持久日志跨读进程回放及接口验收，不是又一次模型执行/整机故障注入。已启动的非热重载服务需重启后才会加载新路由。

### Agent 聚合契约更新

调用图现按 Agent 聚合，根/子任务详情及日志接口不变。测试覆盖同一 Agent 多次调用、跨版本与草稿聚合、正反向调用、自调用、计数与逐次详情访问、root_id 范围过滤。前端不应再将 graph.nodes.id 传给 `/tasks/`；应传 task_ids 或 calls.id。

### 异步委派观测（2026-10-27）

start_agent_task 返回即产生真实调用树节点和聚合关系；父级继续工作时不显示等待协作者。wait_for_tasks 建立显式依赖后，活动依赖才进入 waiting_dependency 观测；历史终态等待边不影响当前状态。节点和事件 API 不变。

甘特图分别保留 start_agent_task 的短受理跨度、父级独立工具跨度及 wait_for_tasks 的收集跨度。两种工具的结果详情可按 task_id 跳转各协作调用；批量结果展示每个目标入口，复用现有详情、树祖先展开和订阅生命周期。当前甘特图仍是所选调用的真实日志，不将子任务事件混入父级工具时间轴。

### 状态与结果分离（2026-10-27）

wait_for_tasks 支持 mode=any/all（默认all），仅返回 `{mode,tasks:[{task_id,agent_id,name,status}]}`。any返回时可同时包含终态和运行中任务；它不是“下一个未读事件”，传入已终态任务会立即满足条件。list_agent_tasks返回同样的状态条目，不附带任务正文、历史、摘要或成果。

get_task_result 是唯一的新显式成果读取工具：未完成返回身份状态，终态返回最终输出；不阻塞，不回传完整历史。不提供阻塞式委派工具。没有自动消息注入或主Agent主动通知唤醒功能，状态通过查询/等待工具获知。

甘特图详情标识“等待任意一个完成”“等待全部完成”“按需读取最终结果”，各状态和结果工具的任务引用均可跳转原调用详情。等待结束清理活动依赖，不让any中未完成的其他任务继续把主Agent标为等待；完整审计仍由官方tool/call、tool/result日志保留。

### 全链路甘特图生命周期（2026-10-27）

TaskNode/TaskDetail新增可空finished_at。新任务完成、失败、停止时在同一状态事务写入UTC结束时间，重复终态发布保留原时间。起点使用created_at，故生命周期包含排队、执行和等待。旧记录不回填推测值；缺失结束时间明确标为“结束时间未记录”。迁移ab04e1f29117仅新增可空列。

桌面协作默认全链路甘特图。默认只展示所有Agent生命周期，按父子顺序缩进；Agent行展开只展示其工具与重试事件，不隐藏后代Agent。工具与等待来自原DSH日志，经原Trace事件适配器配对，所有条目统一绝对时间轴。未持久记录的等待细分不推算为新的span；生命周期与工具之间的间隙保留。

复用原graph SSE、授权history分页、TraceWaterfall、AnimatedDisclosure和调用详情。仅展开调用读取日志，浏览器最多3个并发请求，每页200条；积压分页读完后活动任务约1.5秒补读，终态读完停止。折叠/范围切换/离页取消请求，恢复展开保留游标和已读记录。图连接中断停止时间外推与执行动画。概览工具计数仅为当前显示记录，不冒充整个协作的工具总数。
