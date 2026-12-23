# OrchMesh 生产沙盒选型与普通 ECS 的部署限制

2026-12-23 · research 分支 `80ca0ab` · 目标机只读检查、项目代码与上游资料核对。未安装软件、修改主机配置或启动沙盒。未做付费测试。

**首版建议保留 BoxLite，以一台支持 KVM 的 Linux 机器为完整部署目标。** 沿用[小型可信团队、单机部署](../../README.md#L158)和[自托管、只维护一条执行路径](orchmesh-technical-roadmap-20261219.md#L9)的范围。目前没有要求所有客户的普通 ECS 都能单机执行任意代码。先复用可用的 KVM 环境验证 Docker 部署，再决定是否需要采购。

理由是现有 [v2.22 故障验收](../development/task-runtime-v2.md#v222-故障验收)已在 Linux/KVM 上跑过真实 VM 的撤权、强停服务、文件恢复和按域名联网。服务在向报价单追加一行后崩溃，恢复时不能多写一行，也不能让刚被撤权的任务继续读材料。换后端仍要逐项验证这些行为。现有[业务容器重建实验](sandbox-deployment-20261223.md#应用容器重建实验)只覆盖无需 VM 的任务，尚缺容器内真实 VM 的最小权限与重建验收。

## 部署边界与成本

只读核实的实例为 `ecs.c6.2xlarge`，8 vCPU、16 GiB，Ubuntu 24.04 x86_64。8 个 vCPU 均无 VMX，系统没有 `/dev/kvm`。系统显示的 KVM 是外层虚拟化平台。[阿里云的规格限制](https://help.aliyun.com/zh/ecs/user-guide/limitations)仅列出弹性裸金属和超级计算集群支持二次虚拟化。[BoxLite 的 Linux 要求](https://docs.boxlite.ai/)和[当前应用检查](../../apps/server/src/orchmesh/platform/boxes.py#L45-L56)均要求本机 KVM。给容器加权限或把沙盒拆到同机另一容器都解决不了。

| 约束 | 选择 | 成本及主要风险 |
| --- | --- | --- |
| 能选择完整部署的主机 | 单台 Linux/KVM + BoxLite | 代码改动最少。先核对已有机器，按目标地域询价。阿里云可评估[弹性裸金属](https://help.aliyun.com/zh/ecs/user-guide/elastic-bare-metal-server-overview)。其他云也有[可开启嵌套 KVM 的虚拟实例](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/amazon-ec2-nested-virtualization.html)，需核对可购地域、数据存放和实测性能 |
| 业务必须留在普通 ECS，另有 KVM 执行机 | 业务与数据库保留，单独部署执行端 | 多维护一台机器和一套受认证接口。当前版本不能仅换 URL，需处理[授权材料传输、远程调用和退出核验](sandbox-deployment-20261223.md#为什么现有版本不能直接改成远程地址)。若允许整套服务放在 KVM 主机上，优先省去这次拆分 |
| 必须在普通 ECS 单机自托管 | 评估专用执行进程 + Docker + gVisor | 可省去新增主机。代价是改变隔离模型，补齐网络、授权、限额、故障回收与兼容性验收。见下文 |
| 允许把任务交给云服务 | 评估阿里云 FC 第二代云沙箱 | 省去宿主维护，增加按量账单、外部依赖和数据处理边界。与当前自托管决策冲突，仅作成本参照 |

**托管成本示例。** 按[中国内地 Std 按量价](https://help.aliyun.com/zh/functioncompute/pay-as-you-go-of-fc-agent-sandbox)，假设每次任务使用 2 vCPU、4 GiB 内存、15 GiB 磁盘，活跃 3 分钟即销毁。每小时为 `2 × 0.078 + 4 × 0.039 = 0.312` 元。每天 100 次、30 天合计 150 个沙箱小时，约 **46.8 元/月**。每天 1,000 次约 **468 元/月**。只计假定的活跃时长，未计快照、预热、外部存储、流量、模型和业务机费用。实际要测从创建直到销毁的时长，不能只算脚本 CPU 时间。未取得目标地域自托管主机报价或实际负载，不能据此判断总成本高低。

[FC 第二代使用 microVM](https://help.aliyun.com/zh/functioncompute/build-a-custom-image-template)，支持[限制出网与公网访问鉴权](https://help.aliyun.com/zh/functioncompute/network-access-control)，但 [E2B 协议只部分兼容](https://help.aliyun.com/zh/functioncompute/e2b-compatibility-explanation)，Volume 尚不兼容。还需证明文件只读、撤权与终止效果。[当前 Harness 的 E2B 代码](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/e2b_sandbox/_backend.py#L613-L652)说明创建回执丢失后无法自行找回实例，且超时策略是暂停。须在执行端解决创建核对和最终销毁。

## 为什么 gVisor 可试

**若普通 ECS 单机部署成为硬要求，建议先验证专用执行进程调用 Docker + gVisor 的断网任务。** [项目约定](../../AGENTS.md#data--contributions)禁止 Docker 执行 Agent 代码。下文三条容器路线都会改变当前每个工作区使用独立 VM 的设计，需先决定是否接受，再做原型。无法建立隔离时继续拒绝执行。

[gVisor 的 systrap](https://gvisor.dev/docs/architecture_guide/platforms/#systrap) 用 seccomp 拦截系统调用，交给用户态内核处理，适合无硬件虚拟化的云主机。[runsc 20261221.0 源码](https://github.com/gvisor/gvisor/blob/release-20261221.0/runsc/config/flags.go#L110)默认选它。与[普通容器、独立客体内核的 VM](https://gvisor.dev/docs/architecture_guide/security/)相比，宿主暴露的系统调用面缩小，隔离仍依赖宿主的进程保护机制。上传文件、Skill 和生成的代码都按不可信处理。

[安装要求](https://gvisor.dev/docs/user_guide/install/)为 Linux 5.9 以上、支持 x86_64。若用 [systemd 驱动](https://gvisor.dev/docs/user_guide/systemd/)，还需 systemd 244 以上和统一 cgroup v2。需核验实际内核、seccomp、驱动和配额。按[官方 Docker 接入方式](https://gvisor.dev/docs/user_guide/quick_start/docker/)注册运行时涉及重启引擎，应提前安排维护窗口。仅为任务显式选 `--runtime=runsc`，由执行端验证实际运行时和平台参数。缺失时拒绝创建，禁止回退到普通容器。

本次只读检查见到 Linux 6.8、systemd 255、cgroup v2 的 CPU、内存和进程控制器，以及 seccomp 的 `trap` 动作。系统启用了 [Ubuntu 的非特权用户命名空间限制](https://documentation.ubuntu.com/release-notes/24.04/)。未发现 Docker 或 runsc 命令。基础条件符合，仍需用目标服务账号和默认安全策略实测，保留 AppArmor 保护。

## 三种接法的代价

| 接法 | 可复用部分 | 生产前仍要解决 |
| --- | --- | --- |
| 专用执行进程 → Docker → runsc | 现有 [Harness 0.83.0 的 DockerContainerBackend](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/docker_container/_backend.py#L278-L310) 可通过 `docker_args` 指定运行时、只读卷、配额。`allow_internet_access=False` 使用 [Docker 断网模式](https://docs.docker.com/engine/network/drivers/none/)，命令走 `docker exec`，无需给任务开监听端口 | [上游验证用的是 runc 和 crun](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/docker_container/_backend.py#L1-L21)。[创建时随机命名，按引用接回会启动已停止容器](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/docker_container/_backend.py#L394-L452)。要先持久化任务代次和创建标识，按标签和不可变容器 ID 对账，查退出时绝不能调用会启动容器的接口 |
| OpenSandbox → Docker → runsc | [Harness 后端](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/opensandbox_sandbox/_backend.py#L258-L317) 支持远端连接、卷和重连。服务有[宿主目录校验](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/server/opensandbox_server/services/docker/volumes.py#L167-L201)、[只读绑定](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/server/opensandbox_server/services/docker/volumes.py#L406-L420)、[重启重建到期计时器](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/server/opensandbox_server/services/docker/docker_service.py#L461-L539)和[同步删除容器](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/server/opensandbox_server/services/docker/docker_service.py#L1223-L1281) | 新增服务、SDK、沙盒内的命令和文件服务 `execd` 及网络防护。当前版本的网络策略与 gVisor 冲突，详见下节。已有能力抵消不了单机接入成本 |
| 专用执行进程 → runsc | [OCI 接口](https://gvisor.dev/docs/user_guide/quick_start/oci/)可直接使用解包的 rootfs 和 `config.json`，运行时无需 Docker 引擎，可[禁用外部网络](https://gvisor.dev/docs/user_guide/networking/) | [已有构建](../../apps/server/src/orchmesh/cli.py#L60-L98)输出 OCI 镜像目录，还要准备每任务独立文件系统、挂载、配额、命令与文件接口、退出清理和重启核对。仅在明确要求执行端不能接触 Docker 引擎时优先考虑 |

两种 Docker 路线都应把[引擎权限](https://docs.docker.com/engine/security/#docker-daemon-attack-surface)留在可信执行端。业务应用和任务均不挂 socket，执行端只接受经过认证、绑定任务代次的受限操作。镜像摘要、运行参数与宿主路径由执行端决定。继续由平台负责授权、DBOS 调度和回收结算。

## OpenSandbox 的实际限制

- **版本要分开核验。** [release-1.3.1](https://github.com/opensandbox-group/OpenSandbox/releases/tag/release-1.3.1) 的[配置](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/docs/guides/secure-container.md#L60-L68)为 `runtime.type="docker"`、`secure_runtime.type="gvisor"`、`docker_runtime="runsc"`。[创建代码](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/server/opensandbox_server/services/docker/container_ops.py#L462-L466)确实传入运行时。[示例 Compose](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/server/docker-compose.example.yaml#L17-L65)仍引用 server 1.1.0 和 execd 1.3.0。[Harness 的联调记录](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/opensandbox_sandbox/_backend.py#L1-L18)针对 server 1.2.0，[本仓库依赖](../../apps/server/pyproject.toml#L9-L24)只选了 BoxLite 扩展。
- **断网配置会在创建时失败。** [Harness](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/opensandbox_sandbox/_backend.py#L328-L340) 将 `allow_internet_access=False` 转成默认拒绝的 `networkPolicy`。[Docker 创建校验](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/server/opensandbox_server/services/docker/networking.py#L200-L251)调用[运行时检查](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/server/opensandbox_server/services/validators.py#L572-L608)，因 gVisor 不支持该出口组件所需的 nftables 规则而返回 400。删去策略无法保证断网。[单机模式](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/docs/architecture/network/single-host-network.md#L8-L29)依靠网络访问 execd，改成 `none` 后还需证明命令和文件通道可达。Docker 后端也拒绝 [`secureAccess: true`](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/docs/guides/secure-access.md#L13-L19)，需另行隔离控制接口和各任务端口。
- **到期和回收要分别判断。** [到期删除失败会重试](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/server/opensandbox_server/services/docker/docker_service.py#L427-L444)。即使正常删除成功，也要处理创建或删除回执丢失、平台事务回滚。[Docker 快照另有运行参数要求](https://github.com/opensandbox-group/OpenSandbox/blob/release-1.3.1/docs/guides/secure-container.md#L21-L30)，优先复用[已校验的工作区归档](../../apps/server/src/orchmesh/platform/workfiles.py#L60-L115)，避免把整个容器当成后续任务的授权材料。

## 决定能否上线的实验

先用相同镜像内容和同一组订单样本，在 Linux/KVM 上复验 BoxLite。若业务容器必须获得全特权、挂载 Docker socket 或共享宿主 PID，暂停内嵌部署，评估同机专用执行进程。如果要交付普通 ECS 版本，再在隔离测试机上按相同标准核验 gVisor。两者都沿用[文件交付](../../scripts/acceptance/sandbox_delivery.py)、[故障恢复](../../scripts/acceptance/sandbox_recovery.py)、[网络策略](../../scripts/acceptance/sandbox_network.py)和[还原](../../scripts/acceptance/restore.py)的业务断言，实例身份和进程检查按后端改写。

1. **文件与网络。** 两个报价任务只给其中一个订单，另有未授权附件。沿用[专用只读授权树和独立可写工作区](../../apps/server/src/orchmesh/platform/boxes.py#L94-L138)，验证运行中追加可见、不可篡改、任务互不可读。保留 [gVisor 共享挂载的默认更新检查](https://gvisor.dev/docs/user_guide/filesystem/#exclusive-bind-mounts)。断网时验证无法访问宿主、云元数据、数据库及其他任务。需要下载依赖时，另验沙盒外强制出口控制，仅允许授权域名，封住直连和非授权解析。只跑通断网任务仍不能交付原有联网能力。
2. **撤权与恢复。** 按[既有故障场景](sandbox-deployment-20261223.md#让同一笔订单决定选型)，在创建后、写入后、删除后分别丢失回执，撤权并重启应用、执行进程或宿主。每任务至多一个活跃实例，旧代请求失效，未知写入不重发。执行端核实原实例及其进程退出才能[释放名额](../../apps/server/src/orchmesh/platform/sandboxes.py#L331-L409)。正常等待保存文件并释放，撤权不发布未确认成果。
3. **容量和兼容性。** 用[项目镜像](../../deploy/sandbox.Dockerfile)实跑 Python、Node、编译、归档和大量小文件操作。[Linux 接口覆盖](https://gvisor.dev/docs/user_guide/compatibility/)和 [I/O 开销](https://gvisor.dev/docs/user_guide/production/)随负载而异。按 1、2、4 个任务逐级测启动耗时、峰值内存、磁盘、进程数、回收耗时及 API 和数据库响应，验证单任务超限不会拖垮整机。[默认四个名额](../development/task-runtime-v2.md#L17-L27)不能直接作为这台机器的安全并发量。
