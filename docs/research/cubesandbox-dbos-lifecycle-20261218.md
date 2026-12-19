# DBOS 接管 Task 时怎样接回 Cube，什么时候可以重新挂载工作区

2026-12-18 · OrchMesh `475e08f` · [CubeSandbox v0.9.0](https://github.com/TencentCloud/CubeSandbox/tree/2e20c5e33cfc72febb80987eec03efe5af328c34) · [DBOS Python 3.3.0](https://github.com/dbos-inc/dbos-transact-py/tree/61426cb95bcd749dd18137b4eb483d02b9975d7d) · 源码研究和隔离实验，运行代码尚未切换

**平台重启后优先接回同一台 Cube。换机是单独的决定。** DBOS 从原工作流恢复到需要执行的步骤。OrchMesh 按 Task 找回实例，核对原持有者和未完成的操作。DSH 按原会话区间继续。宣告执行已停止前，先确认旧实例已退出。把原目录交给另一台机器前，还要确认在途写入已处理，旧实例不会重新获得写权。

**只靠当前 SDK，能在已保存凭据、任务归属清晰且没有未决操作时恢复原连接。不能在任意故障下证明旧实例完全退出。** 对[对话目录直挂方案](cubesandbox-workspace-persistence-20261218.md)，建议将可靠退出证据列为上线前置条件。在只允许 SDK 的约束下，证据不足时保留原占用并暂停写入。需要无人值守交接时，首选验证可信节点的退出回执，明确列为 SDK 外扩展。

## 一次任务怎样走

```mermaid
flowchart TD
  S["首次工作区操作或 DBOS 恢复"] --> T{"任务仍允许执行？"}
  T -->|已停止或仅需收尾| K["禁止新操作，只核对和清理"]
  T -->|允许| B{"有持久绑定？"}
  B -->|从未发出创建，目录可用| C["先登记，再创建并保管访问凭据"]
  B -->|有完整实例 ID| R["查询原实例和未决操作"]
  B -->|创建结果不明| H["保留占用，等待核实"]
  C --> R
  R -->|身份权限有效，无未决写入| U["接回原 Cube 和 DSH Session"]
  R -->|失联或命令去向不明| H
  U -->|停止或终态| K
  K --> E{"已证实旧实例退出且写入结清？"}
  E -->|否| H
  E -->|是| F["核验归档，释放目录，允许下个 Task"]
```

A 在运行 `plot.py` 时 API 崩溃。进程被拉起后，同一工作流可能再次进入 `run_session`。若脚本结果已保存，读取结果并继续。若已有发送记录却没有结果，先检查，禁止再次运行。即使还能读到 `plot.py`，也不能推断脚本之前有没有运行完。

## 一、DBOS 实际恢复到哪里

1. [FastAPI lifespan](../../apps/server/src/orchmesh/main.py#L120-L137)先取得数据目录中的 `runtime.lock`。[Engine.start](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L206-L224)先调用 `reclaim_terminal()`，再启动 DBOS、注册 `agent-tasks`。因此清理逻辑会在工作流恢复前运行，必须能独立核对实例。保留这个文件锁，部署时保证所有本机副本看到同一个锁文件。
2. [业务 Task 与工作流同事务入队](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L510-L545)，`workflow_id = task_id`。当前[业务表](../../apps/server/src/orchmesh/storage.py#L202-L231)只有执行开关、Session 范围和清理时间，没有 Cube 实例绑定。仅凭 `Task.sandbox = true` 无法找到旧机器。
3. 本项目未配置 Conductor。DBOS 的[执行器 ID 默认 local，可被环境或配置覆盖](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_dbos.py#L516-L529)。[启动时](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_dbos.py#L704-L723)按[执行器、应用版本和应用名筛选 PENDING](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_sys_db.py#L2621-L2644)，[交还队列](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_recovery.py#L14-L46)并[清空旧执行所有权](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_sys_db.py#L4715-L4748)，再由[队列领取](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_sys_db.py#L4472-L4507)。同机恢复需保持 `orchmesh`、`agent-platform-v1`、执行器身份、数据库和队列配置匹配。服务必须由进程管理器拉起。换执行器或版本不会自动接走指定旧执行器的所有 PENDING 任务。
4. [execute_task](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L163-L189)会重新走控制逻辑。DBOS 按[工作流 ID、步骤序号和函数名](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_sys_db.py#L2951-L3017)检查记录，[已保存的结果或异常直接复用](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_core.py#L2305-L2356)。[run_session](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L56-L65)包住一段 Agent 执行，内部可能发出多次工具请求。进程崩溃时没有检查点的步骤可以重进。`ChildProcessError` 的最多 3 次尝试属于另一条路径。变更步骤顺序前应排空旧工作流或保留旧代码处理原版本。
5. DBOS 在写步骤结果时[检查当前 owner_xid](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_sys_db.py#L2701-L2748)。这能拦截过期的 DBOS 结果，已经发给 Cube 的请求不会因此撤销。不要使用 DBOS 私有字段充当实例凭据或写权证明。
6. [DSH 按 Session ID 打开或建立会话](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-session.mjs#L72-L103)，平台[核对起始序号](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L945-L970)。[恢复分支](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-session.mjs#L284-L325)区分已结算错误、正常结束和未完成工作。未完成的 Turn 可能触发模型继续推理，必须在重新给出写工具之前处理未决操作。新一轮模型可能换一个 call ID 重提同一件事。

### 本地故障实验

使用仓库的[临时 PostgreSQL 16.10 创建和删除逻辑](../../scripts/acceptance/platform_recovery.py#L34-L77)，直接启动真实的 Engine.start、DBOS 队列、execute_task、run_session、publish 和业务表。替换 Engine.run 与沙盒释放动作，通过单独提交的测试行模拟外部操作。没有启动产品 FastAPI、DSH、模型或 Cube。Docker 只运行 PostgreSQL。故障注入只针对实验子进程。

| 场景 | 实际观测 | 对设计的影响 |
| --- | --- | --- |
| 完成外部操作，在步骤落库前强杀进程 | 5 个工作流为 PENDING，另一个为 CANCELLED。未加保护的模拟操作发生 **2 次** | 在工具发出前保存操作意图。DBOS 检查点覆盖不了远端成功与本地提交之间的窗口 |
| 已经记录模拟实例 A 的绑定 | 步骤进入 2 次，创建 1 次，按记录复用 1 次 | 接管逻辑必须先查绑定。复用是探针显式实现的行为 |
| 创建或命令已发送，回执缺失 | 两种情况都只发 1 次，各拦截 1 次 | 探针主动阻止重发。实际项目还没有这层防护 |
| run_session 已保存，publish 已提交业务终态，在释放中强杀 | run_session 只执行 1 次，模拟 release 进入 2 次，业务 revision 从 0 到 2 | 清理可能重复。按 Task、代次及会话终点去重发布，旧回调不能释放新持有者 |
| 更换 executor ID 后再换回 | 其他执行器未接走 5 个 PENDING，但其启动清理已重进 release。恢复原执行器后各自尝试计数为 2 | 启动清理与 DBOS 工作流接管是独立入口 |
| 直接取消可抢占的 DBOS 工作流 | 本地步骤 finally 执行，重启后仍 CANCELLED，步骤只进 1 次 | 只证明本地控制流终止，远端命令需另验 |
| 刻意绕过 FastAPI 单实例锁，两个运行时使用同一个 executor ID | 第一次调用仍被阻塞时，同一工作流再次进入。第二次提交 SUCCESS 后，第一次仍能产生模拟外部写入 | 严禁把相同 executor ID 当作互斥。这个实验直接调用 Engine，不能据此宣称正常单机部署会双跑 |

[DBOS 探针](../../.scratch/cube-sdk-execution/probes/recover_dbos.py)的阻塞点只用于观察重放，产品应持久记录待核实原因并由现有 DBOS 等待机制唤醒，不能无限占用 Worker。

## 二、按 Task 接回原沙盒

### 只存沙盒 ID 还不够

- **实例身份。** [详情响应](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L349-L388)包含完整 ID、模板、`clientID`（来自节点 ID）、标签、挂载和可选 `restartStatus`。使用精确 ID。节点缺少启动时间时服务端可以用当前时间补值，不能用 `startedAt` 作实例指纹。[自动重启会复用 ID 并丢弃内存](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docs/zh/guide/lifecycle.md#L190-L201)，[重启计数可以重置](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/services/cubebox/restart.go#L321-L334)。不要把 ID 相同、计数为零当作原进程还在的充分证据。
- **凭据。** 对限制公共访问的沙盒，创建响应带[一次交付的访问令牌](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/python/cubesandbox/sandbox.py#L195-L209)。[CubeProxy 检查请求头](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeProxy/lua/sandbox_backend.lua#L28-L45)。[connect 会在暂停时尝试恢复](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L715-L750)，[没有补发原令牌](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L780-L799)，也不能作为无副作用的存活探测。接管前先读状态，禁止自动唤醒停止中的实例。
- **可达性。** [Node isRunning](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/sandbox.ts#L870-L910)对暂停、详情 404、网络异常和部分代理错误都能返回 false。[状态 unknown](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L2070-L2086)也涵盖退出和读不到状态的情形。两者都不能直接触发重新创建。
- **挂载。** [公开挂载信息](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L1823-L1841)只给逻辑名、目标路径、读写位。比较绑定清单，受控探针核对工作区标记与权限，主机侧核实实际源目录。普通文件标记能辅助发现误挂，不能充当防伪证明。
- **命令。** [普通 commands.run](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/commands.ts#L228-L282)没有给调用方可跨连接查询完成结果的持久句柄。[进程与请求的生命周期不同](cubesandbox-sdk-vs-dsh-ssh-20261218.md#L37-L42)。原沙盒可用，不代表上一条命令已经结束或结果可取回。

### 建议持久记录两类事实

| 记录 | 建议内容 | 什么时候提交 |
| --- | --- | --- |
| Task 实例绑定 | owner、工作区标识、Task ID、实例代次、当前控制者代次、创建操作号、完整 Cube ID、节点、模板和挂载摘要、私有凭据引用、停止意图、退出及清理证据 | 创建前先占用，收到响应后保存身份和凭据，再开放工具。重接只变更控制者，换机才变更实例代次 |
| 有外部影响的操作 | Task、DSH Session 区间、稳定调用标识、操作类型、参数摘要、发出时的实例及控制者代次、结果摘要或引用、待核实原因 | 在发请求前登记“可能已经发出”。返回后先保存结果，再交还给 DSH。缺失回执不自动重发 |

可以把绑定放在既有业务模型旁边。按工作区限制同时只能有一条占用记录，含创建中、运行中、停止中和状态不明。操作记录只用于防重复和对账，不复制 DSH 消息，不维护第二套调度队列。唯一键应覆盖原始逻辑调用，不能因为换了 VM 或 Worker 就把原请求当成新的。相同稳定 ID 对应不同参数时应拒绝。同一段未决写入也应阻止换了 call ID 的模型重试。

### 实际接管顺序

1. **先核对业务状态。** 在短事务内锁定 Task 和工作区绑定。若已要求停止、已终态或只缺发布，进入收尾，不启动模型和 VM。先确认旧本地 Worker 已退出或其操作入口已被撤销，再更新控制者代次。原实例代次不变。不要在长网络请求中一直占用行锁。
2. **按持久绑定查原机。** 没有创建意图才走首次创建。有创建意图、没有完整回执时，仅按标签、节点与分配记录对账。列表可能漏掉实例，[Master 内部也可能重试](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/sandbox_run.go#L385-L403)。禁止直接再发 create。找回 ID 却丢失原私有令牌时，先处理受控回收，禁止为连接而开放公共访问。
3. **重新建立数据访问。** 通过可信控制端读取详情，校验完整 ID、节点、操作号、模板、网络、挂载、状态和重启线索。确认仍为目标实例后，从独立密钥存储取回令牌。固定版本允许用[公开 Node 构造器](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/sandbox.ts#L425-L465)和可信配置重建句柄，[SDK 负责携带令牌](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/sandbox.ts#L503-L509)。构造器本身不核实身份，需要实际的只读访问探测。凭据不能进提示词、metadata、DBOS 返回值、DSH Session 或日志。
4. **先处理未决操作，再恢复 DSH。** 已有确定结果时按原调用返回，已有 DSH 结果时不要重复注入。只读请求可在重新核权后重新读取。结果未知的写文件先核对版本、摘要和所有权，命令还可能存在外部副作用，不能仅凭生成了文件就推断成功。证据不足时暂停写操作，通知用户最后确认到哪一步。取回原实例不等于恢复原终端。
5. **统一发出和回收。** 建议沿用[Worker 工具请求通道](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L916-L937)，由可信平台在每次派发前核权并登记，六工具的工作仍在 VM 内完成。管理权限与任务数据权限分离。特别检查 [Python SDK 数据请求附加认证头](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/python/cubesandbox/sandbox.py#L1463-L1486)的部署边界。控制者更换只能阻止旧进程再发新请求，已发出的请求仍需处理。[恢复可能沿用令牌](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/sandbox_resume_pause.go#L1227-L1246)，避免把长期令牌直接交给可独立继续工作的旧进程。

### 如果原沙盒确实已退出

先确认停止原因。用户已停止或任务已结束时只做收尾。若任务仍应继续，在旧写权、安全保存点和所有未决操作均核清后，沿用原 Task、DSH 会话与工作区，给替代实例分配新代次、新操作号和新凭据。恢复的是已保存的文件和进度，内存、后台进程和临时安装不会随之恢复。旧实例退出也无法说明一条已发送的命令是否生效，结果未知时保留待核实状态。

### 连接模拟验证

[Node SDK 探针](../../.scratch/cube-sdk-execution/probes/reconnect_cube.mjs)使用真实 0.9.0 SDK 和禁止外网的 MockAgent。模拟私有 create 返回令牌，connect 只返回身份。新句柄缺少令牌时模拟文件服务返回 403。使用原令牌重建后收到 200，核对了请求头。另覆盖 8 类健康检查，包含正常、暂停、暂停中、详情 404 和四种代理错误，检查 204 删除在 Node 中只返回 undefined。这里验证的是 SDK 发请求与解释响应的行为，服务端分支另由源码核对。

## 三、怎样确认彻底退出

[节点销毁与回收源码核查](cubesandbox-exit-evidence-20261218.md)展开了底层路径。下面的“确认”限定为该 Task 的旧实例及相关运行进程均结束、没有自动复活或迟到分配、不能继续向原工作区写入。磁盘上已写数据是否完整、垃圾目录是否回收成功还要分别核对。

| 看到的信号 | 能证明的范围 | 放行原目录 |
| --- | --- | --- |
| DBOS 已取消、Node Worker 已退出 | 工作流状态或本地进程状态 | 否 |
| 命令结束、代理不通、空闲期限已到 | 一条命令结果、可达性或已到期 | 否 |
| kill 成功、后续 404、列表为空、收到 killed 事件 | 控制面响应或路由视图 | 否 |
| 同一代次的节点运行进程身份已退出 | 对应进程死亡 | 仍需确认已禁止重建、没有在途分配或其他写者、写入已处理 |
| 对应代次的完整节点退出证据、挂载解除、写入处理完毕、控制面已终止旧分配 | 旧执行环境已失去原目录写权，另核验工作文件与归档 | 可以按代次条件释放 |
| 已确认的独立工作副本，旧机无权修改新副本 | 新副本与旧写入隔离 | 只能使用新副本，不能宣称旧机退出 |

### 为什么同步删除也有缺口

[CubeAPI 使用同步删除](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L619-L640)。正常情况下 [Cubelet 在销毁流程等待进程身份退出](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/services/cubebox/destroy.go#L251-L270)，[无法确认时拒绝继续清理](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/services/cubebox/destroy_shim_wait.go#L548-L590)。但 [Master 获取不到节点记录时](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/sandbox_remove.go#L219-L280)存在跳过运行态销毁、继续清理路由的路径。[上层事件](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/sandbox_remove.go#L138-L144)也依赖这次调用。HTTP 204 不能区分走过哪一条分支。不能把所有网络超时都描述成这一故障，触发条件应单独演练。

### 推荐优先实测的最小扩展

保留官方 SDK 创建、工具和删除接口。**第一轮不改 Cube 源码。** 在隔离节点上把 [Cubelet 现有记录与系统进程、实际挂载](cubesandbox-exit-evidence-20261218.md)逐一对照，先验证普通销毁、断联和重启。只读观察能验证已知进程的退出，无法阻止迟到的创建请求。如果现有控制面无法排除迟到分配，再评估由 Cube 封锁旧代次的创建和恢复，并在实际销毁后保留可补查的退出记录。节点核验和上游改动都超出纯 SDK 边界，两者都无需在用户 VM 里自建常驻助手。

- **创建时定身份。** 最晚在开放工具前，把任务代次、完整实例 ID、节点 ID、宿主启动标识和实例的运行进程身份关联起来。进程身份包括 PID 和启动时间，有条件时由节点持有 [pidfd](https://man7.org/linux/man-pages/man2/pidfd_open.2.html) 观察退出。老 PID 已被复用时禁止凭数字操作新进程。核对所有相关进程及挂载，不能仅保存一个主 PID。
- **停止时断开新写入口。** 先持久写入停止意图，阻止模型继续派发、DBOS 自动续接和创建重试。确认没有迟到的创建、恢复或重启，禁止旧控制者继续发请求。停止期间保留工作区独占。原实例还未返回 ID 的创建也须对账，不能仅凭“没有 ID”宣称已回收。
- **节点按身份检查。** 确认同一代运行进程已退出，目录和存储清理没有未决写入。检查应覆盖实际的进程模型和挂载命名空间。[MNT_DETACH](https://man7.org/linux/man-pages/man2/umount.2.html) 可先移除可见挂载，单凭挂载点消失仍不够。节点重启后需要检查是否重建了同一 ID 的实例。
- **持久提交。** 通过可信路径保存并核对节点、实例、代次、操作号、结果、证据时间和未完成项。原请求超时后按同一操作查证。节点下线、清理失败或证据缺失时保持待核实，不发伪成功回执。目录释放使用条件更新，拒绝旧操作释放新持有者。文件未完整提交、归档失败等另行处理，不能把死亡证明换算成文件保存成功。

如果继续坚持只用 SDK，直挂同一目录时**默认无法取得上述整套证明**。不能通过多轮查询、延迟几秒或加数据库锁补足。若业务只要求旧写入影响不到下一份文件，可以评估[独立工作副本和已保存版本](cubesandbox-workspace-persistence-20261218.md#L114-L121)。副本不解决旧实例仍然耗费资源或执行外部操作的问题。

## 四、停止、等待和故障回收的处理建议

| 状况 | 恢复或回收动作 |
| --- | --- |
| 普通脚本失败且进程已结束 | 原地修复，不换 VM。权限和工作区不变 |
| 等待回答或子任务 | Task 保持原绑定，停止发命令。等待可能超过空闲期限，有限续期或在已确认的保存点安全释放。用户回复后先核实绑定 |
| 仅 Worker 退出 | 核对 DSH 写者、已发操作和绑定。确认安全后由同一 Task 重连。父进程死亡对[本地 Node 子进程](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/launch_child.py#L1-L12)的约束无法终止 VM 内进程 |
| 超时、断开、数据库暂不可用 | 暂停新的有副作用请求。恢复连接后核对持久记录。无法确认命令退出时请求销毁，未证实停写前不换机写原目录 |
| 用户停止 | 先显示“正在停止”，停止意图优先于恢复。证据不全显示“停止待确认”。确认执行已结束后可显示“已停止”，清理失败单独显示并重试 |
| 已交付后资源回收失败 | 保留业务结果、独立成果和未清理记录。后续只做幂等清理及投影同步，不重新执行模型或脚本 |
| 节点销毁或磁盘丢失 | 先核对旧节点状态和备份。缺少原目录时不得自动建空目录作为旧任务的恢复结果 |

[当前 stop](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1116-L1155)先写 stopped，再取消 DBOS。DBOS [更新状态与队列](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_sys_db.py#L1203-L1237)，可抢占步骤[轮询取消并取消本地协程](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_core.py#L2138-L2203)，[被抢占不会记录正常步骤结果](https://github.com/dbos-inc/dbos-transact-py/blob/61426cb95bcd749dd18137b4eb483d02b9975d7d/dbos/_core.py#L2305-L2310)。因此改造时把停止意图保存在业务侧，在所有重进点优先检查，并让现有[启动清理](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/task_workspace.py#L94-L106)涵盖停止中、未封存、创建结果不明等绑定。不能依赖已取消工作流自行完成清理，也不能为此再造恢复队列。

首版建议显式配置 `restartPolicy=Never`，模板不启用存活重启探针，禁止自动暂停和恢复。平台独立设置任务硬期限与清理预算。根据[空闲定义](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docs/zh/guide/lifecycle.md#L164-L183)，纯 CPU 计算和控制面 getInfo 不续期，经过映射端口的健康探测反而可能续期。正常执行、等用户和清理失联实例分别设置期限，禁止无限健康检查养活孤儿实例。

## 五、复核与实机验收

本机 dbos 3.3.0 安装目录中的 46 个上游 Python 源文件与固定提交的 Git 对象一致。工作区、会话、续接和生命周期四组现有测试通过 62 项。复现命令在项目根执行。第二条需要构建好固定版本的 SDK 并保留其 undici 依赖。本次从固定源码转译 ESM，使用锁定版本 undici 6.27.0。

```sh
apps/server/.venv/bin/python .scratch/cube-sdk-execution/probes/recover_dbos.py
node .scratch/cube-sdk-execution/probes/reconnect_cube.mjs "$CUBE_SDK_NODE_ENTRY"
```

真实 Cube 尚未部署，本轮没有实机或真实模型验收。建议依次在隔离节点验收以下场景。

1. 运行中杀掉 API，再用同一执行器恢复。核对任务 ID、完整实例 ID、实际节点进程身份、工作区摘要、DSH 输入次数、Cube 实际分配次数和 SDK 创建请求次数。已被接回的原机不应发生二次创建。
2. 让脚本产生一条可计数结果，在请求发出后、结果保存前中断。验证恢复时不重新派发、不通过新 call ID 重发。测试创建回执丢失、私有令牌丢失、代理 503。
3. 分别模拟普通删除、Cubelet 服务重启、节点记录不可识别、旧机器仍在写、回执丢失、挂载清理失败和宿主重启。对照节点真实进程及挂载状态，检查失败路径是否错误放行。
4. 用户在运行中、等待中、恢复中请求停止，随后重启平台。验证不再调用模型、重启 VM 或重复发布，直到取得正确代次的证明才交还目录。
5. A 完成后销毁，B 重挂原目录、修改文件。拒绝迟到的 A 回调，A 的历史下载保持不变。并行委派保持独立。
