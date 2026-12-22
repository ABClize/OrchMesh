# OrchMesh V2 技术栈与耦合审视

2026-12-21 · 基线 `b1f4b5f` · [运行架构](../architecture/agent-platform-v2.md) · [验收范围](../development/task-runtime-v2.md) · [第一项专题](task-workflow-agent-run-20261221.md)

**判断。** 现有系统是一个模块化单体。接下来最值得减的是同一条业务规则需要多少地方理解和修改。优先把工作归属、协作、恢复分别讲清楚，再决定源码能删多少。以下为审视记录与建议，实际运行约束仍以架构和验收文档为准。

**2026-12-22 进展**　第 4 项已落地。聊天直接使用 assistant-ui，消息归属和工具回执由服务端确定。第 5 项已落地[工作区恢复、并行回收与紧急撤权](../development/task-runtime-v2.md#紧急撤权与沙盒回收)，无引用文件仅离线盘点。第 6 项完成聊天侧的重连、跨窗口发现和故障演练。下文保留原调研基线。见[当前架构](../architecture/agent-platform-v2.md#聊天与运行时同步)和[验收记录](../development/task-runtime-v2.md#聊天同步与断线恢复)。

## 用一份报价表理解技术栈

用户让主助手分别查库存和价格，库存助手需要确认地区。第二天用户在手机上回答，主助手领回结果，运行脚本交付报价表。

| 路径 | 当前技术与入口 | 负责的事情和主要依赖 |
| --- | --- | --- |
| 发消息、回答、看进度 | React 19、TypeScript 5.9、Vite 8、Tailwind 4、Radix、Affect UI、[assistant-ui](../../apps/web/src/features/chat/Chat.tsx)、Lexical、Streamdown | 编辑、消息和工具渲染。TanStack Query 取服务端数据，Zustand 存界面状态，Dagre 布局协作图。OpenAPI 类型约束 HTTP，SSE 传变化 |
| 受理、发布、权限 | Python 3.12+、[FastAPI / Uvicorn](../../apps/server/src/orchmesh/main.py) | 账号与对话归属、发布不可变版本、谁能委派、答题、停止和下载。API 与执行端在同一进程 |
| 受理后不会漏派 | PostgreSQL 16、[SQLAlchemy](../../apps/server/src/orchmesh/storage.py)、Alembic、asyncpg、psycopg、[DBOS 3.9.0](../../apps/server/src/orchmesh/platform/dispatch.py) | 业务表加锁与唯一约束，任务和入队、答案和通知分别同事务提交。DBOS 领取、等待、重放。知识检索也用 PostgreSQL |
| 助手决定下一步 | [Pydantic AI 2.83.0](../../apps/server/src/orchmesh/platform/agent.py)、[模型适配](../../apps/server/src/orchmesh/models.py)、[FastMCP](../../apps/server/src/orchmesh/platform/remote_tools.py) | 按冻结的版本和授权装配模型、Skill、工具目录。模型与工具循环、搜索工具、延迟返回和预算由框架执行。MCP 与网页访问走平台 |
| 中途离开再回来 | [Harness 0.83.0](../../apps/server/src/orchmesh/platform/history.py)、[业务待办](../../apps/server/src/orchmesh/platform/pauses.py) | Harness 存消息和会话分支。平台确定分支起点、回答权限和提交时机。历史与待办使用同一业务事务 |
| 写表格、交文件 | Harness Workspace、[BoxLite 0.10.8](../../apps/server/src/orchmesh/platform/boxes.py)、Linux/KVM、[本机文件存储](../../apps/server/src/orchmesh/platform/artifacts.py) | 只查绑定 Skill 可不开 VM。任务按需使用至多一台活动 VM，进入持久等待前封存退出，恢复时可新建。子任务独立，领取后按授权读成果。重启只恢复已保存文件 |
| 启动与运维 | [Compose](../../compose.yaml)、[镜像构建](../../deploy/sandbox.Dockerfile)、[Makefile](../../Makefile) | Docker 启动数据库、构建虚拟机所用 OCI 文件系统。Agent 命令在自托管 VM 内执行。备份必须覆盖数据库和文件目录 |

依赖基线见 [Python 清单](../../apps/server/pyproject.toml) 和 [Web 清单](../../apps/web/package.json)。当前执行链已移除 DSH Worker、内部 A2A、SSH 和逐命令 Docker 执行。CubeSandbox 是早期调研路线，V2 已接入 BoxLite。Pi 仍参与界面消息转换。

## 耦合在哪里

按 `apps/server/src/orchmesh` 的 Python AST 统计直接导入者，每个文件对同一目标只计一次。排除 `resources`、`legacy`、`import_legacy.py`，包含函数内延迟导入与类型检查导入，样本 58 个文件，其中 `platform` 38 个。该指标说明依赖分布，不衡量复杂度或运行频率。

| 依赖 | 文件数 | 应如何解读 |
| --- | ---: | --- |
| `storage` / SQLAlchemy / 直接导入 `Task` | 40 / 35 / 21 | 共享数据库很广。查询页面直接读投影成本低，若每个写入者都得懂所有权和版本规则，改动成本就高 |
| FastAPI | 24 | 其中 17 个在 `platform`，包含业务函数抛 `HTTPException` 的情况。工具或后台工作流也要理解 HTTP 语义 |
| Pydantic AI / Harness | 14 / 7 | 集中在智能体、上下文、工具、历史与消息投影。业务协作规则可以独立于模型框架测试 |
| 直接导入 `dbos` / `boxlite` | 2 / 2 | DBOS 还经 `DBOSDurability` 接入。少量导入掩盖了重放顺序、数据库事务、VM 退出证明等行为依赖 |
| `coordination` / `operations` | 11 / 8 | 工具授权、任务认领和操作回执相互关联。两个模块还存在函数内反向引用，调整时先区分授权检查和实际写入 |

### 优先审视的问题

1. **任务职责分散。** [任务主表](../../apps/server/src/orchmesh/storage.py) 已缩至 17 列，`status` 由事实推导。但 `platform` 中 12 个文件出现 `execution_spec`，写入处有 [ExecutionSpec](../../apps/server/src/orchmesh/platform/admission.py) 校验，多处读取仍依赖字典形状。暂停、停止和重放还有不同身份与期限。先测 Task、Workflow 和 Agent Run 是否提供同一种结果，再收拢写入规则。
2. **协作与恢复互相影响。** [委派](../../apps/server/src/orchmesh/platform/coordination.py)、[待办](../../apps/server/src/orchmesh/platform/pauses.py)、[收尾](../../apps/server/src/orchmesh/platform/lifecycle.py)、[工作流](../../apps/server/src/orchmesh/platform/durable.py) 共同决定谁能继续。共用一份报价结果时，创建树、等待关系和读取授权不同。应以复用、取消、跨进程重放来判断能否采用官方子任务能力。
3. **聊天链路多一次格式转换。** [后端](../../apps/server/src/orchmesh/platform/transcript.py) 把 Pydantic 消息转为 Pi 格式，[前端](../../apps/web/src/features/chat/store.ts) 再投影为 assistant-ui 消息，并解析 `pi-msg:` 和 `pi-step:` 找回任务归属。升级转换库可能影响引用、工具分组和任务定位。评估直接投影，先固定流式预览与提交历史的一致性样例。
4. **活动提示依赖本机。** [Tasks](../../apps/server/src/orchmesh/platform/tasks.py) 与[进程绑定](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/runtime.py) 持有运行名额、活动集合、预览等。[观察接口](../../apps/server/src/orchmesh/platform/observation.py) 混合读取内存和数据库。[主入口](../../apps/server/src/orchmesh/main.py) 用目录锁，部分 SSE 靠每 0.3 秒或 1 秒重查。单进程可接受，跨副本观察和停止尚无保证。尤其要注意停止确认也读取 `active_runs`。先测空闲连接开销、重连和重启，不急于引入消息中间件。
5. **文件与执行的生命周期不同。** [沙盒管理](../../apps/server/src/orchmesh/platform/sandboxes.py) 涉及配额、实例、未确认操作、快照和退出核实。VM 已退出、工作区可恢复、成果已授权是三个判定。不要让一次框架清理回调同时决定三者。
6. **业务错误和传输协议混用。** 从既被 HTTP 又被工具调用的入口开始收拢业务拒绝原因，例如重复委派、无权领取、旧轮次回答。HTTP 状态码和模型可读提示各自在边界转换。只处理确有多个调用方的路径。

### 哪些耦合有价值

受理与入队、答案与通知、会话新增与暂停或结局都要一起成功或一起回滚。拆成独立服务会重新引入跨系统一致性问题。工作流重放要求稳定的步骤顺序，版本发布要核对仍在等待的任务。没有保留历史结构的要求，也要保证进行中的工作不会丢失或重复产生外部影响。

## 研究顺序与验收问题

当前完成情况、代码版本和后续验收见[运行时重构交接与待办](../development/runtime-refactor-handoff.md)。

| 顺序 | 先回答的问题 | 用什么判断能否删减 |
| --- | --- | --- |
| 1 | [Task、Workflow、Agent Run](task-workflow-agent-run-20261221.md) 各代表什么 | 等待、失败、恢复后对业务结果的解释是否一致 |
| 2 | [多个助手复用、委派和收尾能交给官方子任务吗](collaboration-model-20261221.md) | 同目标两次委派只执行一次，结果授权隔离，等待可以解除 |
| 3 | Harness 的会话、提问和工作区还能接管哪些代码 | 回答可跨设备，恢复不重复工具，旧分支保持原样 |
| 4 | 聊天能否去掉 Pi 转换 | 相同记录的消息、任务归属、工具、引用和预览均一致 |
| 5 | 工作区持久化和回收能否简化 | 未确认退出不会有第二个写者，交付版本不可变 |
| 6 | 页面与活动状态需要多实时 | 断线可重建，进程重启不会误导用户，测量查询次数 |
| 7 | 数据与传输层在哪里分开 | 更改一条规则只改一处，权限、事务和工具提示均有测试 |

本轮重构以单机、单服务进程为范围。以上顺序是建议。没有增加新的执行器、服务或数据库结构。
