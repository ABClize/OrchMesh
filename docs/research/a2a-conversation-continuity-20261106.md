# A2A 对话连续性与协作者续用

> 方向更新（2026-11-06）：用户随后明确“子智能体应该是无状态的”。本文的协议与源码核查保留；长期协作者绑定建议已撤回，未实施。当前设计见[主对话持续，子智能体按次委派](../design/conversation-continuity.md)。

核查日期：2026-11-06。范围：官方规范、官方 Python SDK 锁定源码与 OrchMesh 的 A2A 接线。目标是同一主对话在后续请求、隔天重开和执行容器回收后仍可继续，并能续用协作者的历史与工作文件。本报告没有修改运行配置、数据库或执行逻辑，没有进行真实模型、重启或浏览器验收。

## 结论

**A2A 已能表达“一段持续对话中的多项工作”，不需要把整段对话做成永不结束的 Task。** `contextId` 关联会话，`taskId` 标识一项有生命周期的工作；同任务补充输入与已完成任务后的新请求是两条不同路径。A2A 不承诺永久保存模型历史或工作目录，这部分仍归执行框架及平台存储。[规范 §3.4](https://a2a-protocol.org/latest/specification/#34-multi-turn-interactions)、[任务生命周期](https://a2a-protocol.org/latest/topics/life-of-a-task/#task-immutability)

**当前 OrchMesh 的协作入口只实现了新委派及其结果查询，没有把协议的跨任务 context 连续性接到长期协作者 Session。** 新委派未发送既有 `contextId`，SDK 因而生成新值；服务端只是将该值写入本次业务 Task。单独加上 `contextId` 字段也不够：必须有受授权的 context、协作者 Session、持久文件绑定关系，后续任务才能真正加载同一份状态。源码证据见下文。

## 版本与证据边界

| 对象 | 本次核实 | 含义 |
| --- | --- | --- |
| OrchMesh 依赖声明及锁文件 | `a2a-sdk[http-server,postgresql]==1.2.3` | [pyproject.toml](../../apps/server/pyproject.toml#L6)、[uv.lock](../../apps/server/uv.lock#L10-L27) |
| 实际安装包 | `apps/server/.venv` 中 `importlib.metadata.version("a2a-sdk") == "1.2.3"` | 已查安装版本，不仅查看依赖声明 |
| 对应官方源码 | `v1.2.3`，commit `44b2f761a99123370237afe6c828f4cd2a50c402` | [官方发布](https://github.com/a2aproject/a2a-python/releases/tag/v1.2.3) |
| 官方当前 SDK release | `v1.3.0`，2026-10-27 | [发布页](https://github.com/a2aproject/a2a-python/releases/tag/v1.3.0)；不是本机已安装版本 |
| 官方当前协议 release | `v1.0.1` | [协议发布页](https://github.com/a2aproject/A2A/releases/tag/v1.0.1)；SDK 版本与协议版本分开 |

本次读取官网 `latest` 规范，并以协议 `v1.0.1` 的 [specification.md](https://github.com/a2aproject/A2A/blob/v1.0.1/docs/specification.md#L580-L640) 固定多轮交互语义。SDK 的 `context.py`、`active_task.py`、`simple_request_context_builder.py`、`default_request_handler_v2.py`、`cluster/database_task_store.py` 已与官方 `v1.2.3` 原始文件做逐字节比对，全部相同。以下 SDK 结论来自这些实际安装源码；不把 `main` 或 1.3.0 的行为套给 1.2.3。

## 协议事实：会话可以继续，终态任务保持终态

| 情形 | 下一条消息如何表达 | 正确语义 |
| --- | --- | --- |
| 首次联系目标 Agent | 不指定 `taskId`；使用服务端返回的 `contextId` | 建立上下文；服务端可返回 Task 或直接 Message |
| 任务等待补充信息 `input-required` | 原 `taskId` + 原 `contextId` | 继续同一项未结束工作 |
| 任务已 `completed/canceled/rejected/failed`，需要修改结果或做下一项工作 | 原 `contextId`，不把终态任务 ID 放入 `taskId`；需要时用 `referenceTaskIds` 引用它 | 创建新 Task 或得到独立 Message，不重启旧 Task |
| 同一会话中的独立并行请求 | 相同 `contextId`，不同新 Task | 会话分组不强制串行；执行并发策略另定 |

依据：[规范 §3.4.1–3.4.3](https://a2a-protocol.org/latest/specification/#341-context-identifier-semantics)、[Task Refinements](https://a2a-protocol.org/latest/topics/life-of-a-task/#task-refinements)、[Task Immutability](https://a2a-protocol.org/latest/topics/life-of-a-task/#task-immutability)、[Parallel Follow-ups](https://a2a-protocol.org/latest/topics/life-of-a-task/#parallel-follow-ups)。

`taskId` 必须指向已有任务，不能由客户端拿它创建新任务；两个 ID 同时提供时必须匹配。规范要求仅传 `taskId` 时由服务端推断 context，但本机 SDK 的兼容性注意事项见后文。服务端可拒绝不接受的客户端 context，因此对外部 Agent 应保存其返回的 opaque context；不能假设不同服务的相同字符串代表同一会话。[规范 §3.4](https://a2a-protocol.org/latest/specification/#34-multi-turn-interactions)

`input-required/auth-required` 是 interrupted 状态，区别于四种终态。是否接受正在运行任务的额外消息，由 Agent 能力与实现决定；协议允许追加消息，不等于任意 Agent 都支持抢占或即时插入当前模型调用。[规范 §3.3.3](https://a2a-protocol.org/latest/specification/#333-asynchronous-processing)、[TaskState](https://a2a-protocol.org/latest/specification/#413-taskstate)

## 协议没有承诺什么

1. **不承诺永久记忆。** 规范对使用 context 保留内部状态、聊天历史或 LLM 上下文采用 `MAY`，并明确允许 context 过期与清理。协议标识相同不意味着下一次一定获得全部历史。[§3.4.1](https://a2a-protocol.org/latest/specification/#341-context-identifier-semantics)
2. **协议 Task.history 不等于完整模型 Session。** 服务端决定保存哪些消息；任务创建前的消息、临时状态消息可能不在 history 中，未作额外约定时客户端不能依赖完整保留。[§3.7 Messages and Artifacts](https://a2a-protocol.org/latest/specification/#37-messages-and-artifacts)
3. **不管理工作目录和容器。** `Part` 表达文本、原始文件字节、URL 或结构化数据；`Artifact` 表达输出。由此不能推出容器 `/workspace`、依赖缓存、可写目录或其保留期限。文件可达性、授权、版本和恢复材料仍需平台约定。[Part / Artifact](https://a2a-protocol.org/latest/specification/#416-part)
4. **不自动建立协作者父子图或文件版本图。** `referenceTaskIds` 提供关联线索；官方任务文档把成果修改链的跟踪放在客户端侧，并指出这不属于协议定义。[Tracking Artifact Mutation](https://a2a-protocol.org/latest/topics/life-of-a-task/#tracking-artifact-mutation)

因此，“隔天继续、容器已删仍能接着改文件”应成为 OrchMesh 的产品保存契约，并有独立验收；不能只以 A2A 协议兼容作为证明。

## 锁定 SDK 1.2.3 实际提供的能力

| 已核查源码事实 | 对连续性的影响 |
| --- | --- |
| `DefaultRequestHandler` 导出指向 `DefaultRequestHandlerV2` | 应核查 V2 路径，不能只读旧 handler。[导出](https://github.com/a2aproject/a2a-python/blob/v1.2.3/src/a2a/server/request_handlers/__init__.py#L46) |
| 缺少 ID 时，`RequestContext` 默认使用 UUID generator；只传 context 而不传 task 会生成新 task ID | 可表达同 context 新工作；它本身不查询或合并历史。[context.py](https://github.com/a2aproject/a2a-python/blob/v1.2.3/src/a2a/server/agent_execution/context.py#L53-L80)、[ID 生成](https://github.com/a2aproject/a2a-python/blob/v1.2.3/src/a2a/server/agent_execution/context.py#L167-L192) |
| V2 对已有 task 的 context 不匹配进行拒绝；具体执行前读取当前 Task，放入 `request_context.current_task`，再调用应用的 `AgentExecutor.execute` | 可以把当前协议任务交还给执行器；执行器负责恢复其内部 Agent 状态。[handler](https://github.com/a2aproject/a2a-python/blob/v1.2.3/src/a2a/server/request_handlers/default_request_handler_v2.py#L331-L392)、[producer](https://github.com/a2aproject/a2a-python/blob/v1.2.3/src/a2a/server/agent_execution/active_task.py#L590-L649) |
| ActiveTask 在加载终态任务时抛出 `UnsupportedOperationError` | 不能把已完成 Task 当长期对话实体反复唤醒。[终态保护](https://github.com/a2aproject/a2a-python/blob/v1.2.3/src/a2a/server/agent_execution/active_task.py#L520-L564) |
| V2 默认 `SimpleRequestContextBuilder(should_populate_referred_tasks=False, task_store=None)`；可选 builder 仅按 `reference_task_ids` 读取被引用 Task | 不自动列出同 context 的全部任务，也不自动把这些任务送入 LLM；即使启用 related_tasks，应用仍需消费。[默认配置](https://github.com/a2aproject/a2a-python/blob/v1.2.3/src/a2a/server/request_handlers/default_request_handler_v2.py#L163-L169)、[builder](https://github.com/a2aproject/a2a-python/blob/v1.2.3/src/a2a/server/agent_execution/simple_request_context_builder.py#L61-L85) |
| `VersionedDatabaseTaskStore.save` 提供版本 CAS，Task 与给定协议事件可同事务保存；ActiveTaskRegistry 仍持有内存中的 ActiveTask | 协议快照/事件持久化与模型执行恢复是两项能力；前者不恢复 DSH 的日志、进程或工具工作目录。[store](https://github.com/a2aproject/a2a-python/blob/v1.2.3/src/a2a/server/cluster/database_task_store.py#L152-L167)、[registry](https://github.com/a2aproject/a2a-python/blob/v1.2.3/src/a2a/server/agent_execution/active_task_registry.py#L29-L43) |

**SDK 兼容性注意事项（源码风险，未做端到端复现）：** 1.2.3 的 V2 `_setup_active_task` 在仅传 `taskId` 时读取了旧 Task，却仍将 `context_id=None, task=None` 传给 builder；默认 RequestContext 因而生成新 context ID。该链路没有实现规范所要求的 task→context 推断。平台续接应显式发送已保存且匹配的两个 ID，并以独立集成用例验证；不能仅根据规范断言此 SDK 路径可用。[V2 L340–367](https://github.com/a2aproject/a2a-python/blob/v1.2.3/src/a2a/server/request_handlers/default_request_handler_v2.py#L340-L367)、[context L180–192](https://github.com/a2aproject/a2a-python/blob/v1.2.3/src/a2a/server/agent_execution/context.py#L180-L192)

当前 1.3.0 发布说明增加了 parked interrupted task 的可配置释放超时。这是 SDK 活动对象的生命周期能力，不能解释为已经替平台实现长期模型记忆或工作目录保存；本轮没有升级依赖。[1.3.0 release](https://github.com/a2aproject/a2a-python/releases/tag/v1.3.0)

## 当前 OrchMesh 接线事实

- [`Protocol.start`](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/server/src/orchmesh/platform/protocol.py#L395-L446) 以 `a2a:{parent.root_id}:{work_key}` 去重；新请求仅传 `message_id`、`role`、`parts`，没有 `context_id`、`task_id` 或 `reference_task_ids`。结合上面 SDK 的生成路径，每项新委派会得到新的 A2A context。
- [`Executor.execute`](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/server/src/orchmesh/platform/protocol.py#L90-L128) 将 `context.task_id/context.context_id` 传给 `engine.admit`。该入口没有按 A2A context 查找既有协作者 Session，也没有把 `current_task/related_tasks` 用作 DSH 恢复入口。
- [`statuses/read_result`](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/server/src/orchmesh/platform/protocol.py#L307-L373) 与 [`attach_waits`](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/server/src/orchmesh/platform/protocol.py#L261-L275) 限定同 owner、同 root。因此同一 Conversation 的下一项主 Task 不能直接读取或等待上一 root 的协作者；续用设计需要按会话级协作者身份重新定义授权范围，同时保留隔离与等待环校验。
- [`Protocol.result`](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/server/src/orchmesh/platform/protocol.py#L490-L514) 经官方 A2A GetTask 取回成果后，只返回 artifact parts 的文本列表；该返回值没有工作区绑定或文件成果引用契约。协议允许更多类型，不代表当前适配已经提供它们。
- 已使用官方 [`VersionedDatabaseTaskStore` 与 `DatabaseTaskEventStream`](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/server/src/orchmesh/platform/protocol.py#L60-L65)。保留这层存储，与现有 [DSH/DBOS 状态归属](../architecture/agent-platform-v1.md#状态归属) 一致；无需另造 TaskStore 或执行循环。

以上是源码接线证据，不是已经证明历史、文件都丢失；持久文件可能仍存在。要区分“数据仍在磁盘”“平台能找到它”“下次协作者真正加载了它”三个验收层次。

## 面向目标的建议（提案，尚未实现）

1. **保持主 Conversation 长期稳定。** 每次新请求可创建新业务 Task/DBOS workflow；同一主会话的原生 DSH Session 延续。任务完成仍如实完成，不为续聊把终态改成永久 working。
2. **让协作者也有会话级运行身份。** 保存 owner + 主 Conversation + 协作者实例到目标 endpoint/Agent、A2A context、DSH Session、持久工作文件绑定的关系。相同 Agent 的两个独立角色不应被无条件合并。具体执行 Task 继续冻结发布版本；升级后的兼容/分支策略需显式定义。
3. **明确两种续接操作。** 尚在 input-required 的原任务用原 task/context 继续；已终态协作者接受后续工作时，在原 context 下新建 Task、按需要引用旧 Task，并由业务绑定恢复同一协作者 Session。并发写同一个 Session/可写目录时沿用单写入者规则。
4. **让容器回收只影响执行资源。** Session 日志、必要工作文件和成果应有独立持久归属，重建容器后重新绑定或恢复；Scratch 与系统层可以回收。允许清理历史执行 Task 时，应先确认仍保留后续续接所需的映射、原生日志、文件引用和授权记录。
5. **补可观测的连续性验收。** 同一主对话：完成一项委派 → 回收其容器/服务重启 → 第二天新请求 → 找到同协作者 → 继续修改此前文件。检查新旧 task ID 不同、context/协作者 Session 连续、实际读到旧历史及工作文件、旧成果可下载；另测 input-required 原任务续接、错误 context 拒绝、不同用户/不同对话隔离、同一 Session 并发写入保护。

这组建议复用 A2A 的会话分组与任务生命周期，复用 DSH 的原生 Session，复用 DBOS 的受理与恢复。新增的是平台对“这一段对话及其协作者状态应保存多久、怎样重新找到”的明确业务归属。
