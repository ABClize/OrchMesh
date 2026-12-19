# OrchMesh 沙盒重构实施计划

2026-12-18 · 任务和工具边界已定，挂载与回收待验收 · 当前代码 `475e08f`

**一个 Task 按需使用一个 CubeSandbox 沙盒。** 同一个任务里运行 20 次 Python，正常情况下只创建一台微虚拟机。普通聊天、仅查阅已绑定的 Skill、仅调用 MCP 均创建 0 台。Docker 仍可部署项目和数据库。切换后，Cube 不可用时暂停工作区操作和代码执行，禁止回退到 Docker 或宿主机。

首次获准访问工作区或运行命令时创建实例。`read`、`write`、`edit`、`glob`、`grep` 和 `run_command` 在同一台 Cube 操作工作文件。新任务不再提供 `request_execution` 或 `bash`。平台继续负责工具授权、受控导入与交付。详见[六个工具的源码对照](../research/dsh-six-tools-cube-sdk-20261218.md)。

**工作文件归主对话，实例归 Task。** [状态机与故障恢复提案](../architecture/task-recovery-and-sandbox-state.md)建议先测每台实例独立的可写目录，经原生 `host-mount` 映射为 `/workspace`，后续任务从已确认版本创建副本。原目录顺序直挂保留为对照，要求能证明旧写权已释放。此项仍待选定，详见[挂载方案与交接条件](../research/cubesandbox-workspace-persistence-20261218.md)和[托管卷驱动对照](../research/cube-volume-storage-evidence-20261218.md)。

**平台重启后先找回 Task 原有的 Cube。** DBOS 恢复工作流，平台保存实例绑定、私有凭据引用和已发操作。结果不明的命令不重发。换机前要确认旧实例无法继续写入。详见[接管流程与 DBOS 中断实验](../research/cubesandbox-dbos-lifecycle-20261218.md)和[节点退出与回收证据](../research/cubesandbox-exit-evidence-20261218.md)。

## 实施清单

运行时选型另见 [Pydantic AI、Harness 与 DBOS 的替换验证](../research/pydantic-orchmesh-design-20261218.md) 和[站内协作、状态与沙盒选型](../research/internal-collaboration-and-sandbox-20261218.md)。下文的 DSH Worker 路线仍是现有基线。若采用替代方案，先验证真实业务表上的会话提交和接管，再将六个工具接入同一台 Cube。

Task 生命周期以[新的八状态转换表](../architecture/task-state-machine.md)为准。第一轮先做 P0 和 P1。用真实任务把读文件、执行、重连和回收跑通，再拆现有引擎。每项勾选以验收结果为准。

- [ ] **P0　记录现有行为。** 准备普通聊天、读 Skill、等待回答、并行子任务和历史文件样本。记录任务 ID、会话 ID、文件摘要和工具调用次数，作为迁移前后的对照。
- [ ] **P0　收拢 Task 状态写入。** 按八种状态和十二条边做回归，取消按根任务 ID 裁决，收尾确认前保持取消中。删除按活动状态直接判断可执行、可答题的逻辑。
- [ ] **P0　让 DBOS 统一等待。** 原生提问结束当前 Turn 并关闭 Worker，平台按等待编号验证答案，DBOS 唤醒原工作流。验证即时回答、连续提问、旧通知、超时与取消竞争后删除在线轮询。
- [ ] **P0　验证多智能体等待与接管。** 按[持久执行对照实验](../research/durable-agent-patterns-20261218.md)接通真实 A2A 委派。对同一组子任务先等任一，再等全部。按等待编号续接，模拟回答提交后与子任务交付后中断，验证不漏唤醒、不重复交付。按根任务列出受管工作流，验证停止覆盖独立入队的子任务。
- [ ] **P0　补两条故障回归。** A2A 同步失败时保留已成功的任务和成果。保存用户答案与通知 DBOS 必须同时提交或同时回滚。在真实 PostgreSQL 中分别验证，再调整工作流。
- [ ] **P1　验证真实微虚拟机的创建和交接。** 在隔离的 KVM 节点接通 CubeSandbox 和 DSH。先测纯 Skill 查阅零实例、首次工作区访问分配一台、六工具复用、连续运行 20 次命令、取消和 Worker 重连。再测 A 销毁后 B 在同一路径读回旧文件。模拟创建成功却没收到响应、删除时节点失联，确认不会重复创建或让两个实例同时写文件。
- [ ] **P1　核实故障后的写入权限。** 先不改 Cube 源码，在测试节点对照 Cubelet 进程记录、实际挂载和持续写入的测试文件。对比正常删除、节点记录消失、迟到的创建和同 ID 重启。分别记录进程退出、文件保存和资源回收。未能排除旧写入者时，禁止把原目录交给新实例。
- [ ] **P1　验证文件版本能否可靠提交。** 用隔离目录复现迟到写入、复制中断、版本冲突和停止与发布竞争。验证多文件保存点，测量大目录准备、封存和恢复耗时以及峰值占用。再确定是否接受独立副本的成本。
- [ ] **P2　把文件从沙盒管理代码中拆出。** 平台负责分配持久目录、导入授权输入、确认写权交接、归档正式成果。验收时销毁实例，再用新任务修改旧脚本，核对第一次交付的下载内容不变。
- [ ] **P3　重写沙盒管理，拆分任务引擎。** 在 PostgreSQL 中记录任务绑定的实例、工作区和操作进度。让 DBOS 接管后能找到原实例。旧实例状态不明时阻止新的写入者进入。
- [ ] **P4　验证故障和停止。** 重跑 API 与 PostgreSQL 中断演练，补测 Cube 不可达、父子任务并发、磁盘耗尽和取消。面板能分别显示停止请求、进程退出和资源回收。
- [ ] **P5　正式切换。** 等旧执行任务结束，校验历史文件与授权，删除 Docker 任务执行代码。应用拿不到 Docker socket 时也能完成一次真实模型任务，浏览器能下载前后两版成果。
- [ ] **P6　按需优化。** 先测等待消耗的内存和时间，再决定是否支持暂停与唤醒。跨节点恢复另行验证，首版只承诺同机恢复。

## 架构图里，谁做什么

详见 [Engine 职责审视与故障验证](../architecture/task-execution-boundaries.md)。下图把工作流和执行它的 DBOS 画在一起，后续可以拆掉现有 Engine 大类。

图中箭头表示谁调用谁，或谁读写哪份数据。任务协调、沙盒管理和文件管理可以放在同一个 Python 后端里。DSH Worker 是后端启动的 Node 进程，微虚拟机是实际运行用户代码的地方。

```mermaid
flowchart TB
  E[DBOS 执行 OrchMesh 工作流]
  E -->|启动并传入任务信息| D[DSH Worker]
  E -->|恢复和回收| S[TaskSandbox 沙盒管理]
  D -->|请求六个工作区工具| S
  E -->|准备输入和保存交付物| F[平台文件管理]
  D -->|读写对话和工具记录| H[(DSH Session)]
  S -->|经 Cube SDK 管理实例和执行工具| V[任务微虚拟机]
  S -->|核对持有者和已发操作| B[(PostgreSQL 中的任务绑定与操作记录)]
  F -->|从已保存版本准备副本| W[实例独立工作目录]
  V -->|读写挂载的工作目录| W
  W -->|平台核验后封存| R[(对话已保存版本)]
  R -->|下次只读来源| F
  F -->|保存独立副本| A[(正式成果)]
```

建议沿用现有 Worker 请求通道。DSH 决定调用哪个工具，平台在派发前确认 Task 仍有权操作这台 Cube，写入或执行前先登记操作。这样可以在接管时拒绝旧 Worker 的新请求。已经发出的命令要单独核对。

### 用两次请求读懂这张图

**第一次请求「分析销售表，按月画图」。**

1. DBOS 启动任务 A。OrchMesh 核对账号、附件和工具权限，启动 DSH Worker。
2. 首次查找工作文件时，平台核实任务允许执行，从已保存版本准备独立目录，导入获准的 Excel 副本。TaskSandbox 申请微虚拟机 A，把该目录挂到 `/workspace`。
3. 模型通过 `write` 写入脚本，再调用 `run_command` 运行 `plot.py`。脚本第一次报错，模型根据错误改好再跑，仍然用微虚拟机 A。
4. DSH 把对话、工具调用和结果记进 Session。平台核实保存点，封存工作文件并独立归档 `sales.png`，提交结果后请求回收 A。新任务不会复用 A 的可写目录。

**第二次请求「改成按季度画，再给我一份」。**

第一次任务已完成，所以这是新任务 B。DSH 从原 Session 读到之前的要求。新微虚拟机 B 在自己的副本里读到上次保存的 Excel 和 `plot.py`。第二次交付会生成独立成果，第一次的链接依然能下载月度图。如果只是回答任务 A 尚在等待的问题，就继续 A。

| 你想找什么 | 去哪里找 | 谁负责 |
| --- | --- | --- |
| 上次要求按月统计，工具报过什么错 | DSH Session | DSH 记录历史，平台保存会话绑定和任务对应的记录范围 |
| 上次写的脚本和中间表 | 持久工作区 | 平台按账号和主对话管理。子任务和历史分支有独立目录 |
| 第一次发给用户的月度图 | 正式成果 | 平台独立保存，下载时校验用户权限 |
| 任务现在还在等谁，服务重启后从哪继续 | 业务 Task 和 DBOS 工作流 | OrchMesh 记录业务状态，DBOS 负责调度和接管 |
| 哪台机器在运行脚本，能否回收 | Task 与 Cube 实例的绑定 | TaskSandbox 核对实例身份、状态和退出证据 |

## 当前代码和目标的差距

当前已有按 Task 复用 Docker 容器的行为。图里的任务执行协调对应现有 [Engine](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L610-L730)。计划把 [Sandboxes](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sandbox.py#L41-L95) 管的目录和实例分开，把 Docker 执行路径换成 Cube。DSH 已经由 [Worker 装配会话持久化](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-worker.mjs#L109-L118)，并在[恢复会话](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-session.mjs#L72-L103)时读取历史。Session 不挂进微虚拟机。

详细依据见 [CubeSandbox 源码审视、模块拆分和故障验收矩阵](../research/cubesandbox-task-refactor-20261218.md)与[当前工作区生命周期](task-workspace-lifecycle.md)。
