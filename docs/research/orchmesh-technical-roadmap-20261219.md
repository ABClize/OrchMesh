# OrchMesh 接下来怎么重构

> 这是重构前的方案。当前运行方式见 [V2 架构](../architecture/agent-platform-v2.md)和[切换与验收](../development/task-runtime-v2.md)。旧源码和实验请对照 [2c05332](https://github.com/ABClize/OrchMesh/tree/2c05332)。

2026-12-19 · 以 `research` 分支 [79919a2](https://github.com/ABClize/OrchMesh/commit/79919a2aeeb814aaed79676f4e324b264becad11) 为基线。本文是路线建议，当时应用运行 DSH、DBOS 和 A2A。

**第一件事是把一项协作任务做成能可靠接续的产品。** 比如你让主助手整理一份报价，价格助手交了结果，库存助手等你选地区。这时关掉服务和数据库。重启后，你应该仍能看到「已拿到价格，等你选地区」，只答一次，拿到一份正确的报告。第二天改报告时能接着用昨天的文件。

目标保留 FastAPI、PostgreSQL 和 DBOS。新 Agent 运行时优先验证 Pydantic AI + Harness，站内委派直接创建独立 Task。**沙盒必须自托管。** 优先验证 Pydantic Workspace 的官方 BoxLite 后端，Agent 代码不使用 Docker，也不接入托管沙盒。只维护一条执行路径。

[多智能体协作领域模型](../architecture/multi-agent-collaboration.md) · [Task 数据模型与事务边界](../architecture/task-data-and-transactions.md) · [事务与并发实测](task-transaction-experiments-20261220.md) · [等待与恢复实测](collaboration-recovery-20261219.md) · [本轮四组实验和复现命令](agent-recovery-experiments-20261219.md) · [工作区历史对比](pydantic-official-workspaces-20261219.md) · [业务状态机](../architecture/task-state-machine.md) · [旧架构说明](../architecture/agent-platform-v1.md)

## 1. 为什么先做协作和恢复

[产品范围](../product/agent-platform-discovery.md#L7-L27)包括动态发布、跨用户调用、独立提问、长期对话和文件交付。一次模型调用、一次任务、一次对话的结束时间通常不同。平台可以在用户离线时继续工作，也应该知道何时必须停下来等用户。

四组实验中，有两个发现直接影响选型。

- **主助手丢了子任务的返回值，也能找回已交付的子任务。** [站内协作原型](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L163-L184)在价格助手交付后、委派步骤返回前退出。另一次在库存助手等待用户时强杀进程。每次都强制停止并重启临时 PostgreSQL。恢复后的价格只交付一次，库存延续原版本，旧问题仍可回答。支持先拆掉内部 A2A 依赖，保留任务关系和授权。
- **模型下了一次指令，文件却被追加了两次。** 在 [DBOS 和官方 Shell 的实机对照](../../.scratch/cube-sdk-execution/probes/pa_command_replay.py)里，命令写完第一行、尚未返回时杀掉 Worker。恢复后模型没有再次选工具，命令又执行了一次。另一个 [MCP 对照](../../.scratch/cube-sdk-execution/probes/pa_mcp_receipts.py)也出现了两次效果。换用任务调度器或托管沙盒都不能替平台核实外部效果。

## 2. 各层的选择

| 决策 | 建议和理由 | 什么情况下重选 |
| --- | --- | --- |
| 持久执行 | 保留 DBOS。现有 [Task 写入与入队](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L512-L545)已经共用 PostgreSQL 事务。本轮已在项目锁定的 DBOS 3.3.0 上验证[回答与通知同事务](collaboration-recovery-20261219.md)。首版用一个可重启的执行进程，在现有 PostgreSQL 上配置备份并演练恢复 | 需要多台执行机同时工作，先验证 [DBOS Conductor](https://docs.dbos.dev/production/workflow-recovery) 的接管。需要跨服务工作流、原生父级关闭策略和专用运维历史时，再对比 [Temporal Cloud](https://docs.temporal.io/cloud) |
| Agent 运行 | 新路径用 Pydantic AI 的 Agent、工具、延迟回答和 DBOSDurability。平台动态加载已发布的数据，服务启动时注册固定执行代码。省去 Python 进程与 [Node Worker](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/runtime/task-worker.mjs#L1-L54) 间的会话、事件和工具通信 | 真实模型选择工具、Skill、长会话、用量、取消或时间线回归时，先留 DSH。若眼下只求最小改动，直接在 DSH 上重构任务层也能取得第一阶段收益 |
| 站内协作 | 一个独立业务 Task 对应一个 DBOS 工作流。内部按函数调用受理、等待和取结果。复用 [Task、Answer 和 ToolReceipt](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/storage.py#L202-L256)，保留 [TaskWait](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/storage.py#L323-L328) | 有跨组织、异构 Agent 服务接入需求时，单独在边界上加 A2A。出现固定审批流程或人工编排产品需求时，再评估 [LangGraph 子图](https://docs.langchain.com/oss/python/langgraph/use-subgraphs) |
| 会话 | 一个主对话一份长期历史，另记每个 Task 的起止点。子任务单独保存历史。优先使用 Harness 的 [PostgresConversationStore](pydantic-conversation-store-20261218.md)，业务授权和文件版本由平台维护 | 若无法在实际连接上保证提交原子性，先解决事务与版本冲突，暂缓迁移 |
| 沙盒与文件 | 自托管优先试 [BoxLiteSandbox](https://pydantic.dev/docs/ai/harness/boxlite-sandbox/)，复用已有 KVM 机器。平台记录权限、已确认的版本与成果，实例只用工作副本 | 先核实目标机器的虚拟化支持、隔离、实例回收和并发成本。若不满足，再单独评估放弃 Workspace 改用 Cube SDK。两条路线互斥，禁止退回托管、宿主机 Shell 或 Docker 执行 Agent 代码 |

[DSH rc.4 发布说明](https://github.com/deepseek-ai/deepseek-harness/releases/tag/dsh-v0.3.0-rc.4)列出的变化是 Bash 参数兼容。它不会改变当前任务边界的取舍。[DBOS 3.9.0](https://github.com/dbos-inc/dbos-transact-py/releases/tag/3.9.0)改进了数据库故障和步骤写入处理。本轮在独立环境验证新组合，项目仍锁定 [DBOS 3.3.0](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/pyproject.toml#L5-L14)。先在旧运行时上单独验证 DBOS 升级。切换时按应用版本分配工作流，旧任务由对应版本的 Worker 收尾。新的 Pydantic 执行代码不直接重放旧 DSH 工作流。

## 3. 拆清三个关系

```mermaid
flowchart TB
  U["用户提交、回答、停止"] --> A["FastAPI 验权与受理"]
  A --> P[("同一 PostgreSQL<br/>业务表与 DBOS 系统表")]
  P --> W["DBOS 运行每个 Task 的工作流"]
  W --> M["主助手 Task"]
  M -->|"同一受理规则"| A
  W --> B["价格 Task · 已交付"]
  W --> C["库存 Task · 等地区"]
  M -.->|"等待全部"| B
  M -.->|"等待全部"| C
  B --> F["获授权的结果与成果版本"]
  C -->|"回答后交付"| F
  F -->|"只取明确授权的结果"| M
  P --> V["任务面板 · 进度、阻塞原因、可操作项"]
```

实线表示调用或读取，虚线表示等待。主助手通过同一个业务函数发起或复用委派，无需向自己的 HTTP 服务发请求。只有需要文件或命令的 Task 才另行分配执行环境。

1. **谁派给谁。** `root_id`、`parent_id` 确定归属和停止范围。协作者有独立版本、输入、会话和产出。重复委派按使用者、根任务、工作键查回原任务。同键换目标或换内容要拒绝。不同分支复用同一份成果时，保留原创建关系并检查读取授权。
2. **谁等谁。** 等待关系单独保存。支持任一完成和全部完成，拒绝循环。父任务可以边写草稿边等，只有真正被阻塞时才进入等待。某项子任务失败是否允许带缺项交付由任务约定决定。等待一个任务不会自动取得取消它或翻阅其历史的权限。
3. **谁能提交。** 只有当前有效的执行者能推进状态或发布成果。已提交的结果不可被迟到的旧执行者覆盖。每次交付绑定来源任务、存储版本与权限。恢复时分别核对工作流、操作回执、文件版本，不能仅凭消息文本或文件名推断成功。

**什么值得成为 Task？** 能独立提问、持久等待、被单独停止、跨崩溃恢复、产生可复用成果，或需要单独的访问权限，就值得建立独立业务任务。格式化、短计算、只读检索通常作为普通工具即可。新版 [Harness 的 SubAgents 限制](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/README.md#L402-L407)很具体。持久子助手不能独立追问、收消息或续接。在本次 DBOS 组合中，`background=True` 还会退到前台执行。把需要并行和独立恢复的工作交给不同的业务 Task，避免把产品能力押在这个开关上。

**任务面板只展示可以解释的事实。** 保留[八个业务状态](../architecture/task-state-machine.md#L9-L21)。`waiting` 细分为等用户、等依赖和等核实。按每个等待批次去重统计，标明必需项、成功数、已结束数和失败原因。停止时先提交 `cancelling`、关闭新委派和发布，再按明确的任务 ID 请求取消。事务入队的独立任务不会因为根工作流调用 `cancel_children=True` 就全部退出。[实测断言](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L574-L629)覆盖了这个差异。当前[停止接口](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L1116-L1155)提前写入 stopped，且[面板](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/observation.py#L329-L350)部分依赖进程内的 live 表，这两处应一起改。

### 第一阶段具体改什么

首个业务样例使用一个主任务、两个独立子任务。同一任务串行处理会改文件的调用。每次暂停可以有多个待办项，每项独立记进度，满足本轮全部要求后一次续接。不同子任务可以并行。下表是建议补齐的最小数据范围。

| 用户操作 | 必须能从数据库重建的内容 | 容易漏掉的场景 |
| --- | --- | --- |
| 再次打开任务面板 | 当前任务版本、父子归属、状态与原因、最近一次有效进度 | 服务刚启动，内存里没有活跃连接，价格仍显示已交付，库存仍等用户 |
| 先拿一份结果起草，再等齐两份 | 等待批次、依赖集合、任一或全部、各依赖的结局 | [现有记录只按两端任务定位](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/protocol.py#L299-L311)，[结束时按两端清除](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/protocol.py#L358-L367)。旧批次迟到的清理不能删除下一批。任一结束可唤醒，能否用于交付另看结果 |
| 换到手机回答 | 当前问题的编号、题面、选项、截止时间、回答人及已接受的答案 | [实验仅把调用编号存入任务表](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L348-L363)。手机能显示原题、过期答案被拒绝、两端同时答只生效一次，都应走正式接口验证 |
| 停止一项或整组 | 停止范围、哪些任务已退出、哪些远端操作仍待核实 | 停止与提交结果同时到达时按事务先后决定。先停止就撤销发布权，先交付就保留成果。不能把未结束的命令显示成已停止 |

业务层写这些事实，DBOS 保存执行位置并负责等待。通知只用于唤醒，醒来重新核实条件。无需新增常驻协调器去轮询这些表，也不必为面板另造一份可写的任务状态。

## 4. 恢复时，哪些可以重做

| 中断位置 | 恢复动作 |
| --- | --- |
| 发布了新版助手，老任务还在等人 | 用原发布版本、模型与工具绑定继续。单独检查当前权限是否被撤销。现有 [MCP 绑定](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/mcp.py#L160-L204)还可能解析到新地址，需固定非敏感的连接版本，密钥留在服务端 |
| 子任务已受理，委派调用没有返回 | 使用稳定工作键找回同一任务，核对请求内容。不靠模型再想一个键 |
| 用户回答时服务重启 | 对问题 ID、批次、所有人和截止时间验权。答案和 DBOS 通知同事务提交，重复点击只承认同一有效答案。醒来后重读条件 |
| 只读查询或模型调用被打断 | 重新验权后按预算重试。已提交的步骤直接复用。远端已计费的模型请求仍可能重复计费 |
| 写操作已登记，但无确认结果 | 能查回执就查。服务端承诺同键去重且仍在有效期内，才可同键重发。否则标记待核实，阻止后续写入和发布。核实后通过延迟工具结果继续。见[具体实验](agent-recovery-experiments-20261219.md) |
| 等待过久、沙盒丢失或取消后旧命令仍在写 | 撤销旧执行者的发布权，隔离旧副本。新任务只继承已确认的文件版本。无法证明旧环境终止时不得交接同一可写目录，外部操作仍需单独核实 |

涉及变更的调用使用平台生成的稳定操作号和工具、参数摘要。先在短事务中登记再派发，远端响应确认后单独落回执。复用[现有回执查询](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/tools.py#L336-L347)，补齐「可能已发出」这段空白。逻辑操作号跨重启保持不变，授权代次随接管变化。每次真正发请求前都要重新查证，防止工作流重放时跳过之前已经完成的检查。[DBOS 的恢复保证](https://docs.dbos.dev/python/tutorials/workflow-tutorial)不覆盖任意外部写入，[Temporal Activity 也存在重试窗口](https://docs.temporal.io/activity-definition)。

## 5. 重构顺序与退出条件

| 顺序 | 本阶段交付 | 验收完成的判断 |
| --- | --- | --- |
| 0　确认现状 | 固定 DSH 基线与同一组验收输入。先让 [旧链路 CI](https://github.com/ABClize/OrchMesh/actions/runs/50276596798/job/155072001539) 在故障时记录脱敏的执行阶段、任务错误类型、工作流状态和容器准备结果 | 能确定失败发生在哪一步，复跑通过或留下可复现的已知缺陷。新旧链路各自报告结果 |
| 1　理清任务协作 | 将 [Protocol](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/protocol.py#L222-L469) 内的受理、复用、等待、取结果和授权提取到站内业务函数。保留 DBOS 调度和已有 API。让面板从数据库重建进度 | 价格与库存用例通过真实 HTTP 受理、回答、停止和状态查询。两次宕机后保留一个价格结果、一条有效回答。同键并发、跨用户访问、等待环、单独停止、整组停止均有断言 |
| 2　先守住结果 | 增加操作记录、回执和发布权限核验。用站内模拟服务覆盖外部效果。对命令和有副作用的 MCP 分别做防重 | 在发出前、效果生效后、回执落库后、最终发布后分别强杀。没有结果证据时看得见待核实，无法靠自动重试或换工具调用号再次写入。旧执行者发布被拒绝 |
| 3　替换单个执行路径 | 在隔离数据上验证 DBOS 升级、固定工作流版本。用一条 Pydantic 路径接真实受理、版本、对话存储、消息流、MCP 和成果。相同任务只允许一个运行时消费 | 复跑阶段 1、2。并发保存只接受一个版本，分支不污染原历史。用同样本对照真实模型的选人、工具、耗时和用量。页面断线后状态可重建 |
| 4　接入一种自托管沙盒 | 先在目标机器验证虚机与单写限制。纯聊天、查已授权 Skill 和独立 MCP 不开机。首次访问工作文件或执行命令前核权并按需建实例。长等待时在安全保存后释放 | 在部署机器实测断网与批准源、六工具、超时、重连、旧进程退出、磁盘和内存上限。销毁后新 Task 能改上次文件，旧任务不能覆写。父助手只能取得授权交付的版本 |
| 5　切换与删除 | 停止旧版受理，排空或明确终止旧任务，检查残留工作区。按验收结果删除内部 A2A 路径、DSH Worker、SSH Helper 和原执行镜像 | 新流程不安装旧运行时也能完整交付。历史留存或重建方案单独确认。不存在双消费、孤儿实例或丢失的交付成果 |

**建议首先合入的业务变化**是把受理、等待、回答、停止的事务边界固定下来，并用真实接口跑通「两个助手、一次追问、两次故障」。这一轮保留现有模型运行时作对照。即使后面改选其他沙盒，这部分也能继续使用。

## 6. 运维规模与成本

- **起步。** 同一 PostgreSQL 数据库分开存业务表与 DBOS 系统表，启用备份并演练恢复。先部署一个工作流执行进程，稳定执行器身份，明确应用版本。API 和执行代码先按模块划分。跨机自动接管及数据库高可用是额外验收项。[DBOS 恢复文档](https://docs.dbos.dev/production/workflow-recovery)区分单机自恢复和分布式恢复。
- **自托管成本。** 以每任务实际内存峰值、CPU 时间、工作副本和保存点占用、冷启动与回收延时估算容量。限制同时执行的模型请求和虚机数量，等待中的父任务释放这些资源。避免给父子共用的 DBOS 工作流队列设置会被等待占满的并发上限，参见[单名额实测](collaboration-recovery-20261219.md)。
- **暂缓投入。** 不新增一个持久化调度器、自研 Agent 循环、常驻沙盒助手或多后端路由。优先观察单份成果的交付成本、卡在待核实的比例、重复操作次数、停止后仍写入的次数，以及从进程重启到用户可继续操作的时间。
