# 持续对话、协作者与工作区：三个官方项目的可复用机制

> 方向更新（2026-11-06）：用户随后明确“子智能体应该是无状态的”。本文的上游研究保留；长期协作者绑定建议已撤回，未实施。当前设计见[主对话持续，子智能体按次委派](../design/conversation-continuity.md)。

日期：2026-11-06。范围：官方文档与固定源码的静态研究；已读取本仓库 `AGENTS.md`、`GLOSSARY.md`、平台架构与迁移文档。没有运行这些项目的模型、重启或浏览器验收，也没有修改实现、配置或业务数据。

## 结论

持续协作需要一起保存三类身份：**主对话、每位协作者的执行会话、各自的工作区绑定**。Task Run 记录本次工作，执行对象和容器可以在工作完成后释放；下次请求依靠持久身份重新找到原会话和文件。DSH 已有可继续的本地子会话，OpenHands 展示了释放子会话对象后再加载历史的模式，LangGraph 则明确展示了持久子状态的命名和并发约束。[DSH 子会话][dsh-child]、[OpenHands TaskToolSet][oh-task-doc]、[LangGraph 子图][lg-doc]

对 OrchMesh 的建议是：**Conversation 持有稳定的 Collaborator 绑定；每次委派创建新的 Task Run，选择继续某个 Collaborator 的原生 Session；同一协作者串行，不同协作者可以并行。** 绑定必须持久化，不能只保留日志文件或进程内映射。这是结合以下证据得出的设计建议，不是声称三个项目已经提供 OrchMesh 的完整产品模型。调度、等待和恢复仍由 DBOS 管，Agent 循环仍由 DSH 管，协议任务仍由官方 A2A 实现管。

## 证据版本

| 项目 | 本次核对版本 | 证据范围 |
| --- | --- | --- |
| DeepSeek Harness | 本仓库 `apps/runtime/package.json` 固定 `0.2.1-rc.3`；上游提交 [`1f81c047fc48fa190a683e469daa699857e9afe8`][dsh-pin] | 固定提交的 Agent、Subagent、控制工具和持久化文档；没有借用上游最新能力冒充现有依赖能力 |
| OpenHands Software Agent SDK | 查询时 HEAD [`295b3baf71dfac1be028c5b187134ec3eb495346`][oh-pin]，提交时间 2026-11-06T00:01:25Z | 官方 Persistence、TaskToolSet、Workspace 文档；固定源码核对恢复映射与目录生命周期 |
| LangGraph | 查询时 HEAD [`cf35b4a3a12be4debc083b5c9c1198652a754d8f`][lg-pin]，提交时间 2026-11-05T23:20:14Z | 当前官方子图文档；固定提交的状态积累和命名空间隔离测试 |

在线文档可能更新；具体实现判断优先引用固定提交。未执行的上游测试只能证明官方定义了这些断言，不能写成本轮测试通过。

## 1. DSH：持久子 Session 与短暂 activation 已经分离

**已核实：**

- `agents.create()` 创建新 Agent/Session，`agents.resume()` 在已有持久 Session 上重建 Agent。`followup()` 接受下一轮输入，`whenIdle()` 等待当前活动结束；恢复运行对象与驱动它执行是两个操作。[Agent 公共接口][dsh-agent]
- 本地 spawn/fork 子代理有独立持久 Session，可以后续发送消息及冷恢复。`startActivation` 传入 `childId` 可选择原本地子会话；外部 ACP、DSH SDK、Codex、Claude Code provider 在此接口下只有一次执行，不承诺可继续。[本地与外部子代理][dsh-child-modes]
- `send_message(agent_id)` 对工作中的目标通过 Steer 交付，对不活动的目标启动或恢复 Turn；返回的是接受输入的 `messageId`，不是任务结果。父级 `subagentCatalog` 保留成员关系，完成的子会话仍可发现；列表无需把子 Agent 全部启动。[控制工具][dsh-control]、[持久目录][dsh-catalog]
- 子代理的 `cwd` 在受理时确定，自己的目录状态跨继续和重启保留，不受父级后来的 cwd 变化影响；它仍继承父级权限根。**保存 cwd 并不自动建立独立文件卷或权限隔离。** 后一句是依据接口边界作出的推论。[目录语义][dsh-cwd]

**不能直接照搬的边界：**

1. 独立 spawn 的冷恢复使用当前已注册的 preset 定义，并不保存跨重启的旧 revision；缺失 preset 会拒绝恢复。因此 OrchMesh 仍须把协作者绑定到明确的不可变发布版本。[composition 恢复][dsh-composition]
2. Subagent activation 的驻留关系、容量与消息路由在进程内管理；官方明确指出跨进程仍需要持久邮箱及租约协议。JSONL 自身提供单 Session 的写锁，但写锁不负责分配业务任务或选择恢复目标。[子代理限制][dsh-limits]、[持久化写锁][dsh-writer]
3. 这些本地工具不是本项目 DBOS/A2A 委派链路的替换品。可以复用其 Session、resume 和生命周期原语；不能为了“有原生 subagent 包”再建立一套独立接单、等待和恢复流程。

**最值得借鉴：**协作者身份应比一次 activation/Task Run 活得更久；协作者目录须持久可发现；继续旧协作者应表达成“向原会话投递新工作”，不应拼接旧聊天来伪造连续上下文。

## 2. OpenHands：恢复子会话与保住恢复索引是两件事

官方 Persistence 示例用同一个 `conversation_id` 和 `persistence_dir` 重新构造 Conversation，再发送新消息；工作目录通过 `workspace` 单独提供。TaskToolSet 则让父代理以 `resume=<task_id>` 继续一个子 Conversation，完成后返回结果。官方说明它面向顺序、阻塞调用。[会话持久化][oh-persistence-doc]、[TaskToolSet][oh-task-doc]

固定源码给出了更精确的边界：

| 机制 | 核实结果 | 对 OrchMesh 的启示 |
| --- | --- | --- |
| 子会话存储 | 父级有持久化目录时使用其 `subagents/`；否则使用临时目录。[源码 136–146 行][oh-manager-parent] | 父子关系及保留期限要有持久归属 |
| 释放与恢复 | 完成后 pause/close 活跃 Conversation，映射保留 `conversation_id`；继续时按该 ID 重建 Conversation。[释放][oh-manager-evict]、[恢复][oh-manager-resume] | 释放工具连接和运行对象不必丢掉上下文 |
| 恢复入口 | `_tasks` 在构造时是空字典；`_resume_task` 必须先在该字典找到旧 task ID；`close()` 清空字典。所核对 TaskManager 中没有从磁盘重建此索引的路径。[构造][oh-manager-map]、[恢复][oh-manager-resume]、[关闭][oh-manager-close] | **有子会话文件，不等于父进程重建后仍能按旧 ID 找到协作者。持久 registry 是独立要求** |
| 子级文件 | 新建和恢复子 Conversation 都直接使用父级的 `working_dir`。[创建][oh-manager-create]、[恢复][oh-manager-resume] | 共享 cwd 只是文件共享方式，不能套用于需要并行写入隔离的协作者 |

关于冷启动限制，上述结论限定于固定版本的 TaskManager 路径；没有据此断言 OpenHands 所有集成方式都不能恢复子会话。这里也不把 OpenHands 的可恢复 `task_id` 当成 OrchMesh 终态 Task Run 可以重新开启的依据：两者领域语义不同。

Workspace 抽象把执行、上传、下载、资源回收分开；DockerWorkspace 显式接受 `volumes`，清理时停止容器。持久文件应通过挂载或明确导出保留，不能仅凭 Conversation 序列化推断整个容器文件系统已经备份。[Workspace][oh-workspace-doc]、[挂载参数][oh-volumes]、[清理实现][oh-cleanup]

**最值得借鉴：**把 Conversation 的持久历史、可重新解析的子会话索引、工作文件、运行资源拆开；结果文本返回与文件交付分别定义。

## 3. LangGraph：持续协作者要求稳定命名空间和单写入者

官方把子图持久化分成三种：默认 `checkpointer=None` 每次调用独立，仍可在该次调用内持久恢复；`True` 在同一 thread 累积状态；`False` 完全不 checkpoint。需要跨多次交流保留子代理历史时用 per-thread。[子图持久化模式][lg-doc]

官方同时明确：同一个 per-thread 子代理的并行工具调用会写入相同 checkpoint namespace 并冲突；多个不同子代理须有稳定、独立的命名空间。按调用顺序分配身份会在顺序改变后读错状态，文档建议用稳定节点名包装。固定源码分别测试了跨两次父调用保留消息、不同名字的子图彼此隔离。[并发与命名空间说明][lg-doc]、[历史积累测试][lg-accumulate]、[隔离测试][lg-isolation]

**最值得借鉴：**协作者身份不能用“这次第几个工具调用”或临时 Task ID 代替；同一持续协作者要顺序消费输入，不同协作者则可并行。OrchMesh 可在现有 DBOS 受理/租约路径落实该约束，无需引入 LangGraph checkpoint 或第二套图执行器。此处证据仅涉及状态持久化，不证明它会保存任意工具文件或容器。

## 对 OrchMesh 的最小设计推论

仓库目前的词汇已区分 Conversation、Session、Task Run、Turn 和 Step。现有 `SandboxManager.workspace()` 也已让根 Task 使用按 owner/conversation 定位的工作目录，而子 Task 使用按 task 定位的独立目录；本节建议扩展持续协作者的归属，保留现有执行职责。[术语表](../../GLOSSARY.md)、[沙盒目录选择](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/server/src/orchmesh/platform/sandbox.py#L51)

| 长期保留的信息 | 设计建议 |
| --- | --- |
| 主对话身份 | 一段用户持续交流对应稳定 Conversation 与主 DSH Session |
| 协作者身份 | Conversation 下有稳定 Collaborator ID，关联 agent 发布版本、自己的 DSH Session、需要时的 A2A context，以及自己的工作区绑定；它不代表正在运行 |
| 每次委派记录 | 新 Task Run 引用 Collaborator；保留输入、结果、取消/恢复状态和原生日志区间；完成的 Task Run 保持终态 |
| 文件归属 | 主会话工作区和每个持续协作者工作区独立保留；临时 Task 容器按授权挂载正确工作区，回收容器不删除这些文件 |
| 文件交付 | 子工作区里的相对路径不能直接当作父工作区同一路径；以稳定 artifact 身份和版本交付，再显式授权导入或只读访问 |
| 协作者 registry | 能在父进程重建后回答“有哪些协作者、分别是哪一个 Session/版本/工作区、是否有未完成工作”；现有内存对象和单次 Task 表不能隐式替代完整绑定 |

同一协作者的 Session 与工作区需要统一的执行排他范围：不能只防止两个写日志句柄，却允许两个任务同时挂载并改同一工作目录。不同协作者保持独立写目录；要共同修改一份主文件时，通过交付、合并或明确的写入顺序处理。跨协作者文件授权仍由 FastAPI 的 owner/path/artifact 边界负责，DSH 的 cwd 不是授权替代品。

例子：第一次请求让“调研员 A”调查资料，第二次请求要求它基于上次资料修订。第二次创建新的 Task Run，解析同一个 A 的 Session、发布版本和工作区，只发送新增要求；若该协作者仍在运行，按既定策略排队或投递 steering 输入，不能启动另一个独立执行者并行写原 Session。若需要另开一个独立调研方向，则明确创建新的 Collaborator/Session/工作区，而不是覆盖 A 的身份。

## 尚需本项目验证的边界

以下是后续验收建议，本次未执行：

1. 主 Task 完成、容器回收后，新请求能继续原主 Session，并调用原协作者的历史与文件。
2. 父/子运行进程全部重建后，registry 仍能解析原协作者；不能仅证明日志文件仍在。
3. 同协作者收到两个并发请求时只有一个写入者，不同协作者可并行且目录不串用。
4. 子任务完成但通知丢失时，从持久结果补送；不重新做已经完成的委派。
5. 文件交付有稳定身份、版本和权限；父子同名相对路径不会误指同一文件；回收容器后仍可读取已交付成果。
6. 发布新 Agent 版本后，已有协作者明确保留原版本或显式分支；不因恢复时注册表更新而悄悄换人格、工具或权限。
7. 历史分支、归档和删除分别定义协作者与工作区的继承/保留行为；沿用仓库现有只读历史约束。

[dsh-pin]: https://github.com/deepseek-ai/deepseek-harness/commit/1f81c047fc48fa190a683e469daa699857e9afe8
[dsh-agent]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/core/agent/README.md#L30-L58
[dsh-child]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/subagent/subagent/README.md#L10-L12
[dsh-child-modes]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/subagent/subagent/README.md#L59-L69
[dsh-cwd]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/subagent/subagent/README.md#L28
[dsh-catalog]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/subagent/subagent/README.md#L117-L130
[dsh-composition]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/subagent/subagent/README.md#L125-L130
[dsh-control]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/subagent/tool-subagent-control/README.md#L44-L56
[dsh-limits]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/subagent/subagent/README.md#L197-L210
[dsh-writer]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/session/session-persistence-jsonl/README.md#L157-L171
[oh-pin]: https://github.com/OpenHands/software-agent-sdk/commit/295b3baf71dfac1be028c5b187134ec3eb495346
[oh-persistence-doc]: https://docs.openhands.dev/sdk/guides/convo-persistence
[oh-task-doc]: https://docs.openhands.dev/sdk/guides/task-tool-set
[oh-workspace-doc]: https://docs.openhands.dev/sdk/arch/workspace
[oh-manager-parent]: https://github.com/OpenHands/software-agent-sdk/blob/295b3baf71dfac1be028c5b187134ec3eb495346/openhands-tools/openhands/tools/task/manager.py#L136-L146
[oh-manager-map]: https://github.com/OpenHands/software-agent-sdk/blob/295b3baf71dfac1be028c5b187134ec3eb495346/openhands-tools/openhands/tools/task/manager.py#L100-L117
[oh-manager-evict]: https://github.com/OpenHands/software-agent-sdk/blob/295b3baf71dfac1be028c5b187134ec3eb495346/openhands-tools/openhands/tools/task/manager.py#L164-L169
[oh-manager-resume]: https://github.com/OpenHands/software-agent-sdk/blob/295b3baf71dfac1be028c5b187134ec3eb495346/openhands-tools/openhands/tools/task/manager.py#L210-L253
[oh-manager-create]: https://github.com/OpenHands/software-agent-sdk/blob/295b3baf71dfac1be028c5b187134ec3eb495346/openhands-tools/openhands/tools/task/manager.py#L307-L345
[oh-manager-close]: https://github.com/OpenHands/software-agent-sdk/blob/295b3baf71dfac1be028c5b187134ec3eb495346/openhands-tools/openhands/tools/task/manager.py#L510-L526
[oh-volumes]: https://github.com/OpenHands/software-agent-sdk/blob/295b3baf71dfac1be028c5b187134ec3eb495346/openhands-workspace/openhands/workspace/docker/workspace.py#L97-L100
[oh-cleanup]: https://github.com/OpenHands/software-agent-sdk/blob/295b3baf71dfac1be028c5b187134ec3eb495346/openhands-workspace/openhands/workspace/docker/workspace.py#L375-L386
[lg-pin]: https://github.com/langchain-ai/langgraph/commit/cf35b4a3a12be4debc083b5c9c1198652a754d8f
[lg-doc]: https://docs.langchain.com/oss/python/langgraph/use-subgraphs#subgraph-persistence
[lg-accumulate]: https://github.com/langchain-ai/langgraph/blob/cf35b4a3a12be4debc083b5c9c1198652a754d8f/libs/langgraph/tests/test_subgraph_persistence.py#L294-L364
[lg-isolation]: https://github.com/langchain-ai/langgraph/blob/cf35b4a3a12be4debc083b5c9c1198652a754d8f/libs/langgraph/tests/test_subgraph_persistence.py#L550-L641
