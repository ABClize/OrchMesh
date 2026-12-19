# 任务从提交到交付，Engine 还需要做什么

2026-12-18 · 基于 OrchMesh `475e08f`、DBOS 3.3.0、DSH 0.3.0-rc.3 的设计评审。下文区分现状和建议，尚未修改运行逻辑。

**建议取消图上独立的「任务执行协调器」一层。** 保留 OrchMesh 写给 DBOS 执行的工作流，以及连接 DSH 的代码。现在的 `Engine` 是一个 Python 类，里面混合了任务受理、模型配置、进程通信、文件读写和取消处理。把这些职责放回各自模块后，可以删除这个大类。无需新建一个服务来接替它。

## 用一次任务说明

用户说「把我的销售表按月汇总，给我一张图」。执行到一半，Agent 问「退款要扣掉吗？」用户回答「扣掉」。

| 谁在做 | 这次具体做什么 | 哪些事交给别人 |
| --- | --- | --- |
| OrchMesh 的 API | 确认用户、表格、Agent 版本和权限。重复提交同一请求只认一次 | 不决定该写什么 Python |
| DBOS | 可靠地运行 OrchMesh 定义的任务步骤，记录已完成的步骤，支持等待和重启接管 | 不解释表格、会话和工具记录 |
| OrchMesh 的工作流 | 调用一次 DSH 执行，收到阶段结果后决定等回答、继续同一 Task 或提交成果 | 不逐次决定模型要调用哪个工具 |
| DSH Worker | 调模型，发起提问，拿到答案后写脚本、执行、检查结果，保存 Session | 不负责判定用户能下载谁的文件 |
| 沙盒与平台文件管理 | 沙盒运行脚本，平台保管工作文件和月度图的独立副本 | 释放沙盒不会删除交付物 |

如果问题已经回答，服务恰好重启，DBOS 能找回任务步骤，DSH 能找到对应的工具调用。OrchMesh 仍要把这个人的回答送给正确的任务和问题，确认哪台机器能继续写表格，以及哪个文件可以交付。这就是必须保留的业务代码。

### 建议的架构图

```mermaid
flowchart TB
  A[OrchMesh API] -->|受理任务并入队| W[DBOS 执行 OrchMesh 工作流]
  W -->|启动或恢复执行| D[DSH Worker]
  W -->|按需申请和回收| M[沙盒管理]
  W -->|授权输入和登记成果| F[平台文件管理]
  D -->|读写会话和工具记录| H[(DSH Session)]
  D -->|请求六个工作区工具| M
  M -->|核权并通过 Cube SDK 调用| V[任务微虚拟机]
  F -->|从已保存版本准备目录| P[实例独立工作目录]
  V -->|读写授权目录| P
  F -->|核验并独立保存| R[(工作文件版本与正式成果)]
```

图里每个框代表一项职责。Python 后端可以在一个进程里完成受理、工作流和资源管理。Node Worker 运行 DSH。当前执行环境仍为 Docker，图中的 Cube 是迁移目标。首次访问工作区或运行命令时才创建实例。建议平台核权后派发工具，避免旧 Worker 在接管后继续发送命令。业务裁决见[Task 状态机](task-state-machine.md)，工作副本见[故障恢复提案](task-recovery-and-sandbox-state.md)，另见[目录直挂条件](../research/cubesandbox-workspace-persistence-20261218.md)和[DBOS 接管与实例回收](../research/cubesandbox-dbos-lifecycle-20261218.md)。

## 哪些是真重复

### 可以先删或合并

| 位置 | 处理建议 |
| --- | --- |
| [Engine 的 SETTLED](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L45-L46) 和 [TaskWorkspaces 的 TERMINAL](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/task_workspace.py#L18) | 两个列表完全相同，提取到任务状态定义。保留回收额外要求，包括会话已封存、无写入者、成果已校验。 |
| [协议层的单条等待包装](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L222-L228)和[补查全部子任务的默认分支](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L516-L551) | 当前运行路径只调用批量接口，恢复时明确传 `include_children=False`。先把仅依赖这两个入口的测试改为验证真实调用路径，再删包装和多余开关。保留[完成前检查未结束子任务](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1017-L1039)，它用于防止父任务提前结束。 |
| [未接入执行路径的配置](../../apps/server/src/orchmesh/config.py#L114-L119) | 清理旧的 `runtime_idle_seconds`，先标记废弃。对 `max_active_runs`、`sandbox_idle_seconds` 明确是否实施，未生效前不把它们写成保障。现有 `run_timeout` 确实生效。 |
| [Worker 的结束原因判定](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-session.mjs#L332-L360)与[Python 的二次判断](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1012-L1016) | 两边的枚举已不同，Worker 还处理 blocked。让 Worker 统一解释 DSH 原因，Python 校验返回结构、处理进程异常及业务后置条件。未知结束原因先核实，保留失败信息脱敏。 |

### 更值得优先修的两处职责冲突

**一、执行已成功，给协作方同步状态失败，却能把任务改成失败。** [publish](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L125-L136)先提交终态，再调用 [A2A 状态同步](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L163-L220)。[工作流](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L139-L173)把执行和同步异常一起交给 `mark_failed`，它只排除了 stopped。

在临时数据库中用合成的已完成结果，令第一次 A2A 存储读取抛出连接错误。两次同步读取到的业务状态依次为 `completed` 和 `failed`，两次会话结束位置都是 10，最终仍能读到助手回复。这个实验调用真实业务函数，绕过 DBOS 装饰器，用替身模拟执行结果和 A2A 故障。

建议将「提交执行结果」和「同步 A2A」分成可单独重试的操作。已提交的成功结果不被后续同步错误覆盖。同步失败时保留待同步状态，按原任务补发，父任务仍能区分“工作已完成”和“结果暂不可取”。同时收紧失败更新条件，防止取消、成功和迟到异常互相覆盖。

**二、一个用户回答要走两条通道。** [回答接口](../../apps/server/src/orchmesh/main.py#L602-L659)先提交 Answer，再发 DBOS 消息。[在线 Worker](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1080-L1114)每隔 0.2 秒查一次 Answer。若 Worker 已交回问题，才轮到[工作流等待消息](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L175-L189)。这是两个阶段，不能直接删掉其中一个。

用测试应用在发送消息处注入连接异常，观察到 Answer 已提交，请求报错。重交相同答案返回 200 并再次尝试通知。这个实验说明两次写入之间有故障窗口，不能由此推断回答一定丢失。

建议分两步改。先沿用[任务入队的事务模式](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L528-L543)，在同一 PostgreSQL 数据库中用 [DBOSClient.send_in_transaction](https://github.com/dbos-inc/dbos-transact-py/blob/3.3.0/dbos/_client.py#L655-L684) 原子提交 Answer 和通知，保持问题 ID 去重。再用原型验证 DSH 原生问题能否安全结束当前执行段、交给工作流等回答。只有即时回答、重启、连续提问、迟到和超时竞争都通过，才删轮询。DBOS 的 [recv_async](https://github.com/dbos-inc/dbos-transact-py/blob/3.3.0/dbos/_dbos.py#L1788-L1811)需要工作流上下文，不能直接塞进处理工具的协程。

### 看起来重复，实际要保留

- **两层循环。** [execute_task](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L163-L189)跨执行段处理任务；[DSH](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-session.mjs#L242-L318)在一次执行中驱动模型和工具。运行 20 次 Python 不需要 20 个 DBOS 步骤。启动执行能力、等回答和崩溃恢复才可能跨段。
- **两处重读会话。** Worker 返回结果后，退出时仍可能写入事件。[现有测试](../../apps/server/tests/test_session_lifecycle.py#L101-L163)专门模拟结束位置从 10 变为 11。保留退出后核对。可以优化的是 [Worker 回传整段 events](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-session.mjs#L316-L360)和 [DBOS 保存步骤返回值](https://github.com/dbos-inc/dbos-transact-py/blob/3.3.0/dbos/_core.py#L2292-L2323)。先测序列化体积，再考虑只传不可变的会话区间、必要状态和摘要，前提是重放时能读取相同区间。
- **三种记录。** DSH Session 是模型与工具历史，业务 Task 保存身份、状态及展示数据，DBOS 记录工作流步骤。主对话横跨多次 Task，仍要保存每个 Task 的起止位置。界面消息不能拿来替代原生 Session。
- **取消与退出。** DBOS 可以取消工作流，Python 仍须确认 Node 进程和平台工具退出，沙盒管理还须确认远端命令停止。[当前停止逻辑](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1116-L1155)先标记 stopped，建议增加停止中和清理未完成的可见状态。

## DSH 为什么用 SSH

SSH 是 OrchMesh 给 DSH 选择的远程连接方式。Cube API 管理机器；[当前组合](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-remote.mjs#L13-L48)用 DSH 官方 SSH 插件访问机器里的文件、启动进程、收取输出、取消并施加文件限制。模型密钥和 Session 可以继续留在可信服务端。同一个 Worker 内多类工具共享连接，Worker 重启后重新建立连接。断线时远端命令的结果仍需核对。[DSH 官方 SSH 说明](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/ssh/ssh/README.zh.md)

| 方案 | 结论 |
| --- | --- |
| Cube API 管生命周期，DSH SSH 执行工具 | 原有对照方案。要承担模板、主机密钥、私网端口与重连成本。[Cube 的直连端点](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/sdk/python/cubesandbox/sandbox.py#L221-L249)会变化，还要单独验证连接身份。 |
| 用 Cube SDK 替换 SSH | [源码对照和本地实验](../research/cubesandbox-sdk-vs-dsh-ssh-20261218.md)显示 SDK 缺少原进程接口的部分能力。现在优先按六个工作区工具验证 SDK，逐项验收命令停止、断线接管和目录交还。 |
| 整个 DSH Worker 搬进任务微虚拟机 | 目前 Worker 同时持有模型访问能力、MCP 配置和会话存储。直接搬入会改变信任边界，本轮不推荐。 |

更早能省掉的成本可能是创建实例的时机。[主助手默认绑定启用的内置 Skill](../../apps/server/src/orchmesh/platform/skills.py#L360-L396)，[当前装配](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L678-L719)在首次模型调用前就可能启动环境。官方 [Skill 工具](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/skill/tool-skill/src/index.ts#L30)依赖工作目录，后者[需要文件服务](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/session/working-directory/src/index.ts#L102)。先统计多少任务只看目录、只读资料或真正执行，再对比按需连接和受限只读文件服务。不可直接把宿主文件系统开放给模型。

## 建议改动顺序

1. 先把上面的两次故障写成正式回归用例，分开执行结果和 A2A 同步，补齐答案与通知的原子性。在真实 PostgreSQL 和 DBOS 上验证。
2. 合并状态定义和冗余分支。将 [admit](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L232-L546) 分成受理与冻结配置，缩短模型全局锁和对话行锁的持有时间。旧会话补封存、归档和远程回收走锁外操作，再用短事务复查提交。
3. 拆出 Worker 通信、文件管理与沙盒管理。新协议独立版本，切换前先结束旧版在途工作。运行入口只保留 DBOS 工作流和少量业务函数，逐步移除全局 Engine 对象。
4. 单独验证提问等待、按需分配和 Cube SDK 的六工具调用。第一轮不同时更换执行通道和工作流语义，以便定位回归。

本轮运行会话生命周期、提问、异步协作、原生会话、工作区和运行策略六组现有测试，共 88 项通过。上述两次额外故障注入使用临时数据和替身，未纳入这 88 项。没有运行真实 PostgreSQL 接管、Cube 微虚拟机、外部模型或浏览器验收。
