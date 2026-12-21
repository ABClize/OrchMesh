# Harness 能否直接接管整套运行时

2026-12-21 · [OrchMesh b1f4b5f](https://github.com/ABClize/OrchMesh/tree/b1f4b5f2c13c865261e9ebaed457e81fde42eecf) · [Pydantic AI 2.83.0 / Harness 0.83.0](https://github.com/pydantic/pydantic-ai/tree/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7) · [DBOS 3.9.0](https://github.com/dbos-inc/dbos-transact-py/tree/685f5122431859a7440c8b77645224522d55deb8) · [复现实验](../../.scratch/task-data-model/runtime_harness.py)

**保留一个 Pydantic AI Agent，在启动时装好 Harness 能力和 DBOSDurability。每轮只换获准的数据、模型路由和工具目录。** 可以删掉占位模型。Harness 继续保存已发布的会话历史，平台决定何时提交。实测助手第一轮只询问城市时，Harness 的步骤记录已经显示运行完成，默认却找不到一条可恢复的快照。

前面已验证[长等待与本轮超时为何要隔开](task-workflow-agent-run-20261221.md)、[后台委派与共享工作的限制](harness-task-evidence-20261221.md)、[动态工具的恢复行为](tool-effects-pydantic-20261221.md)。这次从更高一层试起，先看成套 Agent 到底装了什么，再用现有组装函数做删减和失败对照。

## 官方成套 Agent 提供了什么

[Harness 总览](https://pydantic.dev/docs/ai/harness/)把整套助手也做成了能力组合。[CombinedCapability][combine] 没有独立的执行循环。普通组合的子能力会归入同一个 Agent，只有配置延迟加载时才按组启用。

| 入口 | 实际行为 | 取舍 |
| --- | --- | --- |
| [Coder](https://pydantic.dev/docs/ai/harness/coder/) | [组装代码][coder]装入文件、命令、编码指令，默认还带仓库上下文、委派与清理旧结果。[命令行实例][coder-agent]在 POSIX 上绑定当前工作目录 | 可为专门的编程助手挑选组件。直接用于所有助手会把执行工具带给只应读文字的任务 |
| [Researcher](https://pydantic.dev/docs/ai/harness/researcher/) | [构造器][research]自带检索与网页抓取、研究指令和结果大小控制。默认有研究子助手，传 `sub_agents=[]` 可以去掉它。[实例][research-agent]仍是普通 Agent | 可参考其能力组合。检索服务、委派范围和临时文件的位置要服从任务授权 |
| [DBOSDurability](https://pydantic.dev/docs/ai/harness/dbos/) | [Harness 直接导出原类][dbos]，[实测对象相同](../../.scratch/task-data-model/runtime_harness.py#L160-L162)。[工作流外运行时不启用持久执行][durable] | 新代码可统一从 `pydantic_ai_harness.dbos` 导入。保留 [DBOS 启动前构造 Agent](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/durable.py#L293-L319)，无需再套已弃用的 `DBOSAgent` |
| [SqliteSessionStore][local-session] 与实验性 [ACP SessionStore][acp] | 一个管理本地 SQLite 会话。另一个服务于编辑器协议，保存已提交的消息和两种客户端回放记录，[写失败只记日志][acp-write] | 与发布失败时必须阻止任务成功的约定不相容。服务端直接使用 PostgreSQL 会话存储 |

[锁定环境](../../apps/server/pyproject.toml#L21-L25)启用的是 Harness 的 BoxLite 依赖。另做导入检查时，`Coder` 缺 `json-repair`，构造 `Researcher()` 缺 `duckduckgo` 可选依赖。上表对两种内置助手的判断依据是源码。实验运行的是当前 Agent 及按相同方式组合能力的候选版本，没有安装额外依赖。

[工具对照](runtime-architecture-tools-20261221.md)给出了更短的本地接口。可以删除手写参数字典和两层按名称分派，用有类型的函数注册工具。留在平台的部分包括[委派、领取、授权与等待目标检查](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/tools.py#L431-L466)，以及[写入偏好或草稿时的同事务回执](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/tools.py#L490-L502)。启动时可在[同一个注册函数](runtime-architecture-dbos-20261221.md)内把服务交给这些回调，连接和客户端留在进程中。

## 先删掉占位模型

[当前构造器](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L250-L285)创建一个一调用就抛错的 `FunctionModel`，然后[每次运行](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L326-L336)用 `orchmesh:<key>` 覆盖它。有一个更短的接法。

1. 构造时把 `model` 设为固定的逻辑名称 `orchmesh:task`，保留 `ResolveModelId`。只有解析器而完全省略模型会被 DBOS 拒绝。它还接受能主动提供模型的能力，例如 `SelectModel`，这里没有按模型步骤切换的需要。[模型注册源码][bind]和[构造检查][init]均允许保留字符串。
2. [解析器](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L156-L164)只接受这个逻辑名称。从 `ctx.deps.model` 取冻结路由并比较当前配置，再创建真实的模型客户端。删除 `run(model=...)` 参数。[Agent 按本次依赖解析][resolve]，[持久步骤按相同依赖重建][resolve-step]。这个别名只用于分派。涉及计费、审计和展示时，应使用真实模型身份。
3. 运行参数继续直接传 `instructions`、`deps`、`timeout` 和 `usage_limits`。在启动期注册动态工具集，实际目录取自本轮快照。[逐轮添加能力的检查][runtime]会拒绝需要预先注册步骤的组件。复测临时加入 `StepPersistence` 和 `Capability(instructions=...)` 均在模型前失败，只实现 `get_instructions` 的能力可用。后者与[上轮空工具集实验](assistant-capabilities-pydantic-20261221.md#为什么不在每次-run-时临时拼装)一致。也无需为此额外持久化一份 [AgentSpec](agent-publication-spec-20261221.md)。

[对照程序](../../.scratch/task-data-model/runtime_harness.py#L127-L180)复用 `agent.build()` 的工具集、流式处理和请求检查，在内存中替换装配参数并调整运行时传参。原版与候选版同时调用，原版返回 `model-red`，同一个候选 Agent 的两个工作流分别返回 `model-red` 和 `model-blue`。模型替身同时检查了各自的工具名和指令，[返回消息也保留实际模型名](../../.scratch/task-data-model/runtime_harness.py#L219-L251)。

**重放时仍会检查当前模型配置。** 对已记录提问的工作流用 [DBOS fork](https://github.com/dbos-inc/dbos-transact-py/blob/685f5122431859a7440c8b77645224522d55deb8/dbos/_dbos.py#L3767-L3801) [重放同一段前缀](../../.scratch/task-data-model/runtime_harness.py#L292-L305)。配置不变时重新得到提问，替换本机配置后快照校验阻止继续。两次各新增 0 次模型请求。原因是工作流仍需先解析路由才能走到模型步骤。若要求配置变更后也能继续旧任务，需提供仍获准使用的原路由版本。不能靠删除校验解决。

## 为什么自动保存仍然不够

[ConversationStore 手册](https://pydantic.dev/docs/ai/harness/conversation-store/)明确要求应用加载、运行、保存。可以自动随运行写入的是 [StepPersistence](https://pydantic.dev/docs/ai/harness/step-persistence/)，它记录运行事件、工具执行情况和消息快照。固定流式提问、动态工具集和临时 PostgreSQL，仅改变步骤日志配置，得到以下结果。

| 首轮只产生一个待答工具调用 | 此工作流的 DBOS 步骤数 | 步骤快照 | 默认 `continue_run` |
| --- | ---: | --- | --- |
| 仅由 DBOSDurability 记录持久步骤 | 6 | 未启用 | 不适用 |
| 加 StepPersistence | 14 | 0 条，最后一个事件是 `run_completed` | 抛 `LookupError` |
| 再设 `capture_frontier=True` | 18 | 用户请求是 `complete`，含助手提问的历史是 `interrupted` | 只返回用户请求 |

[实验和断言](../../.scratch/task-data-model/runtime_harness.py#L292-L334)统计的是这一种调用形态下的步骤记录数，不能据此推算耗时或通用倍率。[默认保存点][snapshot]要求每个工具调用都已配对，[运行结束的补存][after]也做相同检查。开启 `capture_frontier` 后还会保存[请求前的消息][frontier]和工具执行前的响应。[显式读取中断快照][continue]虽能取回两条消息，返回类型仅是消息列表。[正常返回的 Conversation][conversation]另有累计用量、修订号、待答请求及元数据，新消息从哪里开始也有记录。

**建议由 `run_agent_turn` 交出会话与最终文本或错误。** 延迟请求可从 `conversation.deferred_tool_requests` 读取，[待办映射](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L288-L323)只保留平台要识别的问题、等待和待核实操作。续答用原请求的 [build_results][build-results] 校验调用号，平台继续负责[整批收齐及授权](human-interaction-20261221.md)。若有逐步审计的独立需求，可以按需加步骤日志。无需再从该日志发起恢复。

## 把提交放在工作区封存之后

[现行工作流](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/durable.py#L196-L231)先取回运行结果，确认工作区可以保存，再在[发布事务](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/durable.py#L84-L100)核对写权，追加会话并发布待办或结局。如果在 `after_run` 或轮次工作流末尾独立提交会话，其他读取方可能提前看到尚未获准发布的内容。

[事务反证](../../.scratch/task-data-model/runtime_harness.py#L336-L389)用一张 `publication` 表代表业务发布标记，写完标记后故意抛错。两种 Harness 存储与业务表都在同一个临时 PostgreSQL 中。

| 做法 | 外层事务回滚后的可见状态 |
| --- | --- |
| 先用独立连接池 `store.save`，模拟运行完成立即保存 | 业务标记 0 条，提问会话仍有 1 份 |
| [history.store](../../apps/server/src/orchmesh/platform/history.py#L17-L25) 借已进入业务事务的连接，用 [history.save](../../apps/server/src/orchmesh/platform/history.py#L78-L99) 保存增量 | 业务标记和会话均为 0，独立写入的 StepPersistence 快照仍在 |
| 同样借连接，直接对原会话对象 `save` | 数据库回滚，内存里的 `revision` 已前进。直接重用它时抛 `ConversationConflict` |

[PostgresConversationStore][pg]允许共享调用者的事务。[PostgresStepStore][step-pg]按操作取连接。[会话保存源码][save]在写成功时就更新对象，无法预知外层稍后回滚。目前 `history.window` 通过 `replace` 创建增量副本，也就保护了原始结果。[重新提交原始结果后](../../.scratch/task-data-model/runtime_harness.py#L364-L389)，按用户重新加载会话、回答并运行，得到 4 条消息，累计请求数从 1 变 2，待答请求清空。若简化存储代码，应保留新副本或在每次尝试时从不可变输入重新解码。

## 工作区能否也交给 Harness

[BoxLiteSandbox](https://pydantic.dev/docs/ai/harness/boxlite-sandbox/) 能按需创建、重连和销毁微型虚拟机。平台已在 [boxes.py](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/boxes.py#L126-L168) 把核准的实例交给低层 `BoxLiteSandboxBackend(sandbox=box)`，普通文件操作也已调用 [FileSystemToolset](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/workspace_tools.py#L198-L241)。从现有接法再向上移有两个独立限制。

- [引用实验](../../.scratch/task-data-model/runtime_harness.py#L182-L200)用假句柄构造 `orch-probe-1`。低层后端能包装它，直接传给未注册工作区能力的 Agent 的 `run(workspace=...)` 会因[构造期未注册工作区步骤][workspace]被拒。预注册 `BoxLiteSandbox()` 后依然被拒，它[只接受符合自身命名规则的引用][ref]。相同探针验证 `pydantic-ai-` 加 32 位十六进制字符可通过这个名称检查。
- 即使从头设计，改用官方名称，仍需[预占名额并绑定任务写入代次](../../apps/server/src/orchmesh/platform/sandboxes.py#L102-L143)、[恢复获准输入并防止取消与启动交错](../../apps/server/src/orchmesh/platform/sandboxes.py#L191-L230)、[封存与确认退出](../../apps/server/src/orchmesh/platform/sandboxes.py#L273-L330)。[后端把删除责任交给持有引用的调用者][ownership]。若以后大量工具要求 `ctx.workspace`，可在构造时注册[按授权引用重建后端的能力][workspace-provider]，保持获取工作区时无 I/O，在实际操作时核实写权。当前继续复用低层后端更简单。

## 复现与范围

~~~bash
PYTHONPATH=scripts/acceptance:apps/server/src PYDANTIC_AI_NO_BANNER=1 \
  apps/server/.venv/bin/python -B .scratch/task-data-model/runtime_harness.py
~~~

用 `gh api` 核对 `v2.83.0` 的提交及 Git 文件对象。安装目录内 Pydantic AI 的 590 个、Harness 的 532 个 Python 文件均与该提交一致。脚本使用[临时 PostgreSQL 16.10](../../scripts/acceptance/postgres.py#L23-L63)、DBOS 和流式 `FunctionModel`，禁用真实模型请求。运行断言、Ruff 和 Pyright 均通过。仅重放工作流前缀，未强杀服务。工作区仅验证引用和注册，阻断实际开机。没有访问已有数据库、启动完整业务服务或测试浏览器。

[combine]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/capabilities/combined.py#L100-L115
[coder]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/coder/_capability.py#L401-L485
[coder-agent]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/coder/_agent.py#L3-L15
[research]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/researcher/_capability.py#L39-L107
[research-agent]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/researcher/_agent.py#L3-L16
[dbos]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/dbos/__init__.py#L1-L17
[durable]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L114-L124
[local-session]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/step_persistence/conversations.py#L273-L322
[acp]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/experimental/acp/_store.py#L20-L58
[acp-write]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/experimental/acp/_common.py#L345-L354
[bind]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_base.py#L3351-L3391
[init]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/__init__.py#L1414-L1421
[resolve]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/__init__.py#L4378-L4396
[resolve-step]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_base.py#L3536-L3559
[runtime]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_base.py#L1516-L1563
[snapshot]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/step_persistence/_capability.py#L919-L928
[after]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/step_persistence/_capability.py#L601-L627
[frontier]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/step_persistence/_capability.py#L732-L760
[continue]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/step_persistence/_helpers.py#L86-L108
[conversation]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_run_conversation.py#L43-L80
[build-results]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_deferred.py#L112-L150
[pg]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/conversation_store/_postgres.py#L39-L74
[step-pg]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/step_persistence/_postgres.py#L112-L144
[save]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/conversation_store.py#L374-L392
[workspace]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_base.py#L1092-L1107
[ref]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/boxlite_sandbox/_backend.py#L229-L241
[ownership]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/boxlite_sandbox/_backend.py#L398-L408
[workspace-provider]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/capabilities/abstract.py#L1425-L1435
