# 还需要自己的 Task 吗

2026-12-21 · [技术栈审视的第一项](v2-stack-coupling-20261221.md) · [运行架构](../architecture/agent-platform-v2.md) · [Harness 源码附录](harness-task-evidence-20261221.md) · [实验记录与复现](#复现)

**建议保留 Task 这份业务记录。DBOS 负责调度和恢复，Pydantic AI 负责一轮智能体运行，Harness 负责会话存取。** 可删掉独立生成的历史分支编号、重复传递的延迟请求，并统一接口里混用的 `run_id`。现有 V2 已经使用同一条执行路径，无需增加调度器、通用状态机、运行记录表或恢复队列。

决定这个取舍的证据有三条。

- **交付结果。** 模型请求预算耗尽时，实测一条主工作流和两条轮次工作流在 DBOS 都正常结束，用户得到的任务结局是失败。
- **协作关系。** 一次共享委派实验有 4 个任务、3 条创建关系和 4 条委派记录。对应的 4 条 `execute_task` 工作流之间有 0 条 DBOS 父子关系。
- **恢复边界。** 在隔离副本去掉 `run_agent_turn` 的子工作流边界，在第一轮原期限内可以恢复。超过期限的对照组中，外层工作流重放报错，同一问题的答案已提交却无法继续。保留边界时可以完成交付。

本文基线是 [OrchMesh b1f4b5f](https://github.com/ABClize/OrchMesh/tree/b1f4b5f2c13c865261e9ebaed457e81fde42eecf)、[Pydantic AI 2.83.0 与 Harness 0.83.0](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pyproject.toml)、[DBOS 3.9.0](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/pyproject.toml)。下载上游固定提交，与本地安装包的三个 Python 源码目录逐一比对，排除 `__pycache__` 后一致。下文只对上述版本作判断。隔离试验没有修改应用或现有数据库。

## 一件事，三种不同的完成

用户说“做份报价表”。主助手让两个助手查价，两边都需要同一份库存信息。库存助手问用户“发往哪个城市”。用户关掉网页，第二天才回答。中途一个助手被停止，服务器也重启了。

| 对象 | 用一句话说清楚 | 何时完成 |
| --- | --- | --- |
| Task，任务 | 用户或委派者交给某个智能体的一份工作 | 归属、子任务、工作区、结果和文件权限满足结算条件，平台提交唯一结局 |
| Workflow，工作流 | DBOS 可以在中断后接着执行的一段程序 | 这段程序返回、报错或被取消等。有的程序只负责跑一轮，有的还要等人、收尾 |
| Agent Run，智能体运行 | Pydantic AI 处理一批输入，按需要多次请求模型和调用工具 | 返回最终内容、交出未完成的工具请求，或运行异常。正常返回提问时仍没交付任务 |
| Pydantic Conversation，执行历史 | 上次说了什么、用过哪些工具、还缺什么、已用多少预算 | 可以跨轮次读取、追加和分支。它的保存时点由业务事务决定 |

**最容易混淆的时刻是用户还没回答时。** 库存 Task 为 `waiting`。第一轮 Agent Run 已返回提问，轮次工作流为 `SUCCESS`，主工作流仍为 `PENDING`。此时没有模型在等输入，用户可以去做别的事。等全部待办齐了，再开始下一轮。用户之后提出“改成含税价”，才是同一对话里的新主任务。

需求依据是[产品目标与复用范围](../product/agent-platform-discovery.md#L7-L26)、[同根协作](../product/agent-platform-discovery.md#L53-L73)和[现行术语](../../GLOSSARY.md)。早期文档里的 A2A 属于当时的接入选择。现在沿用自主委派、共享与隔离需求，按 V2 的站内调用实现分析。

## 先把两张关系图分开

`R` 为根任务，`A` 先委派库存 `C`，`B` 再复用 `C`。右侧只展开 `C` 的轮次。

```mermaid
flowchart LR
    subgraph product["平台记录谁交给谁"]
        R["R 报价"] --> A["A 采购"]
        R --> B["B 核价"]
        A --> C["C 库存"]
        B -.->|复用，另记领取| C
    end
    subgraph execution["DBOS 记录程序如何执行"]
        E["execute_task(C)"] --> T1["run_agent_turn 第 1 轮"]
        E --> T2["run_agent_turn 第 2 轮"]
        T1 --> P1["Agent Run 提出问题"]
        T2 --> P2["Agent Run 用答案完成查询"]
    end
    C -.->|相同任务 ID| E
```

- **创建树** 决定停止的范围和谁必须等子任务收尾。停止 B 不应中止 A 创建的 C。停止 A 时会沿创建树停止 C，即使 B 也需要它。这是当前策略，若要改成最后一个使用者退出才停止，需要另定共享规则。
- **委派记录** 决定谁调用过 C、是否复用、是否领取。`get_task_result` 检查本次协作与调用方的委派记录。首次领取成功结果时登记 `collected_at`，此后才能按授权引用文件。看到完成状态没有这个权限。
- **等待关系** 可以跨分支，`any` 和 `all` 分别在条件首次满足时保存各目标当时的状态。还要合并父任务必须等子任务结束的隐式关系查环。当前对 `any` 把所有未完成候选都作为边，可能保守拒绝本来可由其他目标解除的等待。
- **执行关系** 每个新 Task 都通过[受理事务](../../apps/server/src/orchmesh/platform/admission.py#L254-L304)独立入队。`run_agent_turn` 才是当前 Task 的 DBOS 子工作流。停止由独立的 `close_tasks` 工作流处理，避免取消正在工作的程序时把清理程序一起取消。

这四种关系可以由[委派与领取](../../apps/server/src/orchmesh/platform/coordination.py#L134-L281)、[等待批次](../../apps/server/src/orchmesh/platform/pauses.py#L47-L164)和[停止与结算](../../apps/server/src/orchmesh/platform/lifecycle.py#L52-L165)分别解释。把它们都放进一个 `parent_id` 会丢失复用和授权信息。

### 哪些编号可以相同

| 标识 | 当前含义 | 取舍 |
| --- | --- | --- |
| `conversation.id` | 用户对话，可跨多个主任务 | 保留。它用于归组，不能让子任务共用同一条私有历史 |
| `task.id` 与主工作流 `workflow_id` | 一个业务任务对应一个 `execute_task` | 已经共用一个值。一次任务可能因启动失败或提前停止而没有 Agent Run |
| `task_input.session_key` | 当前另生成的 Harness 分支号，每任务一条 | 全新设计可直接用 `task.id`。保留账号 `scope`、原分支和消息起点。详见删减试验 |
| `task.id / writer_epoch` 组成的 `Claim.turn_id` | 哪一代执行者可以代表此任务写入 | 用于委派、回执和拒绝旧写者。恢复同一轮可重用原授权，撤权会推进代次，不用重启次数代替 |
| Pydantic `run_id` | 一次逻辑运行的追踪号 | 在持久上下文中由工作流和步骤位置等派生。恢复同一逻辑调用要稳定，用户续答开启新运行。只作跟踪 |
| `pause_id + call_id` | 当前批次中的某项问题、等待或核实 | 和 `task_id` 一起检查。不同轮次可重用工具调用号，仅靠 `call_id` 不够 |
| `request_key` | 根任务的请求号，或子任务的工作键 | 根任务在账号内去重，子任务在同根内去重。还需核对输入和授权，不能只比较字符串 |

最直接的改进是统一 HTTP 命名。[当前请求入口和 SSE](../../apps/server/src/orchmesh/main.py#L450-L537)中，`POST /conversations/{id}/runs` 返回的 `id` 是新建或复用的根任务号。对话快照与 SSE 的 `run_id` 也是根任务号，且把所有活动阶段折成 `running`。[任务详情](../../apps/server/src/orchmesh/platform/observation.py#L339-L388)另有阶段和当前活动。建议新契约使用 `POST /conversations/{id}/tasks`、`root_task_id`、`phase` 和 `activity`。对话若只关心能否发下一条消息，用 `has_active_task` 表达。调试视图再展示工作流和模型运行号。无需让用户理解三套状态。

### 用户看哪个状态

[Task.status](../../apps/server/src/orchmesh/storage.py#L339-L359) 由同一行的事实推导，数据库没有另一列可随意改写的状态。按以下优先级取首个满足的条件。

| 条件 | 用户看到的任务状态 | 谁能推进 |
| --- | --- | --- |
| 已有 `outcome` | `succeeded / failed / cancelled / expired` | 终局。需要重做时另建工作，不重放用户提交 |
| 已请求停止 | `cancelling` | 清理工作流确认退出，之后才能结算为 `cancelled` |
| 有当前 `pause_id` | `waiting` | 业务事务判断整批待办，齐全才进入下一轮。收尾等待满足时可直接结算 |
| 已首次接手 | `running` | 执行轮次可提交暂停或结局，也能受理停止 |
| 其余 | `accepted` | 主工作流认领，或启动前停止 |

DBOS 重新接手不要求用户再提一次请求，也不需要额外的 `recovering` 结局。正在调用模型、等沙盒名额、保存文件属于短暂活动。若失去实时预览，仍可由数据库还原上述阶段。

## 哪些现成实现值得直接用

### DBOS 管恢复，平台管何时算交付

| 对应能力 | 已有实现和实用边界 |
| --- | --- |
| 接单和派发 | [enqueue_in_transaction](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_client.py#L807-L833) 把调度记录写进业务事务，异步连接可用 `run_sync` 传入同步连接。当前 [Dispatch](../../apps/server/src/orchmesh/platform/dispatch.py#L24-L63) 已接入，无需事务发件箱或定时扫描补派 |
| 持久步骤与本库事务 | [AsyncSQLAlchemyDatasource](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_datasource.py#L465-L517) 在工作流内查已提交结果，并把新结果与该次 SQL 一起保存。适合认领、保存轮次、检查待办和结算。外部网络、文件系统、VM 不在这笔事务内 |
| 睡眠和唤醒 | [send_bulk_in_transaction](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_client.py#L1376-L1406) 与答案或等待快照共同提交。[recv_async](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_dbos.py#L2600-L2638) 按主题接收。消息只提示重查，超时也重查。当前用异步等待，尚有工作流协程，不占模型名额和业务数据库连接 |
| 直接等一个或一组工作流 | [get_result 和 wait_first](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_dbos.py#L2254-L2371) 适合单纯等程序返回。当前 `execute_task` 没有返回业务交付物。先结束的程序也未必代表已结算的目标。这些 API 不会冻结一组业务状态、检查等待环或授予文件权限 |
| 去重与检索 | 区分稳定的工作流 ID 和[完成会清空的队列去重键](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_sys_db.py#L1855-L1864)。[事务入队](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_client.py#L722-L746) 还不支持 `return-existing` 策略。[自定义属性](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_client.py#L1507-L1528)与[列表过滤](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_client.py#L1869-L1904)可辅助排障。属性更新入口没有业务连接参数，也不能替代业务唯一索引和逐项授权 |
| 取消 | [cancel_workflows_async](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_dbos.py#L3161-L3184) 可递归取消[已登记的工作流后代](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_sys_db.py#L2095-L2112)。独立事务入队的协作者须由平台列出。工作流取消不能提供 VM 退出证据，已经发出的外部操作也可能已生效 |

**还有一处容易误判。** [DBOS 的状态枚举](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_sys_db.py#L156-L178)记录程序的技术结局。[应用捕获额度或模型异常](../../apps/server/src/orchmesh/platform/durable.py#L147-L222)后会返回携带错误的轮次结果，外层正常记录任务失败。这种情况下工作流成功正说明失败处理完成了。把平台失败改为抛异常也不能表达“提问过期”“已撤权但仍在回收”“程序跑完但文件未发布”等业务事实。

### Pydantic AI 管一轮内的模型和工具

[当前 Agent](../../apps/server/src/orchmesh/platform/agent.py#L250-L335) 在启动时注册，按任务版本、模型配置与授权装配动态工具。`Agent.run()` 自己执行多次模型请求和工具调用，保留 `UsageLimits`、`DynamicToolset`、`ToolSearch` 与框架流式事件。外层只有跨轮次的业务等待。

1. [DBOSDurability](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L114-L133) 在已有工作流中记录模型和工具相关步骤。[官方接入说明](https://pydantic.dev/docs/ai/harness/dbos/)明确要求调用方提供工作流。`Agent.run` 本身不会自动再创建一层。平台 MCP 是自建的授权目录和 FastMCP 客户端，经过[动态工具步骤](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_operation_backend.py#L482-L517)，应核对实际调用路径。
2. [运行号和启动时间](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_durability.py#L336-L360)在重放中保持稳定。[截止时间](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/__init__.py#L781-L795)按原始启动时间计算。一次 Run 超时、Task 累计请求预算和提问期限分别生效。答题不补充任务预算，新任务从历史分支继承消息时重置用量。
3. [AgentRunResult.conversation](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/run.py#L1448-L1490) 已带消息、用量和 `deferred_tool_requests`。用 [build_results 和 remaining](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_deferred.py#L112-L183) 验证续答。前者拒绝多余或类型不符的调用号，但允许部分结果，后者才能检查缺项。仍需保存最终文本，不能从任意一条末尾消息猜测交付结论。
4. [工作流已记录的子调用](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_core.py#L2280-L2310)在恢复时可以直接取结果。保留每轮子工作流能隔离已经结束的定时运行。把整轮包进普通 DBOS step 也会改变持久化上下文，不能假设仍能逐步恢复模型和工具。

### Harness 管历史与通用交互

- **会话**。沿用 [PostgresConversationStore](https://pydantic.dev/docs/ai/harness/conversation-store/) 的加载、分支、增量保存和版本检查。[history.py](../../apps/server/src/orchmesh/platform/history.py#L17-L99) 借用业务连接，限定账号范围和已提交的历史起点。用专属任务分支隔离取消或失败的工具对话。继续保留这段平台逻辑。
- **提问**。短时单一外部输入可用 [DBOSExternalEventWaiter](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_external_events.py#L59-L136)。跨天提问继续用 `AskUser(answerer=None)` 结束当前 Run。直接在 Run 内等待令牌会让当前 `model_slots` 一直占用，令牌发送接口也不接受本次业务事务连接。
- **子助手**。只求当轮返回一段分析时，[SubAgents](https://pydantic.dev/docs/ai/harness/subagents/) 可以省掉独立子任务。在这个版本的 DBOS 上，`TaskControl` 的后台模式[会退回前台](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L604-L628)，持久执行[拒绝转发未完成的工具调用](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_capability.py#L809-L828)。这无法直接承接跨天子任务提问和跨分支复用。首版继续使用一条对外可见的协作路径，无需并行接入第二套委派工具。

更多候选见 [Harness 附录](harness-task-evidence-20261221.md)，包括 Planning、DynamicWorkflow、StepPersistence、TaskControl 和令牌式提问。

## 自己还需要维护多少

如果今天从空库开始，我会保留一张可加锁、有唯一约束的 `task` 表。只把**可独立交付、停止、重做、复用或需要单独授权的工作**建成 Task。普通工具调用、模型步骤、续答、重放、清理都不另建任务。同一对话新提交一份工作才开新根任务。

| 方案 | 真正省掉的东西 | 仍要解决的问题 | 判断 |
| --- | --- | --- | --- |
| 只存 Agent Run 和 Harness 会话 | 一次性聊天不必建任务 | 独立停子任务、跨轮次额度、复用、领取、未确认外部影响和交付都没有统一归属 | 只适合无独立交付要求的短调用 |
| 用 DBOS 状态、属性和输出替代 Task | 少一张主表，能查工作流进度 | 业务唯一性、冻结版本、创建树、多方领取、待办期限、结果保留与授权仍要存。即使改造工作流返回业务结果，还要让这些事实与文件授权同事务提交 | 规则会散到属性、API 和其他表，难以保证一致 |
| 保留业务 Task，技术执行全部交给框架 | 省掉自研调度、步骤日志、模型循环和恢复队列 | 平台只管工作归属、待办条件、写入权和交付 | **推荐**。现行 V2 已接近，针对重复数据和分散读写继续减法 |
| 每次暂停后结束主工作流，答复时新建工作流 | 减少长期等待的协程 | 需要重新解决最后一项答复与续跑入队原子性、期限触发、重复入队、跨轮追踪和停止范围 | 当前没有等待规模瓶颈证据，暂缓。与直接内联轮次是两种不同设计 |

### 业务只需守住这些提交点

| 事件 | 必须同事务的事实 | 不放到事务里的工作 |
| --- | --- | --- |
| 受理或委派 | 核对请求、版本、授权和名额。新建 Task、冻结输入、登记委派并入队。复用只补调用关系 | 请求模型、启动 VM |
| 第一次接手 | 锁定归属、发放写入代次、建立必要的会话分支并记录步骤结果 | 执行工具 |
| 暂停 | 校验写权，提交新增消息、检查点引用和整批待办。登记等待时先检查目标是否已结算 | 封存文件和确认 VM 退出在提交前完成 |
| 回答或目标结束 | 校验身份、当前批次、期限和重复回答，冻结相应结果并通知。重复相同答案可返回成功，冲突答案被拒绝 | DBOS 唤醒后重新读取，齐全才发放下一轮写权 |
| 请求停止 | 按创建树登记停止、撤销旧写权并入队清理 | 取消程序、等待本机运行退出、核实 VM 已释放。未确认前保持停止中 |
| 最终结算 | 核实子任务已结束、无活动 VM、停止与结局不冲突。提交唯一结局、成功时的成果记录、满足的等待快照和通知 | 已准备的文件字节独立于 SQL。回滚后须保证没有读权限泄露 |
| 对外写操作 | 派发前单独提交意图，收到结果后另行提交回执。两头各自保持一致 | 远端调用在两笔事务之间。断线不自动判失败或重发，未确认时转核实 |

依据见[轮次提交](../../apps/server/src/orchmesh/platform/durable.py#L84-L116)、[答复](../../apps/server/src/orchmesh/platform/pauses.py#L204-L240)、[唯一结算入口](../../apps/server/src/orchmesh/platform/lifecycle.py#L90-L165)、[成果发布](../../apps/server/src/orchmesh/platform/artifacts.py#L64-L89)及[回执核对](../../apps/server/src/orchmesh/platform/operations.py#L66-L189)。DBOS 能复用已经保存的步骤结果。若远端刚写完而本机还没保存，可靠判断仍依赖远端幂等键或可查询回执。模型响应未落盘且期限仍有效时也可能重新请求。平台没有跨系统恰好执行一次的保证。

### 逐项删减

- **保留**[任务主表和业务约束](../../apps/server/src/orchmesh/storage.py#L234-L388)。17 列中，归属与版本、请求键和结局服务产品，`started_at`、`stop_requested_at`、`pause_id` 等事实决定展示阶段。`writer_epoch` 撤销旧写权，`revision` 防止旧 ORM 对象覆盖新值，Harness 的 revision 保护消息分支。三个版本值更新时机不同。`admin_hidden_at` 只影响显示，暂不为它加表。
- **合并可推导的数据。** 一任务一分支时省 `task_input.session_key` 和索引。`task_input` 的其余字段仍然有用。单独存冻结输入便于与经常变动的控制行分开。目前 ORM 使用 `selectin`，常规任务查询可能仍取回输入。先用任务列表和协作图的 SQL 量、返回字节评估显式选列，再决定是否合表。
- **保留委派与待办。** `delegation` 支持多方复用与领取。`pending_action` 记录问题、等待、核实和收尾。可进一步消除 `pause()` 为每项待办复制同一份 `state`、`advance()` 只读首项的约定。若保存点已能由当前任务和暂停批次唯一定位，就按批次保存一次。先验证混合待办和重放，避免仅为去重多加一张表。
- **保留回执和 VM 绑定。** `task_operation` 负责可能产生外部影响的调用，`sandbox_binding` 负责 VM 身份和退出证据。普通只读模型步骤继续依赖 DBOS。无须把这两类记录都迁进协作状态机。
- **精简轮次结果。** 从 `RunResult.output` 的候选类型中去掉 `DeferredToolRequests`，统一从 `conversation` 读取，留下最终文本和错误。这样可以只维护一种解释方式。本轮未测量存储开销。`one_turn` 和 `run_and_publish` 都是普通函数，可内联合并预览清理逻辑，必须保留 `finally`。`run_agent_turn` 的工作流边界另有恢复作用。
- **收拢接口与运行资源。** 将 [Tasks](../../apps/server/src/orchmesh/platform/tasks.py#L17-L54) 的本机资源、连接和预览职责统一命名为应用运行资源，受理函数仍在 admission。读取执行配置时复用同一份 `ExecutionSpec` 校验定义。后台逻辑只返回业务原因，HTTP 和工具自行翻译。重命名、调整文件位置和减少业务职责是不同收益。

### 还缺哪项运行保障

如果 `execute_task` 已进入 `ERROR` 或耗尽恢复尝试，Task 却仍未结算，单看用户状态会一直显示执行中或等待。反方向也可能出现业务已提交、工作流尚未正常返回。建议给管理员增加**只读一致性检查**，按 Task ID 批量查询 DBOS 状态，区分正常提交的短暂时间差、正在关闭的 `close_tasks`、已清理的历史和持续异常。展示最后待办、未确认操作、VM 绑定和具体工作流错误。不能用一次查询自动重发、覆盖终态或新建恢复队列。

下文的内联反例证明这种分歧可以发生在改变恢复顺序的版本中。现行版本的正向实验没有复现该故障。

## 对照实验

测试环境为真实 FastAPI、PostgreSQL 16.10、DBOS、Pydantic AI 与 Harness。本地脚本扮演模型提供方，MCP 场景使用本地测试服务。每组独立临时数据库与数据目录。无真实模型费用。没有验证 KVM、浏览器、多副本、存量迁移或生产负载。

### 1. 同一个问题，四种重放

[探针](../../.scratch/task-data-model/task_workflow_boundary.py) 启动服务并发起请求，拿到城市提问后强制终止服务，等 5 秒再启动。提问有效期 180 秒，重放后核对原题、提交同一答案。对照组从第一次启动就使用相同的内联代码，全程没有热换版本。观测时以接口读取 Task，以只读 SQL 读取 DBOS 诊断信息。

| 轮次方式 | Run 时限 | Task 请求预算 | 主工作流最终状态 | 用户任务 | 模型实际收到的请求数 |
| --- | ---: | ---: | --- | --- | ---: |
| 保留子工作流 | 4 秒 | 4 | SUCCESS | succeeded | 2 |
| 保留子工作流 | 4 秒 | 1 | SUCCESS | failed，预算用尽 | 1 |
| 只去掉每轮 `@DBOS.workflow()` | 120 秒 | 4 | SUCCESS | succeeded | 2 |
| 同样内联，旧轮次过期 | 4 秒 | 4 | ERROR | waiting，答案已受理 | 1 |

四组首次提问时，任务详情均为 `waiting`，对话快照均为 `running`，主工作流均为 `PENDING`。前两组首轮子工作流已经 `SUCCESS`，重启后主工作流的 `recovery_attempts` 从 1 变 2，两个子工作流各自为 1。预算为 1 时，第二轮开始但没有发出第二次模型请求。

最后一组先出现 `RunTimedOut`，旧轮次重放提前走向错误处理。DBOS 在第 4 步已有 `catalog.get_tools`，重放却请求 `seal_once`，触发 [DBOSUnexpectedStepError](https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_sys_db.py#L4515-L4531)。单纯去掉装饰器不能安全合并。实验未排除重新设计时间预算和恢复边界后的其他方案。

### 2. 一台服务只给一个模型名额

在原版[共享委派验收](../../scripts/acceptance/collaboration.py)里，在同一轮同时登记等待任一目标和等待全部目标的两个调用。停止复用方并重启，原问题仍可答复。两个快照分别为 `cancelled + waiting` 与 `cancelled + succeeded`，共享问题和领取动作各执行一次。额外只读统计同一根下的 4 个任务，`task.parent_id` 非空 3 个，委派记录 4 个，按 `workflow_uuid = task.id` 关联的 4 条 `execute_task` 的 `parent_workflow_id` 均为空，另有 4 条挂在它们下面的轮次工作流。只统计首次暂停到停止复用方后的采样点。

原版[失败与超时验收](../../scripts/acceptance/task_failures.py)同时通过，覆盖 8 次并发提交仅受理一次、发布回滚、模型运行超时、请求途中进程中止且期限已过不重发、提问到期与迟到答案被拒绝。

### 3. 用更少的数据跑相同场景

在源代码副本和全新数据库中运行[实验差异](../../.scratch/task-data-model/slim-task-experiment.diff)。去掉 `session_key` 列和索引，直接以 Task ID 访问 Harness 分支。去掉轮次输出中重复的延迟对象，改用 `conversation.deferred_tool_requests`、`build_results` 和 `remaining`。恢复验收通过任务号和账号范围直接关联 Harness 已保存的会话行，验证独立历史真实存在。

| 副本验收 | 观察结果 |
| --- | --- |
| [整体接管](../../scripts/acceptance/platform_recovery.py) | 两次强制中断 PostgreSQL 与应用后均接管成功。2 个任务，7 次模型请求，重复回答只生效一次 |
| [共享协作](../../scripts/acceptance/collaboration.py) | 单名额、4 个任务、共享委派、定向停止、两份等待快照、重启后答题通过 |
| [历史分支](../../scripts/acceptance/history_recovery.py) | 中途分支、停止、会话归组、任务预算、上下文裁剪与完整历史通过 |
| [MCP 恢复](../../scripts/acceptance/mcp_recovery.py) | 工具按需发现、收到回执、结果未知时核实、拦截跨助手重复调用、SSE 路径通过 |

本组只检验**新系统能否不再生成第二个分支编号**。旧系统已有历史 ID、管理员旧记录归组和离线导入路径。实验差异为建空库直接改了创建脚本，不能作为现有数据库的升级脚本。实际重构有存量保留要求时须单独处理引用和归组。当前仓库的运行代码与迁移文件均保持原样。

## 复现

从仓库根目录运行，使用已安装锁定依赖的 Python 和可启动 `postgres:16.10` 的 Docker。第一个探针最后一组预期出现步骤错误并打印 `REPRODUCED`。后两条是现有服务验收。

```bash
apps/server/.venv/bin/python .scratch/task-data-model/task_workflow_boundary.py
apps/server/.venv/bin/python scripts/acceptance/collaboration.py
apps/server/.venv/bin/python scripts/acceptance/task_failures.py
```

下方命令仅在临时目录应用研究差异。使用固定基线避免把实验差异应用到正在开发的源码。脚本在退出时清理自己创建的临时目录。

```bash
(
  set -euo pipefail
  root=$PWD
  temp=$(mktemp -d)
  trap 'rm -rf -- "$temp"' EXIT
  git archive b1f4b5f2c13c865261e9ebaed457e81fde42eecf \
    apps/server/src apps/server/alembic.ini apps/server/migrations \
    apps/server/pyproject.toml scripts/acceptance | tar -xC "$temp"
  cd "$temp"
  git apply "$root/.scratch/task-data-model/slim-task-experiment.diff"
  for trial in platform_recovery collaboration history_recovery mcp_recovery; do
    "$root/apps/server/.venv/bin/python" "scripts/acceptance/$trial.py"
  done
)
```

## 建议的下一轮

1. 先统一“开始工作、回答、查询、停止”的 Task 契约，明确对话、根任务、轮次、模型步骤的显示方式。同步 OpenAPI、SSE、前端与测试。
2. 将实验中已验证的两项删减分别落地，补充账号越权、错误调用号、缺项、停止中的晚到结果与管理员查询测试。调整 DBOS 步骤或序列化前核对未结束的工作流。
3. 优先研究共享任务的取消规则和等待快照。保留已有创建树政策，除非产品明确改成最后一个使用者离开才停止。下一步最有价值的反例是创建方停止、复用方仍在等待且库存任务已有外部操作。

只要用户仍需要独立委派、跨天继续、定向停止、领取成果，Task 就有清晰用途。让它承担这些产品规则，把如何执行交给已有框架即可。
