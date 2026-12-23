# OrchMesh 用 Docker 部署时，沙盒放在哪里

2026-12-23 · [research 分支 80ca0ab](https://github.com/ABClize/OrchMesh/tree/80ca0ab293fc46854825e502af751d8d0a7aa808) · [锁定依赖](../../apps/server/pyproject.toml#L9-L24) · BoxLite 0.10.8 · Pydantic AI 2.83.0 / Harness 0.83.0

> **结论**　保留 BoxLite。先在有 KVM 的 Linux 上验证单机 Docker 部署。[容器实测](#应用容器重建实验)已通过无 VM 任务的恢复测试，真实 VM 的权限和回收仍待[生产验收](#生产部署复评)。

**自托管 Agent 启用隔离后，常见做法是让工具在业务服务之外的环境执行。同一台机器就能做。** 有的由应用直接创建同级容器，有的把执行交给独立服务。也有成熟实现把沙盒管理代码放在服务进程里，每个任务仍有独立的虚拟机内核。只看 Compose 有几个服务，判断不了隔离强度。

**建议先保留一个业务进程，复用现有 BoxLite SDK 管理任务 VM。** 任务代码只在 VM 内运行。如果内嵌管理要求业务容器获得全特权，或者无法可靠确认旧 VM 退出，再评估同机独立的 Linux 执行进程。Mac 开发可以沿用 OrbStack，无需为本机单独拆服务。

## 先分清三个位置

一次“运行 Python”涉及三件事。谁批准这次调用，谁创建和销毁环境，Python 最终使用哪个内核。下面三条路径都能部署在一台物理机上。

```text
内嵌管理    应用进程 → 本地 BoxLite SDK → 每台 VM 的 shim → 客体 Linux → Python
同级容器    应用容器 → Docker 引擎 → 另一个工具容器 → Python（共享引擎所在的 Linux 内核）
外置服务    应用容器 → 受认证的执行服务 → 容器、受限进程或 microVM → Python
```

同级容器由同一个 Docker 引擎创建，业务容器里不用再运行一个 Docker 守护进程。外置服务可以管理同级容器，也可以管理虚拟机。跨进程解决权限分配和生命周期问题，跨机器还可以分离资源和故障范围，两者成本不同。

## 官方部署样本

按能区分架构的公开实现选样，核对固定版本或提交。表中的默认值只适用于对应入口。没有安装量、启用率或统一分母，不能据此断言哪种方案占市场多数。

| 项目与入口 | 谁调用，实际在哪里执行 | 隔离边界与机器要求 |
| --- | --- | --- |
| [OpenClaw v2026.12.18 默认设置](https://github.com/openclaw/openclaw/blob/1cb84450d50ab14ed2bc8cdb3833eebf3a4d0da9/docs/gateway/sandboxing/modes-scope-and-backend.md#L13-L22) | 沙盒默认关闭。开启后默认 Docker、按 Agent 分配，也可按会话或共享。用[容器版 Gateway](https://github.com/openclaw/openclaw/blob/1cb84450d50ab14ed2bc8cdb3833eebf3a4d0da9/docs/install/docker/compose-operations.md#L81-L95) 开启时，安装脚本检查条件后才挂 Docker socket，由 Gateway 请求引擎创建[工具容器](https://github.com/openclaw/openclaw/blob/1cb84450d50ab14ed2bc8cdb3833eebf3a4d0da9/docs/install/docker/sandbox-and-troubleshooting.md#L12-L21) | 同一引擎下是同级容器，共享 Linux 内核，一台机器够用。可选 SSH 等后端，届时隔离取决于目标环境 |
| [OpenHands v1.58.0](https://github.com/OpenHands/OpenHands/blob/c83a461affe84c22852783265fc6dfb25c32b9da/README.md#L32-L41) | 默认本地。[选项 2](https://github.com/OpenHands/OpenHands/blob/c83a461affe84c22852783265fc6dfb25c32b9da/README.md#L85-L128) 整套 Canvas 放进一个容器并挂项目目录。[选项 3](https://github.com/OpenHands/OpenHands/blob/c83a461affe84c22852783265fc6dfb25c32b9da/README.md#L158-L173) 在宿主运行 Canvas 和外层 Agent Server，每个新对话另建含 Agent Server 和工具的 Docker 容器 | 前者是应用整体与宿主之间的边界，后者才按对话分开。两者都可单机，后者移动的执行逻辑比 OrchMesh 需要的更多 |
| [Dify 1.21.0 Compose](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/docker/docker-compose.yaml#L603-L654) | 工作流代码执行器[默认访问](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/configs/feature/__init__.py#L140-L145) `http://sandbox:8194`，调用 [POST /v1/sandbox/run](https://github.com/langgenius/dify/blob/2f409bc90a333987e460be51f9a14b4953d8cb43/api/core/helper/code_executor/code_executor.py#L77-L106)。另有独立的 Agent Shell 服务 `local_sandbox`，由 `agent_backend` 访问 5004 | 同机独立服务。代码节点用的 [dify-sandbox 0.2.15 Python 路径](https://github.com/langgenius/dify-sandbox/blob/0.2.15/internal/core/lib/python/add_seccomp.go#L16-L70) 用 chroot、seccomp 和降权隔离进程。不能把这个结论套到另一条 Shell 路径 |
| [Piston 自托管 Compose](https://github.com/engineer-man/piston/blob/de2b365ac759670a3a0d13ea208a0869a92c7e64/docker-compose.yaml) | 调用方访问代码执行 API。Node API 在自己的特权容器中为提交[初始化、运行和清理 Isolate](https://github.com/engineer-man/piston/blob/de2b365ac759670a3a0d13ea208a0869a92c7e64/api/src/job.js#L63-L153) | [Linux namespace、chroot、低权限用户和 cgroup](https://github.com/engineer-man/piston/blob/de2b365ac759670a3a0d13ea208a0869a92c7e64/readme.md#L463-L482)，共享内核。单机可用。对业务方是独立 API，对执行平台自身则是容器内隔离 |
| [BoxLite 0.10.8](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/README.md#L158-L166) 与 [Harness](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/boxlite_sandbox/_backend.py#L1-L15) | 本地默认运行时由应用直接调用，独立 shim 承载 VM，命令在客体内执行。另有可选的 [serve 服务](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/src/cli/src/commands/serve/README.md#L1-L24) | [每台 VM 有自己的内核，shim 还有宿主侧保护](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/docs/concepts/security.md)。Linux 用 KVM，macOS 用 Hypervisor.framework。内嵌模式无需另一台服务器或常驻 API |
| [OpenSandbox release-1.3.1 的 Compose 示例](https://github.com/opensandbox-group/OpenSandbox/blob/0ffc3cf1b75b88027dd208582366944e7bb0dd2d/server/docker-compose.example.yaml#L17-L81) | SDK 客户端访问独立 server，示例中 server 挂 Docker socket 创建工作负载。该文件实际引用 server 镜像 `release-1.1.0`，不能把仓库版本当作镜像版本 | 单机 Docker 路径为同级容器，业务客户端无需 socket。[控制服务还支持 Kubernetes 和 Fast Sandbox](https://github.com/opensandbox-group/OpenSandbox/blob/0ffc3cf1b75b88027dd208582366944e7bb0dd2d/docs/architecture/control-plane/server.md#L17-L43)，具体隔离由后端决定 |
| [E2B Embed 自托管](https://github.com/e2b-dev/runtime/blob/304090c7c45ed3076af8276a95a363ced9c078e5/self-host.md) | SDK 经 API 管生命周期，由[节点 orchestrator 运行 Firecracker，VM 内 envd 负责命令和文件](https://github.com/e2b-dev/runtime/blob/304090c7c45ed3076af8276a95a363ced9c078e5/docs/ARCHITECTURE.md#L27-L92) | [单机 Compose](https://github.com/e2b-dev/runtime/blob/304090c7c45ed3076af8276a95a363ced9c078e5/embed/compose/README.md#L1-L45) 也能跑整套 microVM。要求 Linux/KVM，官方建议专用主机或 VM，[orchestrator 使用特权和宿主命名空间](https://github.com/e2b-dev/runtime/blob/304090c7c45ed3076af8276a95a363ced9c078e5/embed/compose/compose.yaml#L292-L303)。多节点是另一种部署选择 |

这些样本里，**看重安装简便的工具可以直接调用本机引擎，想把高权限收在一处的应用可以经独立执行服务调用，强调每个任务独立内核的系统可以在两种拓扑下使用 microVM**。同时存在默认关闭沙盒、整体容器化、容器内继续隔离这几类反例。不能从“产品支持 Docker”推导出“默认每个任务一只容器”。

## 这台 Mac 上哪一层缺能力

- **本次只读核对**　系统报告 Apple M6、Darwin arm64、macOS 27.3，OrbStack 应用版本 2.2.5，Docker 当前上下文为 `orbstack`。[锁文件](../../apps/server/uv.lock#L325-L334)列出 Python 3.12 的 macOS arm64 和 Linux aarch64、x86_64 轮子。本地已安装 BoxLite 0.10.8 和 Harness 0.83.0。
- **已知现场结果**　Docker 绑定 `/dev/kvm` 报设备不存在，[Mac 原生 BoxLite + Harness](../development/runtime-refactor-handoff.md#macos-兼容性评估)已单独跑通。前者验证的是 Docker 引擎所在的 Linux 环境，后者走 macOS 原生虚拟化，两者可以同时成立。
- **官方资料的适用范围**　[OrbStack Linux machines 文档](https://docs.orbstack.dev/machines/#nested-virtualization)仍写 Apple Silicon 不支持嵌套 KVM，[相关需求](https://github.com/orbstack/orbstack/issues/1504)查阅时仍开放。文档讨论的是 Linux machines，不能代替 Docker 引擎检查。其关于等待 Apple 支持的解释也已不完整，[Apple 已提供是否支持和是否启用的独立 API](https://developer.apple.com/documentation/virtualization/vzgenericplatformconfiguration)。以本机引擎的设备结果作判断，不能外推为所有 Mac 都不行。
- **直接后果**　把 BoxLite 从应用容器搬到同一 OrbStack 引擎下的另一个 Linux 容器，仍然缺设备。[Docker 的设备映射和特权模式](https://docs.docker.com/engine/containers/run/#runtime-privilege-and-linux-capabilities)只能改变对已有宿主资源的访问。BoxLite 自身的[嵌套虚拟化开关](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/docs/guides/nested-virtualization.md#L52-L70)控制其客体能否再开 VM，无法给外层 OrbStack 增加 KVM。

当前 [Compose](../../compose.yaml) 只定义 PostgreSQL。[构建命令](../../apps/server/src/orchmesh/cli.py#L60-L98)通过 Buildx 把[沙盒文件系统](../../deploy/sandbox.Dockerfile)导出成按摘要存储的 OCI 目录。它是 VM 的启动材料。仓库还没有在 Compose 中定义业务应用或任务执行服务。OrbStack 可以继续承担这两项已有职责。应用容器及其运行配置仍需另行制作。构建时还要核对执行端架构，现有命令未显式指定目标平台，Mac 的默认产物不能假定可供 x86_64 使用。

## 为什么现有版本不能直接改成远程地址

**BoxLite 支持远程执行。当前 Harness 的 BoxLite 后端和 OrchMesh 的文件、回收逻辑都依赖执行端本地状态。** 三处限制彼此独立，解决一处仍不能直接切换。

### 1. 远程 SDK 能用，Harness 需要本地默认运行时

[Python 绑定](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/sdks/python/src/runtime.rs#L33-L70)分别提供 `Boxlite.default()`、`init_default(Options)` 和 `Boxlite.rest(BoxliteRestOptions)`。后者可显式读取环境配置并创建独立 REST 客户端。默认实例走[本地运行时构造](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/src/boxlite/src/runtime/core.rs#L94-L100)。本次也用项目虚拟环境只读检查了 Python 暴露的方法，没有建立远程连接。

[Harness 0.83.0 的构造器](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/boxlite_sandbox/_backend.py#L427-L441)没有运行时或远端地址参数。它[调用默认实例](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/boxlite_sandbox/_backend.py#L217-L226)，即使传入 `sandbox=box`，首次使用仍会[在该实例按 ID 查询，找不到就拒绝，按 ref 恢复也走它](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/boxlite_sandbox/_backend.py#L492-L550)。本机安装的该文件与 Pydantic AI v2.83.0 对应源码的 SHA-256 一致。文件头的上游实测记录针对 BoxLite 0.10.7，因此这里按 0.10.8 的源码另查协议。

可行做法是把 Harness 的 BoxLite 后端随本地 SDK 一起放在执行端，应用只代理 [Workspace 命令和文件操作](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/workspaces/protocol.py#L141-L219)。直接用 REST 则需另做后端。Harness 还提供[独立的 OpenSandbox 集成](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/opensandbox_sandbox/README.md#L1-L43)，属于换执行产品和依赖，无法直接对接 BoxLite。

### 2. REST 有文件传输，现有只读授权目录过不去

[OrchMesh 的 stage](../../apps/server/src/orchmesh/platform/sandboxes.py#L48-L112)只整理任务获准的 `inputs`、`skills` 和 `seed`，检查路径、输入和保存点摘要，运行中可以追加授权输入。[BoxOptions](../../apps/server/src/orchmesh/platform/boxes.py#L94-L138)只把这棵专用目录以只读方式挂到 `/mnt/grants`，工作区另写。网络默认禁入、禁出，可按策略放行出站域名。

- [REST 创建前的校验](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/src/boxlite/src/rest/runtime.rs#L262-L320)拒绝宿主目录绑定、只读托管卷和 typed mounts。即使考虑可写托管卷，0.10.8 的 [CLI serve 创建处理](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/src/cli/src/commands/serve/mod.rs#L1191-L1204)还会拒绝非空 volumes。此处特指自托管 CLI，不能套到所有云端实现。
- [文件接口](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/src/cli/src/commands/serve/README.md#L182-L187)能上传、下载 tar，但复制到客体不会自动获得同样的只读、实时新增和撤销语义。[rootfs_path](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/src/cli/src/commands/serve/mod.rs#L1135-L1139)由服务端解释，应用容器内的绝对路径不会随请求传过去。
- 外置后应由执行端按镜像摘要选取本地 OCI 目录，按任务和代次接收获准文件及摘要，重建只读树。平台保留授权和成果归属检查，回传时继续[限制大小、检查归档、避免在宿主直接解压工作区](../../apps/server/src/orchmesh/platform/workfiles.py#L60-L115)。不要给执行端整棵业务数据目录、数据库凭据或任意宿主路径访问权。

### 3. 服务返回的 PID 不能拿到另一侧证明退出

[现有适配器](../../apps/server/src/orchmesh/platform/boxes.py#L19-L56)要求非 root、可读写 KVM，并读 Linux 的 PID、进程启动时间和 boot ID。[接回和停止代码](../../apps/server/src/orchmesh/platform/boxes.py#L139-L264)核对 VM 身份与策略，区分正常关机留盘和任务结束后删除。停止时核对原进程、非强制删除、按名称和 ID 再查。[释放事务](../../apps/server/src/orchmesh/platform/sandboxes.py#L331-L409)只有取得证据后才清授权目录、释放名额，并在仍有写权时推进保存点。

[REST 响应可以携带 PID](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/src/boxlite/src/rest/types.rs#L437-L450)，但它属于执行端。应用容器里的同号进程可能无关，查不到也不能证明对端已退出。Mac 还要实现可信的本机进程身份、启动会话与退出核验。仅跳过 KVM 检查无法解决这些问题。若把整个应用改跑 macOS，另有[下载路径依赖 Linux /proc](../../apps/server/src/orchmesh/workspace.py#L19-L36)。

[serve 支持创建、启动、停止和删除](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/src/cli/src/commands/serve/README.md#L128-L139)，但[自动停止和删除期限只存内存，重启会丢失](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/src/cli/src/commands/serve/mod.rs#L91-L111)。[执行会话清理](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/src/cli/src/commands/serve/README.md#L332-L354)也不能替代任务回收。现有业务端应继续记录绑定和关闭意图，执行端必须能在重启后重新盘点、补交退出结果。不能把断线、超时、HTTP 404 或计时器到期当成已回收。

## 部署取舍

| 方案 | 当前 OrbStack 能承担什么 | 权限、恢复与开发生产一致性 | 判断 |
| --- | --- | --- | --- |
| Linux 应用容器内嵌 BoxLite | 数据库、OCI 构建和无 VM 的开发。真实执行需另有 KVM 环境 | 复用现有本地目录和 Harness，改动最少。应用容器要访问 KVM，容器被替换后 PID 环境、磁盘和锁都要重验 | Linux 优先交付时先试。只有通过权限与重建测试才发布 |
| OrbStack 应用容器 + Mac 原生 BoxLite 执行进程 | 应用、数据库、构建均可交给现有引擎，VM 在 macOS 启动 | 应用无需 Docker socket 或 KVM。新增认证、文件传输、重启对账和 macOS 进程检查。生产可复用同一接口，Linux 执行端使用 KVM | **本机完整 Docker 应用体验的首选验证方向**，需接受一个额外的宿主进程 |
| 应用容器 + 独立 Linux/KVM 执行端 | 本机保留应用、数据库。执行端可在另一主机，也可在同机具备 KVM 的 Linux VM | 可沿用 Linux 退出检查，应用与高权限执行分离。多出网络故障、授权材料传输和节点维护 | 若已有 Linux 资源或生产必须隔离权限，优先于开发 Mac 专用实现 |
| 应用经 Docker socket 或 OpenSandbox 开同级普通容器 | 当前引擎就能提供容器能力，无 KVM 要求 | Linux 内核共享，需重写 VM 身份、挂载、网络和回收验证。独立管理服务能收拢引擎权限，无法自动获得 VM 边界 | 与[当前项目约束](../../AGENTS.md)冲突，不作为透明替代，也不在开发时静默降级 |

**Linux 容器化还有独立门槛。** [BoxLite 0.10.8 Docker 示例](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/docs/guides/deployment-patterns.md#L36-L69)同时给出 `--privileged` 和 `--device /dev/kvm`，并提醒多租户风险。Docker 通用设备映射能单独授予设备，但不能据此断言 BoxLite 只映射 KVM 就能正常运行。还要验证非 root 账号、设备组、用户命名空间、[bubblewrap 和 AppArmor](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/docs/guides/troubleshooting.md#L85-L104)。若只能靠全特权才能运行，建议让 Linux 宿主的专用执行进程承担 VM 管理，避免公开业务服务获得整套特权。

**Docker socket 也属于高权限。** [Docker 安全说明](https://docs.docker.com/engine/security/#docker-daemon-attack-surface)要求只让可信主体控制引擎。能请求引擎创建容器、挂载目录，权限就可能超出应用容器自身。把 socket 文件挂成只读不能把 API 限制为查询。[绑定目录由引擎宿主解释](https://docs.docker.com/engine/storage/bind-mounts/#considerations-and-constraints)，不能直接照搬调用方容器路径。OrbStack 下应按引擎实际能访问的资源评估风险，不能简单等同于 macOS 全机 root。

如果硬要求是“所有组件都在一个 Linux Docker 环境里，同时保留 BoxLite”，现有 OrbStack 路径暂不满足。可另行验证 [Lima 的 VZ 嵌套虚拟化设置](https://github.com/lima-vm/lima/blob/42be58e6cdecbd78b04cd243ae46a39b4a26fa4c/templates/default.yaml#L687-L700)，在独立 Linux VM 里运行对应 Docker 引擎。硬件和系统满足文档所列代际门槛，实际 KVM、BoxLite 和容器权限组合尚未验证。该方案多维护一套 Linux 环境，不必先替换现有 OrbStack。

## 建议怎样验证外置执行

下面是待验证的设计，仓库尚未实现。先做一个任务从创建到重启回收的完整实验，再决定是否长期维护这个接口。

1. **只分出执行职责。** [FastAPI、Pydantic AI 和 DBOS](../architecture/agent-platform-v2.md#L19-L36)继续共用一个业务进程，保留[进程锁和数据目录锁](../../apps/server/src/orchmesh/platform/worker.py#L21-L38)。执行进程独占 BoxLite 数据目录，只管理虚拟机、句柄、获准文件和命令。它不启动第二套 Agent、DBOS 工作流或补偿队列。若“单进程”还要求绝无额外常驻执行服务，就选 Linux 内嵌路径。
2. **验证最小通信权限。** 由应用通过 [OrbStack 的 host.docker.internal](https://docs.orbstack.dev/docker/network#connecting-to-servers-on-mac)访问 Mac。实测监听范围、容器可达性、认证与拒绝未授权调用，限制到预期调用方，跨主机用加密认证。这个域名只解决寻址。[原生 serve 默认回环监听，非回环必须设密钥](https://github.com/boxlite-ai/boxlite/blob/fc65419699906b41aa5e960a9e8495ade19a5395/src/cli/src/commands/serve/mod.rs#L1441-L1475)，密钥也不包含 OrchMesh 的任务授权。
3. **先证实文件隔离。** 让两个任务各自接收不同输入，验证只有获准内容可见，输入和技能只读，运行时新增文件可用，默认断网，依赖域名只对获准任务开放。等待时保存工作区并释放 VM，回答后可恢复文件，另一任务不能读到临时目录或未领取成果。
4. **再证实故障恢复。** 沿用[任务 ID 和代次组成的创建键](../../apps/server/src/orchmesh/platform/sandboxes.py#L145-L185)，绑定执行端身份、实例 ID、策略和镜像摘要。分别在创建后未回包、写命令中断、删除后未提交时重启应用或执行端，并测试容器重建和宿主重启。重试先查原绑定，拒绝旧代请求，每个 Task 至多一台活跃 VM。结果未知的写命令进入核实，不重发。无法确认退出时保留名额，待原执行端核实后再释放。
5. **统一验收口径。** 对照[既有 Linux 验收记录](../development/task-runtime-v2.md#L554-L566)，在目标部署形态分别验证 `make test-sandbox`、`make test-sandbox-network`、`make test-restore` 和 `make test-platform-recovery` 所覆盖的行为。现有[恢复](../../scripts/acceptance/sandbox_recovery.py#L250-L266)和[网络](../../scripts/acceptance/sandbox_network.py#L54-L69)脚本直接检查本机 PID，外置版需改为核对执行端证据。Linux 裸机历史结果、Mac SDK 冒烟结果都不能替代容器重建和断线实验。

**决策点**　若 Mac 原生执行进程无法可靠确认退出或维持只读授权，保留 OrbStack 做开发和应用托管，用受控 Linux/KVM 执行端。若生产根本不需要把 VM 管理拆开，且 Linux 应用容器能以可接受的权限通过上述验收，就保留内嵌管理，减少一个需要长期维护的服务。

## 应用容器重建实验

2026-12-23 在 OrbStack 的 Linux ARM64 引擎上用 `80ca0ab` 构建了临时业务镜像。沿用锁定的服务端依赖、前端构建产物和 `orchmesh run`。独立内网里运行 PostgreSQL 16.10 和[验收用脚本模型](../../scripts/acceptance/harness.py)，通过 HTTP 验证。没有使用真实模型、浏览器或生产数据。临时镜像没有 Git，未测管理员从 Git 导入 Skill。

应用使用 UID/GID 10001、只读根文件系统、可写的 `/tmp` 临时盘和持久卷 `/data`，设置 `--cap-drop ALL --security-opt no-new-privileges --pids-limit 200`。未挂载 Docker socket，未开放宿主端口。

| 场景 | 实测结果 |
| --- | --- |
| 首次启动 | 首页、`/api/health`、登录、聊天和只读 Skill 通过。请求在工作区执行命令时返回 `SANDBOX_HOST`，没有退回宿主执行 |
| 等用户回答时强停 | 对应用容器发 SIGKILL 并移除。新容器沿用同一镜像、数据库和数据卷。原登录有效，原任务和问题仍在，回答后成功完成，未重复创建该任务。新容器正常停机退出码为 0 |
| 同时启动第二个应用容器 | 共享数据卷时，第二个进程在[运行锁](../../apps/server/src/orchmesh/platform/worker.py#L21-L38)处被拒绝。日志显示此前已进入 [Alembic 迁移](../../apps/server/src/orchmesh/serve.py#L12-L24)。锁不能保护迁移，跨版本升级仍按[手册](../development/task-runtime-v2.md#从旧版切换)排空、停服、备份、单实例切换 |

**健康检查和执行能力要分开判断。** 本机业务接口正常，BoxLite 初始化却报告 KVM 不可用。建议保留轻量存活检查，发布前另用真实临时 VM 完成启动、受限命令执行、停止和删除验证。执行验收失败就不能把工作区标为可用。

**进程检查的适用范围。** 两个同时运行的容器 A 和 B 使用不同 PID 命名空间。A 的 PID 1 是 `sleep`，B 的 PID 1 是 Python。两者系统启动标识相同，进程启动时间不同。在 B 中用 A 的记录调用 [still_running](../../apps/server/src/orchmesh/platform/boxes.py#L19-L35) 返回假，随后在 A 中确认原进程仍在。另将 SDK 按名称和 ID 查询都模拟为无结果，[Boxes.stop](../../apps/server/src/orchmesh/platform/boxes.py#L188-L245) 返回已删除、已退出。未运行 VM，也未执行数据库释放事务。

这说明跨容器查 PID 可能误判，尚未证明重建会遗留 VM。[Linux PID 命名空间](https://man7.org/linux/man-pages/man7/pid_namespaces.7.html)的 1 号进程退出时，内核会终止同一命名空间内的其余进程。目标机上要从宿主核对实际 shim 的归属和退出情况，再与重建后同一 BoxLite 数据目录、实例 ID 和任务记录比对。无法确认退出时保留名额，禁止再次写入。

**目标 Linux 上的权限验证。** 起点为非 root 账号、KVM 设备及对应设备组权限。保留默认安全策略，逐项检查以下条件。

- 本机受限容器的 `unshare --user` 返回 `Operation not permitted`，原因未定位。[BoxLite 0.10.8 的 bubblewrap 实现](https://github.com/boxlite-ai/boxlite/blob/v0.10.8/src/boxlite/src/jailer/sandbox/bwrap.rs#L32-L59)会检查用户命名空间。需在目标机确认实际启用的隔离机制及其权限需求。
- 本机 cgroup v2 挂载只读。单独的探测容器能读到设置的 1 CPU、512 MiB 和 80 个进程上限。这些是[整个容器的配额](https://docs.docker.com/engine/containers/resource_constraints/)。上述 BoxLite 实现创建 cgroup 失败时可告警后继续。必须检查实际资源限制，并发运行两个任务，验证一个任务触及上限时另一个任务及 API 仍能响应。

## 生产部署复评

**建议先保留 BoxLite，验证 Linux Docker 部署的权限和恢复能力。** 若业务容器必须拿到整机管理权限，优先把 VM 管理独立出来。若要向互不信任的租户开放执行，直接把独立执行环境列为首选，另做租户隔离验收。这里沿用 [README 的个人和小型可信团队范围](../../README.md#L158)，仍把上传文件、Skill 和模型生成的代码当作不可信输入。尚未批准更改运行架构。

### 哪些旧结论仍然有效

- [12 月 17 日的十款方案对照](agent-sandbox-industry-and-security-20261217.md)涵盖托管、私有化、开发工具和集群编排。部署方式和隔离强度是两个问题。按 [12 月 19 日确定的自托管路线](orchmesh-technical-roadmap-20261219.md#L9)，暂不引入付费托管沙盒或第二条执行路径。
- [12 月 18 日 Cube 联调](pydantic-cube-e2b-20261218.md)验证了部分 E2B 协议，在开启每实例令牌后首次文件请求报 403。实验使用早期 Harness 和部分 Cube 组件，不能据此认定新版也必然失败。[Cube 回收分析](cubesandbox-exit-evidence-20261218.md)给出的是有条件的源码反例，未在集群复现。
- [v2.22 故障验收](../development/task-runtime-v2.md#v222-故障验收)已经在 Linux/KVM 上覆盖等待、撤权、恢复和删除后事务回滚。当前跨任务使用[已校验的文件归档](../../apps/server/src/orchmesh/platform/workfiles.py#L158-L218)，无需按旧方案把上轮可写目录交给新 VM。旧 VM 是否已退出仍影响撤权和容量。尚缺业务容器重建后的同等证据。

### 四个自托管候选

| 候选 | 能复用的能力 | 关键限制和选择条件 |
| --- | --- | --- |
| BoxLite 本地 SDK | 现有 Harness、只读授权目录、网络策略、文件封存和回收检查 | **首选基线**。先在目标 Linux 上测试非 root、无全特权、无 Docker socket 的业务容器。若必须分离权限，可把本地 SDK 和 Harness 一起放到执行端，代价是新增受认证的操作接口、材料传递和重启核对 |
| E2B Embed | 自托管 Firecracker、单机 Compose、[Harness 的 E2B 后端](https://github.com/pydantic/pydantic-ai/tree/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/e2b_sandbox) | **现成外置平台优先对照**。[官方建议专用主机或虚机](https://github.com/e2b-dev/runtime/blob/304090c7c45ed3076af8276a95a363ced9c078e5/self-host.md#L5-L16)，涉及内核、网络和[内部端口保护](https://github.com/e2b-dev/runtime/blob/304090c7c45ed3076af8276a95a363ced9c078e5/embed/docs/REFERENCE.md#L39-L68)。先验证自部署端点、只读材料、创建回执丢失和销毁查证，不能照搬云版结论 |
| CubeSandbox | 独立 microVM、已有 SDK 和联调经验 | [v0.9.1-rc2 的删除逻辑](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.1-rc2/CubeMaster/pkg/service/sandbox/sandbox_remove.go#L205-L268)仍按节点是否可查决定是否调用运行实例销毁。若平台无法取得节点侧退出证据，不能仅凭 204 归还名额 |
| OpenSandbox | [Harness 0.83 支持远端地址、卷、网络策略和重连](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/opensandbox_sandbox/_backend.py#L258-L317) | [Fast Sandbox 的 Firecracker 路线](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/docs/architecture/fast-sandbox/index.md)依赖 Kubernetes。[Docker + Kata](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/docs/guides/secure-container.md)另有 VM 隔离，但 [Kata 的 Docker 指南](https://github.com/kata-containers/kata-containers/blob/main/docs/how-to/how-to-use-kata-with-docker.md)只测试 QEMU，所述 Go 运行时已弃用。涉及改变当前禁止 Docker 执行 Agent 代码的约定，暂不选用 |

**版本核对。** 本机用 `Boxes.options` 构造请求，BoxLite 0.10.8 REST 客户端在联网前拒绝宿主目录挂载。[0.17.4 的 REST 接口](https://github.com/boxlite-ai/boxlite/blob/v0.17.4/docs/guides/volumes.md#L83-L119)支持服务端托管卷只读挂载，仍不能传客户端目录。锁定的 Harness 0.83.0 和[上游 0.84.0](https://github.com/pydantic/pydantic-ai/blob/v2.84.0/src/pydantic_ai_harness/pyproject.toml#L98)均要求 BoxLite 低于 0.11。升级前要验证授权材料如何进入服务端卷，运行中追加、撤权和旧执行者回收如何处理。不要强行跳过依赖约束。

### 让同一笔订单决定选型

用户只授权一张订单给报价助手，另有一个私有附件。助手写完报价后，管理员紧急撤销 Skill，此时应用容器被重建。要求新进程核对原任务，拒绝过期操作，确认旧 VM 退出，只恢复已授权且已保存的文件。分别在三个时间点注入中断。

| 中断点 | 通过条件 |
| --- | --- |
| 已创建 VM、未收到回执 | 按原创建键找回或明确阻塞。无第二台活跃 VM，私有附件始终不可见 |
| 写入完成、回执未落库 | 不重发写命令。撤权后不发布未确认成果。旧进程仍活着或身份不明时，保留名额并显示原因 |
| 已删除 VM、释放事务尚未提交 | 重建后能复核原实例已退出，复用已封存且仍获授权的版本，名额只归还一次。不能仅凭新容器内找不到旧 PID 判断成功 |

在同一台 Linux/KVM 机器、相同镜像和任务负载下，对比从申请到首次命令成功的时间、峰值内存和磁盘、撤权到确认退出耗时、重建后遗留的实例数。再跑[文件交付](../../scripts/acceptance/sandbox_delivery.py)、[网络白名单](../../scripts/acceptance/sandbox_network.py)和[还原](../../scripts/acceptance/restore.py)。现有平台负责权限、调度与结算。若拆出执行服务，只转移 VM 和命令管理。以上是待验证方案，本轮没有在生产机部署或跑对比压测。
