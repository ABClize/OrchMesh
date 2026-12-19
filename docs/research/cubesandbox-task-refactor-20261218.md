# OrchMesh 用 CubeSandbox 执行 Agent 代码的重构计划

2026-12-18 · 设计评审稿 · OrchMesh `475e08f` · DSH `0.3.0-rc.3` · [CubeSandbox v0.9.0 源码快照](https://github.com/TencentCloud/CubeSandbox/tree/2e20c5e33cfc72febb80987eec03efe5af328c34)

这份计划取代[上一轮方案](sandbox-refactor-20261217.md)中的 Docker 执行加固和多后端路线。按已经确定的方向，**Agent 生成的命令和 Skill 脚本只能在 CubeSandbox 的 KVM 微虚拟机中执行**。Docker 可用于部署平台、数据库、Cube 的基础服务和构建 OCI 制品。禁止在 Docker 任务容器、宿主机 Shell 或容器内的备用命令工具上重试。

**先证明三个条件，再切换任务。** 同一 Task 从查阅 Skill 到执行代码只用一个实例。执行服务意外重启后能找到原实例并确认唯一写入者。任务停止或实例丢失后，正式成果和主对话工作文件仍可用。最先验证前两项，任何一项失败都足以改变设计。

本文基于固定版本的 Rust、Go、Python 源码和当前项目调用链。上轮已验证本机可打开 KVM，本轮未安装 Cube、启动微虚拟机或运行平台验收。文中的新表、接口、测试和部署限制均为拟议方案。

分阶段进度和架构示例见[实施清单](../development/cubesandbox-refactor-plan.md)。

## 1. 保留任务语义，重写运行资源的管理

一个 Task 对应一个逻辑沙盒，按需分配，同时最多一个活实例。一次 Task 可以有多个 Turn，每个 Turn 也可调用多次工具。无 Skill 且未启用执行的聊天不申请实例。例子如下。

| 情况 | 实例 | 文件 |
| --- | --- | --- |
| 主任务先读 Skill，再运行 Python 十次，提问后继续 | 创建 A 一次，切换工具权限和重连时仍使用 A | 同一个主对话目录 |
| 同时委派两个需要代码的子任务 | 分别用 B、C，独立取消和回收 | 各自独立，只通过已授权输入和成果交换 |
| 任务完成后用户新发一条修改请求 | 新 Task 按需创建 D | 复用主对话脚本和依赖，第一版下载内容不变 |
| Worker 重启，A 健在 | 核实身份、旧会话写入者和未决工具后重连 A | 保留原进度，不重发已完成命令 |
| A 已丢失 | 先证实旧实例已退出、旧写入已结束，再允许同一 Task 创建下一代。无法确定时阻塞 | 仅承诺持久文件。内存、临时目录和未记录副作用不能凭空恢复 |

保留 [FastAPI、DBOS、DSH、A2A 的分工](../architecture/agent-platform-v1.md#L26-L38)和[原生 Session 与历史数据约束](../development/agent-platform-migration.md#L3-L14)。DBOS 继续推进任务和接管，DSH 继续驱动 Agent、保存 Session 和执行工具。Cube 负责算力与实例，快照只用于优化资源。模型密钥、DSH 日志、Cube 管理凭据和正式归档都留在可信侧。

```mermaid
flowchart LR
  API[FastAPI 受理与授权] --> DBOS[DBOS 工作流]
  DBOS --> Task[OrchMesh 任务引擎]
  Task --> DSH[DSH Worker]
  DSH -->|读写历史和工具记录| Session[(DSH Session)]
  Task --> Manager[TaskSandbox 管理]
  Manager --> DB[(PostgreSQL 绑定与操作记录)]
  Manager --> Cube[CubeAPI → CubeMaster → Cubelet]
  Cube --> VM[Task MicroVM]
  DSH -->|官方 SSH 工具| VM
  DSH -->|独立授权| Remote[Web 与 MCP]
  Task --> Files[工作区与交付服务]
  Files --> Work[(持久工作区)]
  Work -->|只挂指定目录| VM
  Files --> Archive[(正式成果)]
```

### 现有架构中需要拆掉的耦合

| 现有证据 | 重构决定 |
| --- | --- |
| [受理](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L485-L525)会沿用主对话上一任务已启用的执行能力。[装配](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L677-L730)遇到绑定 Skill 就需要文件环境。[观察面板](../../apps/server/src/orchmesh/platform/observation.py#L350-L363)读的是 `task.sandbox`。 | 拆成「允许的能力、已激活的工具、实际实例」三个事实。保留原有权限检查及受控延续语义，每次重连重新检查撤权。旧布尔值不能迁移成实例存在的证据。 |
| [Sandboxes](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sandbox.py#L41-L95)既计算平台目录，又管密钥、挂载和启动。观察页、[成果](../../apps/server/src/orchmesh/platform/artifacts.py#L24-L50)和 [Skill 草稿](../../apps/server/src/orchmesh/platform/skill_authoring.py#L212-L241)依赖它。 | 删除这个类的现有实现。平台存储负责路径、输入和导出，Cube 客户端只管理实例，DSH 连接模块只生成受控连接材料。移除按名字猜归属、目录 0777 和宿主 node_modules 直挂。 |
| [任务引擎](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L610-L732)同时处理准备目录、加载能力、启动执行、进程通信、等待和收尾。[退出保护](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1042-L1067)主要靠当前进程内集合。 | 拆出任务受理、Worker 生命周期、沙盒协调、成果封存。内存只跟踪当前进程，重启后从数据库、DSH 写锁和执行节点重新确认。保留同一事务写 Task 与 DBOS 入队。 |
| [publish](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L68-L105)持行锁时读取成果，[reclaim](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/task_workspace.py#L47-L94)持行锁时校验文件并删除实例。把这些调用直接改成网络 RPC 会扩大锁等待。 | 统一为短事务登记意图 → 锁外执行 I/O → 短事务核对代次并提交。成果先写不可变临时副本，校验大小与摘要，再将正式登记和 Session 区间封存一起提交。重试复用同一文件身份，摘要冲突停止提交。 |
| [停止](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1116-L1155)先写 stopped 再取消；[用户提问](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1080-L1114)可能仍持有 Worker，[等待子任务](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/protocol.py#L342-L370)也有活动调用。 | 取消意图、实际执行停止、资源清理分别记录。不能仅根据 waiting 暂停 VM。先消除等待时的执行名额占用，再做自动暂停。不得因归档失败放任已取消的命令继续运行。 |

## 2. 沿 CubeSandbox 源码看实际约束

### 创建、匹配和恢复

1. [Python SDK](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/python/cubesandbox/sandbox.py#L435-L484)用同步 HTTP 创建。[CubeAPI](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L496-L519)将 `host-mount` 从 metadata 移为 annotation，其余作为标签，再[生成新的请求 ID](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L565-L616)。[Cubelet 分配实例 ID](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/plugins/cube/internals/createid/plugin.go#L54-L66)，[Master 保存路由与规格](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/sandbox_run.go#L611-L655)。这条普通创建路径没有看到可供 OrchMesh 重试使用的客户端幂等键。响应丢失时不能再次盲发 POST。
2. [SDK 的 list_v2](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/python/cubesandbox/sandbox.py#L565-L605)自动翻页但没有筛选参数。[服务端默认过滤](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L1990-L2043)隐藏 unknown，并把 pausing 合到 paused。[Master 普通列表](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/sandbox_list.go#L35-L43)对[部分节点失败](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/sandbox_list.go#L98-L126)可返回缺项。对账要用原操作标签、显式状态和全分页，空结果或单条结果都不能独立证明全局唯一。查到实例还要核实节点、实际模板、工作区及权限。
3. [配置样例](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/config/config.toml#L221-L230)同时注册 cube 和 runc。[运行时选择](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/services/cubebox/cube_container_create.go#L868-L878)读取请求或节点默认，模板也能[提供运行时](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/templatecenter/store.go#L2697-L2703)。[KVM 初始化](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/hypervisor/hypervisor/src/kvm/mod.rs#L940-L960)发生在虚拟化实现中。执行节点必须锁定 cube 及可信模板，准入前取得节点级运行时证据。API 返回的 [backend](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/models/mod.rs#L948-L954)指存储，不足以证明虚拟化。源码没有显示 cube 启动失败会自动切换到 runc。
4. [connect](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L715-L798)可能触发恢复。对账先做只读查询，确认需要继续且没有取消意图后才允许恢复。用 [SSH 直连端点](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/python/cubesandbox/sandbox.py#L221-L249)需要模板声明端口和启用查询，绕过 CubeProxy 流量令牌，恢复或节点重启后地址会变。禁止缓存旧地址或首次连接自动信任。

### 文件、模板和权限

- **单机先用受限 host-mount。** [Master](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/hostdir_mount.go#L77-L126)解析路径，[校验](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/hostdir_mount.go#L203-L216)是路径清理和前缀判断。[Cubelet](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/storage/hostdir.go#L87-L116)递归绑定目录，再按需只读重挂；[CubeShim](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeShim/shim/src/sandbox/virtiofs_tag.rs#L72-L100)准备 virtiofs 设备。路径属于计算节点，Docker 部署的 API 不能把自身容器路径直接传入。固定专用根、UID/GID 和无子挂载约束，逐层拒绝链接及越权目录，实测原子改名、版本冲突、权限和只读效果。[挂载权限说明](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docs/guide/troubleshooting/host-mount-permissions.md#L50-L61)
- **首版只承诺同机恢复。** [恢复放置](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/sandbox_resume_pause.go#L1332-L1342)会对宿主目录绑定原节点，[跨节点疏散](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/evacuate.go#L374-L382)明确跳过 host_mount。即使只剩一份本机 Skill 挂载也要考虑这个限制。将来跨机要同时解决所有本机挂载、DSH Session 与成果可达性、存储写权限隔离。单独启用 Cubestor 不能完成这项迁移。
- **自建最小 OCI 模板。** [示例基础镜像](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docker/Dockerfile.cube-base#L72-L80)给 user 免密 sudo。[模板构建](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docs/guide/templates.md#L15-L44)在 HTTP 就绪后冻结内存和文件系统，允许自备探针。只装 Node、Python、Bash、OpenSSH、bubblewrap、锁定的 helper 依赖及匹配绝对路径的 rg，使用无 sudo 的执行身份。优先省去可执行任意命令的 envd，核验构建结果和监听端口。版本清单要覆盖内核、镜像、模板 ID、启动参数、helper 摘要和协议；[rootfs 复用规则](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docs/guide/tutorials/template-from-image.md#L155-L161)表明只比镜像摘要不够。
- **模板里不放任务身份。** [postStart](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/services/cubebox/template_lifecycle.go#L25-L46)有共享时间预算，构建快照、重启和暂停恢复会跳过。拟由实例首次初始化生成独立主机密钥，通过节点受控的一次性目录返回公钥并绑定实例，完成后关闭此入口。模板探针只表示可克隆，另验每个实例身份、SSH 和 DSH。恢复后重新核对，密钥异常即阻塞。不得将客户端私钥、Cube API Key 或平台目录给客户机。
- **先测 DSH 的限制机制。** 仓库的 [x86 客户机配置](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/configs/kernel-oc9.x86_64.config#L4141-L4150)没有开启 Landlock，这不证明实际部署的所有内核配置都相同。[DSH 的 Linux 探测顺序](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/sandbox/sandbox-local/src/index.ts#L174-L202)先 bubblewrap 后 Landlock。首测普通执行用户能否获得 `full`，同时实测越界写入拒绝。若失败，评估定制客户机内核或模板，禁止关闭限制来通过测试。
- **网络和凭据分开管。** [CubeAPI 未配置认证可放行](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/middleware/auth.rs#L58-L99)，部署时强制管理面认证、私网和最小访问范围。直连 SSH 仅向可信 Worker 开放，控制面、其他任务和宿主敏感地址不可达。默认显式禁止公网出口和公共代理访问，创建、策略更新和恢复都检查 IPv4、IPv6、DNS 与内部服务；[出口放行规则优先](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docs/guide/network-policy.md#L50-L66)，[更新时不能漏传开关](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docs/guide/network-policy.md#L310-L321)。[代理令牌](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/python/cubesandbox/sandbox.py#L194-L211)只在原始创建响应返回。若需要代理，单独托管令牌，不得把管理密钥发进 VM。[Web 和 MCP](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-worker.mjs#L126-L157)沿用独立授权，微虚拟机外的服务访问要另行审计。

### 等待、暂停和销毁

- [CubeNet 的活动时间](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeNet/src/cubevs.h#L215-L220)依据映射端口入站流量。[纯计算和 get_info 不续期](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docs/guide/lifecycle.md#L162-L177)，[节点判断](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/services/cubebox/idle_observer.go#L589-L645)与模型是否正在工作无直接对应关系。首版关闭自动暂停、自动恢复和自动重启，显式配置兜底期限。运行前保证剩余期限覆盖命令上限、取消和归档余量，独立记录任务硬期限。不能依赖端口流量维持长任务或回收孤儿。
- [暂停路径](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/services/cubebox/pause_cow.go#L675-L702)会拒绝部分忙碌操作，[写入 PAUSED](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/services/cubebox/pause_cow.go#L801-L825)早于[最终清理](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/services/cubebox/pause_cow.go#L882-L927)。不能据此推断 DSH 的 SSH 子进程全部空闲。暂停期间继续独占工作区，单列快照容量、取消和清理验证。
- [DELETE 设置同步](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L619-L639)。正常路径上 [Cubelet 验证进程身份消失](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/services/cubebox/destroy_shim_wait.go#L554-L590)。但 [Master 的删除分支](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/sandbox_remove.go#L212-L280)在未识别到节点且没有走暂停清理时，可以跳过运行态销毁仍清除路由。**204、后续 404、空列表都不能单独证明旧 VM 退出。** 这是静态分析得到的故障窗口，发生条件和恢复动作要实际演练。

## 3. 目标实现

### 代码怎么拆

下表为建议的模块边界，后端相对路径从 `apps/server/src/orchmesh/` 算起。沿用一个应用进程里的模块，首版不为每个模块增加服务。

| 目标位置 | 唯一职责 | 替换范围 |
| --- | --- | --- |
| `platform/engine.py` 和 `platform/worker.py` | 前者推进业务步骤，后者管理 Node 进程、协议、取消和退出确认 | 从大方法中移走目录操作、Cube 调用及 SSH 配置。先保留 DBOS 步骤名称、顺序和返回格式，流程有破坏性变化时按版本排空后切换。 |
| `platform/task_sandbox.py` | 按 Task 核对绑定、权限、代次和清理条件 | 替代目前的实例查找与重建逻辑，禁止其他业务模块直接创建或删除 VM。 |
| `platform/cube_client.py` 与 `platform/ssh_access.py` | 前者封装管理 API 与错误分类，后者只向对应 Worker 交付受控连接 | 分离 Cube 管理凭据、SSH 访问身份和模型工具，不向模型暴露任意 RPC。 |
| `platform/task_workspace.py`、`workspace_access.py` 和 `platform/artifacts.py` | 目录映射、输入和草稿快照、正式成果与交接 | 从现有 `sandbox.py` 收回文件管理。先保留本地持久存储，删除 Docker 执行命令。 |
| `apps/runtime/task-remote.mjs` 与 `task-worker.mjs` | 按允许的能力组装官方插件并报告实际限制 | 不引入第二套命令工具。复用原 Session 和协议，工具切换时销毁旧连接。 |
| `platform/observation.py` 和 Web 任务面板 | 由任务与实例事实投影状态，显示阻塞原因 | 新旧记录均可读。修改契约后执行 `./scripts/generate-api.sh`，同步前端类型及回归测试。 |

### 让执行实例有可恢复的身份

建议用一张新增的 `task_sandbox` 表按代次保存绑定，旧 Task 不回填虚构实例。主键为 `(task_id, generation)`，包含工作区标识、创建操作 ID、Cube 实例 ID、节点、模板与策略摘要、主机公钥指纹、期望状态、最近观测状态、时间和清理证据。创建操作 ID 唯一，已知实例 ID 在对应集群内唯一。未释放的记录分别对 Task 和工作区建部分唯一索引，包括创建中、暂停和结果不明的记录。使用现有业务表的显式 owner 校验，不给第三方表加约束。

- **任务身份稳定。** DBOS 重试、Worker 重建、SSH 重连、权限切换不增加代次。只有确认原代已停止并解除绑定，才能换代。代次用于拒绝迟到的写回和清理，不会使已经打开的文件描述符失效。
- **管理接口保持窄。** `TaskSandbox` 提供准备、核对、请求停止、回收，第二期再加暂停和恢复。内部只有一个 Cube 客户端，建议用有超时的异步 HTTP 调用固定版本的 CubeAPI，覆盖 SDK 缺少的过滤和状态查询。保留 Python SDK 做对照探针。禁止通用执行接口、用户任意传 metadata、hostPath、模板、原始网络规则。
- **持久记录先于请求。** 在短事务内锁定 Task，检查授权、取消和已有绑定，写入唯一操作标识。提交后才创建，禁用客户端和中间代理自动重试 POST。返回时按代次条件写入实例 ID，先验证环境再交给 DSH。若此时已取消，只清理这次创建的实例。
- **结果不明时先对账。** 只读调用 [GET /v2/sandboxes](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L184-L260)，过滤随机操作标签并显式带 `running,paused,pausing,unknown`，跟完分页。再结合执行节点记录和创建是否仍在途判断。单一可信匹配可接回，零条、多条、归属不明或节点失联时保留占用并阻塞，禁止盲重建、猜测删除或重放未决工具。只在能证明创建未生效、无迟到请求时重新申请。
- **退出证据要有来源。** 单机原型先核查 Cubelet 已有节点查询能否提供绑定实例的销毁完成和运行时身份记录。若公开接口不足，用计算节点上权限受限的只读检查器核对实例、启动身份、VMM/shim 和挂载释放。禁止让 Web 服务取得通用宿主命令执行权限。没有可信证据时保持阻塞，人工核验后再释放。这是上线前待打通的接口，不能假设 SDK 已支持。
- **保持一条恢复链。** 在 DBOS 原工作流重入、应用启动、下一任务绑定前核对未完成操作。用现有 DBOS 的定时能力补扫长期未释放的绑定和超期实例，只做资源核对，不另设任务队列。业务成功后回收失败单列告警和重试，不能把成功任务改为失败。观测记录禁止保存密钥、完整请求或用户文件。

### 一个实例如何从只读切换到执行

当前 [task-remote.mjs](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-remote.mjs#L13-L39)在未启用 Bash 时也设为 `workspace-write`。单靠隐藏写工具，无法在系统层实现只读。Cube 的[卷热挂载](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/volume_hotplug.go#L170-L208)走插件卷路径，不能据此承诺现有 host-mount 可原地变更读写位。

建议先做同一 VM 内两种受控 SSH 会话的实验。平台预先导入授权输入，Skill 始终只读。读阶段在客户机独立挂载命名空间把工作区只读呈现给 helper，关闭命令工具并设 DSH `read-only`。工作区底层仍可写，必须验证读取身份没有其他可写路径，也不能自行切换身份。批准 `request_execution` 后结束旧连接，复核授权，用独立凭据和新的 SSH 控制套接字重连同一台 VM，才允许工作区写入和受限命令。恢复仅开放已确认的能力。

如果该隔离做不到，优先验证**只读阶段使用 DSH 兼容的受限只读文件服务，获准执行才建唯一 VM**，不得暴露可信宿主目录。要证明官方 Skill 消费、文件观察和同 Session 恢复能力完整，再决定是否改路线。禁止通过偷偷替换两台正常实例、放开写权限或将代码移回 Docker 解决。

### 工作文件、停止和成果

1. 平台管理 `workspace_id` 到专用目录的映射。保持[主对话、子任务及历史分支的现有语义](../development/task-workspace-lifecycle.md#L7-L24)。只挂工作目录、只读 Skill 与受控初始化材料。用非特权文件操作复用 [workspace_access.py](../../apps/server/src/orchmesh/workspace_access.py#L16-L118) 的目录句柄、拒绝链接、原子创建和限制读取。工作区字节数及文件数单独限额，不能依赖 VM 根盘上限。
2. 将 `present`、技能目录打包、恢复补交统一走受控文件接口。对正在变化的文件拒绝不一致快照，受理时保留归档 ID 和摘要，重试同一交付保持身份。平台存储从独立副本提供下载，VM 被销毁后仍能重新封存；保留旧文件路径、授权和历史下载链接。
3. 取消先持久记录，禁止新工具和恢复；传播至父子工作流、Worker 和远端进程。确认命令停止，超时则强制终止 VM 并核验。只从安全保留的副本补归档，外部效果未确认时显示未知。正常完成时先确认无写入、封存 Session 和核验成果，再回收。取消和完成竞争时以短事务核验状态，迟到的完成事件不得覆盖取消。
4. 面板分别显示业务进度、实例状态、实际权限、停止确认和清理状态。活动执行名额、常驻 VM、快照占用分开计量。父任务等待时交还执行名额，给子任务保留容量。若常驻额度已满且父任务不能安全暂停，明确拒绝超额委派或限时失败，避免父子相互等待。
## 4. 按依赖顺序实施

每一步都要留下可重复的验收脚本和脱敏结果。第一阶段限单机，不承诺跨机高可用。P0、P1 可以独立于产品代码推进。P2 以后才开始大规模替换。

| 阶段 | 工程交付 | 进入下一步前必须看见的证据 |
| --- | --- | --- |
| P0 现状与迁移样本 | 从既有测试提取无实例、Skill、提问、委派、历史分支和成果场景。备份元数据和目录映射，准备脱敏旧数据、故障注入点和运行时版本清单。盘点 Skill 在线依赖，预装常用依赖。 | 样本可核对 owner、Task、Session、文件摘要、执行工具与调用计数。保存旧验收结果作参照，不新增 Docker 代码执行任务。 |
| P1 真实 Cube 最小闭环 | 在隔离的 KVM 测试节点部署固定版本，私网管理、认证、资源和网络策略就位。制作最小模板，接通真实 DSH SSH。做创建响应丢失、删除时节点失联、只读升级三个高风险探针。 | 拿到实际 cube/KVM 运行证据、同一实例 ID、每实例独立主机公钥、权限拒绝、流式输出及取消证据。节点失联时新写入被阻止。不能确认退出时先解决证据来源。 |
| P2 平台存储独立 | 提取工作区映射、技能快照、输入导入、成果归档。去掉 `sandboxes.root` 和 `docker exec` 依赖，改造观察页和 Skill 草稿。先对旧数据做只读演练。 | 原对话文件未改名、未覆盖。新实例能续用旧脚本；归档下载和历史分支一致。拒绝跨账号、链接、设备文件、超限目录和并发篡改。 |
| P3 单后端与接管 | 新增绑定表及 Alembic 迁移，接入 Cube 客户端、实例核对与 DSH 连接。拆分 Engine，保留 DBOS 工作流历史兼容。实例身份不再取自本机进程名。 | 并发申请一次、重连不重复创建、创建后崩溃能核对、迟到清理不碰新代、撤权立即阻断新操作。数据库和网络 I/O 不跨同一长事务。 |
| P4 终态与故障 | 实现停止确认、容量控制、清理重试和状态面板。调整 API 类型、工具说明和观测事件。替换[工作区标记写入](../../scripts/acceptance/platform_recovery.py#L352-L362)，重写[整体验收](../../scripts/acceptance/platform_recovery.py#L451-L524) 的任务侧，保留 PostgreSQL 故障注入。 | 下方必测矩阵全过。确定性、真实 KVM、真实模型、浏览器各自报告。首版允许等待时保留运行实例，不能发生无期限饥饿。 |
| P5 切换与删除 | 暂停新执行受理，旧任务排空并核对旧写入者和清理记录。只迁移存储映射与必要元数据。删除 Docker 任务启动、任务镜像配置、build-image 子命令、旧清理、文案和测试依赖，更新部署与架构文档。 | 从全新环境完成安装验收，撤去应用对 Docker socket 的访问后仍能完成真实任务。Cube 故障时聊天、历史和下载按能力可用，执行请求明确阻塞或失败。 |
| P6 可选优化 | 看等待时长及内存实测决定是否做显式暂停。先把安全等待点变成已持久化、无未决工具的边界，再做断开和重连。跨节点存储另立评审。 | 暂停中取消、暂停失败、恢复换地址、重复回答、快照清理和等待资源统计均可核对。若收益不足，保留首版生命周期。 |

### 发布前必测矩阵

| 场景 | 不可妥协的断言 |
| --- | --- |
| 普通聊天、绑定 Skill、连续执行、等待再答 | 无需环境时创建 0 次。需执行的同一 Task 连续 20 次命令、切换权限、提问后继续均使用同一实例，成功回收一次。只读阶段直接写文件也失败。 |
| 真实 DSH 工具 | 协议握手、摘要、过期版本拒写、原子编辑、rg、Python、stdout/stderr、停止子进程、交付成果和 Skill 目录。普通身份不能提权，helper 不匹配时阻止执行。 |
| 创建成功丢响应、DBOS 重入、迟到响应、列表漏节点 | 不重复下发创建，不放出第二个写入者。孤儿可识别、可核对和清理。无主标签或归属冲突的资源不可猜测删除。 |
| 两次 API 与 PostgreSQL 故障，另测 CubeAPI 不可达、节点重启、实例丢失 | 核对父子 Task、A2A ID、原问题和 DSH Session。已记录 MCP 副作用只发生一次；另测远端已执行而结果未记，必须可核对或阻塞，不能自动重放。 |
| 取消与归档竞争，DELETE 204 后节点仍未确认，旧请求延迟到达 | 进程退出证据、成果摘要、工作区交接、清理结果分别可查。上一代没有确证时任何后继任务都不能拿到写权限。 |
| 多用户、父子并发、存储耗尽、网络边界 | 子任务独立且可推进，容量不足有界退出。离线任务到受控公网、内网、其他 Task 及管理面测试目标均被拒绝。真实联网例外只到授权服务。 |
| 性能和体验 | 分冷启动和模板克隆，测请求到首读、首个受限命令、恢复和释放的 p50/p95、失败率、等待常驻内存及磁盘。真实模型完成一次表格分析、追问修订、交付两版；浏览器核对停止、恢复、前后两版下载。 |

### 持续集成和切换细节

- 当前 [Makefile](../../Makefile#L16-L22)、[CLI](../../apps/server/src/orchmesh/cli.py#L56-L87)、[工作流](../../.github/workflows/check.yml#L29-L41)和 [Skill 检查](../../scripts/check-sandbox-skills.py#L48-L62)仍面向任务镜像。改为显式 Cube 预检、模板构建和隔离的 KVM 验收作业。按[上游部署要求](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docs/guide/bare-metal-deploy.md#L12-L24)预检宿主权限和依赖，常规 `make setup` 不隐式提权修改内核和宿主网络。
- 普通 CI 跑 `make check`、`make test` 和 `make test-dsh-upgrade`，接口替身只模拟状态，不在本机执行 Agent 代码。真实 KVM 作业独立执行 `make test-platform-recovery`，用隔离的测试账号、临时数据库与合成文件。没有 KVM 的机器不得把缺测报告为通过。旧版恢复夹具若会启动 Docker 任务，分拆为离线历史兼容检查和两个 Cube 兼容版本间的故障接管测试，明确更新覆盖范围。[原演练边界](dsh-upgrade-20261217.md#L27-L41)
- 迁移采用增量加表，已有 `workspace_cleaned_at` 仅作历史清理记录。优先保留原主工作区路径；如果计算节点要求变更，停写后一对一复制，核对权限、文件数与摘要再切换映射，原件保留。分支和旧只读历史不隐式恢复。未排空的旧任务阻塞切换，不把暂停中或结果未知的实例强制标记完成。
- 回退时停新执行，保留管理、只读历史和清理能力。新数据出现后仅回退到兼容当前绑定与存储格式的 Cube 版本；没有可用版本就暂停执行。禁止恢复旧库覆盖新写入或重新启用 Docker 执行链路。

**建议第一个开发里程碑只交付 P0 和 P1。** 用同一个真实 Task 跑完「读 Skill → 启用执行 → 多次命令 → 中断 Worker → 重连 → 交付 → 销毁」，另外注入丢响应和节点失联。先拿到可信的实例与进程证据，才值得开始拆 Engine。
