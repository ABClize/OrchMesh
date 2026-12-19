# OrchMesh 任务沙盒选型

2026-12-17，基于 OrchMesh `9fe025b`、DSH `0.2.1-rc.3`。这是选型建议。只实测了现有 Docker 路径，候选方案按官方资料和源码评估。

十款行业方案、性能数据的测量口径和安全验收要求见[Agent 沙箱方案调研与安全基线](agent-sandbox-industry-and-security-20261217.md)。

## 现在怎么选

**保留 Docker + DSH SSH 作为默认方案，先补网络隔离和资源限制。** 适用范围沿用 [README](../../README.md#L110) 的个人或少量可信用户自托管。即使人可信，下载的依赖、上传的文档、第三方 Skill 也可能引入不可信指令。若允许陌生人提交任意代码或未经审查的 Skill，建议在开放前将执行迁到独立计算节点，优先验证 **CubeSandbox**，用 **Kata Containers** 做虚拟机隔离对照。

决定选型的是三个不同的问题。谁负责保留文件，谁负责隔离代码，谁负责批量供应执行环境。前者已有产品语义，后两者可以分别升级。

| 方案 | 隔离方式与网络 | 对现有执行链的影响 | 值得选择的条件 |
| --- | --- | --- | --- |
| 现有 Docker / runc | 共享宿主内核，当前默认桥接联网 | 已跑通 DSH 和持久工作区。需补出口、横向隔离与配额 | 单机可信使用，默认选它 |
| Docker + [gVisor](https://gvisor.dev/docs/architecture_guide/security/) | 用户态内核拦截系统调用。网络策略仍须独立设置 | 可按容器选择 [runsc](https://gvisor.dev/docs/user_guide/quick_start/docker/)，保留 Docker API。要测文件策略与大量小文件读写 | 想以较少代码改动降低宿主内核暴露，先验证兼容性 |
| [Kata Containers](https://github.com/kata-containers/kata-containers) | 每个沙盒有虚拟机边界，另配网络策略 | 可能保留 Docker 命令习惯，但[官方 Docker 指南](https://github.com/kata-containers/kata-containers/blob/main/docs/how-to/how-to-use-kata-with-docker.md)用的是已弃用的 Go runtime，仅测试 QEMU，Docker 26+ 要求该运行时 ≥3.29.0 | 已有 containerd / K8s，或只需要虚拟机隔离、不想运维整套沙盒服务 |
| [CubeSandbox v0.9.0](https://github.com/TencentCloud/CubeSandbox/releases/tag/v0.9.0) | 每实例独立内核的 KVM 微虚拟机，有按实例的网络规则 | 自建模板、SSH 通道、工作区挂载与回收适配，新增一套控制服务 | 需要自托管高隔离、多机供应、预热模板或暂停恢复，首选试点 |
| [OpenSandbox](https://github.com/opensandbox-group/OpenSandbox) | 管理 Docker、K8s 等后端。默认 runc，可选 Kata、gVisor 等 | 新增生命周期 API 和 execd，仍须接通 DSH。[兼容表](https://github.com/opensandbox-group/OpenSandbox/blob/c5e8bda6e1944b80c99cc42c192be19bc4757fb5/docs/guides/secure-container.md#compatibility-matrix)明确 gVisor 组合不支持其出口策略 sidecar | 多个产品共用沙盒服务，已有 K8s 或需要池化与统一接口 |
| [E2B Cloud](https://e2b.dev/security) | 托管 Firecracker 微虚拟机，[默认允许出网](https://docs.e2b.dev/network/internet-access) | 有 [SSH over WebSocket](https://docs.e2b.dev/sandbox/ssh-access) 参考实现。[独立卷仍是私测](https://docs.e2b.dev/volumes)，文件锁、小文件和属主要验证 | 可以把任务文件和 Skill 交给第三方，愿意按运行时间付费以减少运维 |

上表的适用条件是工程判断。举一个托管成本量级，按 [E2B 公开单价](https://e2b.dev/pricing)，假定 2 vCPU、2 GiB，运行 1,000 次、每次 300 秒，计算与内存共约 11.10 美元，即 300,000 × (0.000028 + 0.000009)。未计套餐、磁盘、流量与优惠。实际要量运行秒数，等待用户时若沙盒继续运行也会产生费用。该规格与本机不同，不能用这个例子推算真实月账单。

## OrchMesh 换沙盒时必须保住什么

例如用户让智能体整理表格，第二轮又让它复用脚本重算。第一轮的机器可以销毁，脚本要在，第一版下载链接也要继续指向原文件。此时恢复整台机器的内存并非必要。若中途委派给两个智能体，两个子任务还要分开写文件。

- [任务启动](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L678-L720)和[远程工具装配](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-remote.mjs)分两步。无 Skill 且无需执行时不分配容器。绑定 Skill 后首次模型请求前就需要 SSH 文件服务，获准执行后才提供写入、命令、搜索和交付。启动成本也会影响只读任务。
- [沙盒供给](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sandbox.py#L41-L225)按 Task 创建和回收。主对话按账号与对话复用工作区，子任务独立。输入以 node 身份安全导入。技能、依赖、公钥和 rg 只读挂载。Docker socket、模型密钥与 Session 不挂进容器。
- [官方 SSH 组件](https://github.com/deepseek-ai/deepseek-harness/blob/22ddee3792402c3e70ec5f86a63c3e3e895a2f60/packages/ssh/ssh/README.zh.md)需要 OpenSSH 连接复用、Unix socket 转发、严格主机密钥校验和匹配的 helper。只支持远程运行一条命令，不能证明能保持原子编辑、流式输出和取消行为。
- [成果捕获](../../apps/server/src/orchmesh/platform/artifacts.py)、[回收](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/task_workspace.py)与[工作区规则](../development/task-workspace-lifecycle.md)要求先封存、校验成果和确认写入者退出，再回收。等待提问或子任务期间保留环境。回收失败有持久标记，下一次接管前重试。沙盒快照无法证明外部操作是否已发生。继续由 DBOS 管等待和调度、DSH 管 Session 和工具，见[恢复约束](../architecture/agent-platform-v1.md#L109-L127)。

## 本机基线

在本机 Linux x86_64、Docker 29.10.2、默认 runc、Node 24.21.0 上使用已缓存镜像 `orchmesh-sandbox:0.2.1-rc.3`（ID 前缀 `38c27bd8ca5e`）。使用临时目录、合成 Task 和随机 ID，直接调用真实 Sandboxes.start / read_file / release。参照[仓库 SSH 探针](phase-a-probes/ssh/probe.mjs)装配锁定的 DSH SSH 文件、进程和沙盒插件。每个任务都新建容器和 SSH 客户端密钥。

| 单任务耗时，毫秒，中位数（最小至最大） | 串行 12 次 | 并发 4，3 批共 12 次 |
| --- | ---: | ---: |
| 创建到 SSH 探活成功 | 388（371–423） | 456.5（404–482） |
| 从同一起点到 DSH 探针进程退出 | 881（863–1,085） | 984（926–1,043） |
| 另计受控导出小文件 | 74（70–100） | 78（73–104） |
| 另计释放容器 | 202.5（186–233） | 284（189–427） |

第二行包含第一行。串行复用一个对话，并发组每批四个不同对话。每个对话首次由 DSH 写文件，后续任务读回上轮结果。每次再通过 DSH 限制下的 Bash 写文件、确认用户为 node、读回并退出，随后从平台导出校验。24/24 通过，均选择 `landlock-run` 并报告 `full`，仅指该文件策略的强制执行等级。另跑[离线 Skill 检查](../../scripts/check-sandbox-skills.py)，校验、打包、只读挂载、venv/pip 通过。测试容器已清理。

这次没有拉镜像、处理真实附件、调用模型、走 DBOS 排队或测浏览器。小样本不能给出容量上限和稳定的长尾延迟。历史[验收记录](../development/platform-acceptance.md)与本次探针分开看。

[CubeBench v0.7.3 §2–3](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/blog/posts/2026-10-28-cubebench-073.md#32-cold-start-latency-and-concurrency-scaling)在 96 逻辑 CPU、375 GiB 裸机上，以 2 vCPU、2000 MiB、预热模板、单并发 20 个成功请求测得创建均值 41.0 ms、P95 52.3 ms。它没测 OrchMesh 的 SSH 身份初始化、工具装配、受限读写和导出。**不能据此计算迁移提速倍数。** 即便只看本机，创建之后的工作也占了相当一部分时间。

## bubblewrap 和 CubeSandbox 各管什么

以“读一份表格，执行 Python，导出报告”为例，CubeSandbox 可以提供执行整项任务的微虚拟机。DSH 可以在那台机器里用 bubblewrap 限制 Python 进程能看见和修改哪些目录。两层可以配合，能否配合取决于目标系统允许的操作。

| 对比项 | bubblewrap（bwrap） | CubeSandbox |
| --- | --- | --- |
| 作用对象 | 一条命令及其子进程，使用当前 Linux 内核 | 一整个执行环境，使用独立的客体 Linux 内核 |
| 文件 | 从空的挂载视图开始，由调用者指定可见目录和读写权限 | 模板提供系统，另外挂载工作区或卷。虚拟机内仍需控制每条命令的权限 |
| 网络 | 可选独立网络命名空间。当前 DSH 参数没有启用它 | 有按实例配置的出站规则，默认允许公网 |
| 生命周期 | 命令结束后临时环境随进程退出清理，写入可写绑定目录的文件保留 | 可以创建、暂停、恢复和销毁实例，工作区和成果生命周期由平台协调 |
| 运维 | 需要可用的 Linux 命名空间与正确的启动策略，资源配额另管 | 需要虚拟化、模板、存储和控制服务。适合有跨租户隔离或实例管理需求时评估 |

依据为 [bubblewrap 官方安全说明](https://github.com/containers/bubblewrap#sandbox-security)、[Debian Bookworm 参数手册](https://manpages.debian.org/bookworm/bubblewrap/bwrap.1.en.html)、[Cube 架构](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/architecture/overview.md)和[出口规则](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/network-policy.md#L46-L66)。没有把单个进程的启动和整台微虚拟机的创建拿来计算性能倍数。

**本机复核。** 在上述 24 次基线之外，通过 [Sandboxes.start](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sandbox.py#L60-L225) 创建一个临时任务容器，经 SSH 以 node 用户运行镜像内的 bubblewrap 0.8.0。按锁定包 `@deepseek-ai/dsh-sandbox-local/lib/index.js` 的 `bwrapProfileArgs` 和 `defaultProbeBwrap` 分别测试只读、workspace-write 两组参数，命令均为 `true`。两次都返回退出码 1，报 `No permissions to create new namespace`。同环境 `landlock-run --probe` 返回 0，报告 fully enforced。临时容器已删除。未区分具体由哪项系统或容器策略拦截，结果不外推至 Cube 客体或宿主原生环境。

**对选型的影响。** 当前 DSH 的 bwrap 参数包含 `--ro-bind / /`，允许读取执行环境内按用户权限可读的文件，只限制写入范围，且没有 `--unshare-net`。若原样移到宿主执行，可读根目录将变成宿主的根目录。因此不建议删除外层任务容器、直接套用当前参数运行宿主 Shell。也不建议为了让 bwrap 通过而放宽整个容器的权限。

## CubeSandbox 能否保留 DSH

有可行路线，首个试验应验证受限命令，再做性能对比。以下按 [12 月 11 日平台版 v0.9.0](https://github.com/TencentCloud/CubeSandbox/releases/tag/v0.9.0) 核对。[12 月 16 日发布](https://github.com/TencentCloud/CubeSandbox/releases/tag/kernel-release-20261216-1)单独提供内核。项目采用 [Apache-2.0](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/LICENSE)。

1. **先测内层文件限制。** DSH 的 [Linux 后端选择顺序](https://github.com/deepseek-ai/deepseek-harness/blob/22ddee3792402c3e70ec5f86a63c3e3e895a2f60/packages/sandbox/sandbox-local/README.zh.md)是 bubblewrap 再 Landlock。本机实际走后者。Cube 的[裸机版客体内核构建流程](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/.github/workflows/release-kernel.yml#L127-L141)使用的 [x86_64 配置](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/configs/kernel-oc9.x86_64.config#L4145)未启用 Landlock，[后续独立内核标签](https://github.com/TencentCloud/CubeSandbox/blob/kernel-release-20261216-1/configs/kernel-oc9.x86_64.config#L4145)也一样。配置启用了用户和 PID 命名空间，bubblewrap 仍可能工作。应以 node 身份跑真实 DSH，确认允许工作区写入、拒绝越界写入且仍报告 full。不能凭配置断言所有镜像都会失败。gVisor 也需同测，[amd64 兼容表](https://gvisor.dev/docs/user_guide/compatibility/linux/amd64/)列出 Landlock 仅支持 ABI 1，须查实际后端与强制等级。
2. **模板和 SSH。** [现有镜像](../../deploy/sandbox.Dockerfile)只启动 sshd，[Cube 模板](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/templates.md#L11-L53)需 HTTP 就绪探针。将固定版本的 helper 和 rg 烘入镜像，任务身份材料在实例创建后注入。可试用[声明端口查询](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/sdk/python/cubesandbox/sandbox.py#L221-L249)接入私网 SSH。查询默认关闭，直连绕过 CubeProxy 流量令牌，暂停恢复或节点重启后地址会变。须限制来源、可信地取得每实例主机公钥、重建连接并验证转发。仅能连上终端还不够。
3. **文件与持久性。** [host-mount](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/examples/host-mount/README.md#L23-L62)支持只读与读写目录。路径属于 Cubelet 计算节点，默认允许前缀为 `/data/shared/`，[恢复绑定原节点](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/CubeMaster/pkg/service/sandbox/hostdir_mount.go#L37-L40)。独立计算节点看不到本机工作区，须按归属将数据放到计算节点，或采用[持久卷](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/volume.md)并验证文件锁、原子替换和单写入者。保留非 root 安全复制及受限二进制导出。[Python commands.run](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/sdk/python/cubesandbox/_commands.py#L240-L292)默认 root、关闭 stdin、[按 UTF-8 解码输出](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/sdk/python/cubesandbox/_commands.py#L394-L400)，不宜直接替换当前 docker exec 的字节流。优先复用 SSH 二进制通道。
4. **网络与管理权限。** [架构概览](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/architecture/overview.md)提及零信任出口，[具体配置](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/network-policy.md#L46-L66)写明默认放行公网并拦截若干内网段。以具体配置为准，创建和[每次更新](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/network-policy.md#L312-L318)均显式拒绝默认出网，按需放行。还需限制[公开入口](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/restrict-public-access.md)，启用 [CubeAPI 鉴权](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/authentication.md)，把[默认监听所有网卡的管理服务](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/network-hardening.md#L1-L35)放进隔离管理网。独立内核不能替代这些设置。
5. **等待与恢复。** [默认空闲超时动作是销毁](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/lifecycle.md#L75-L83)。必须保存 Task 与沙盒实例绑定，使等待、续期、重连、成果封存和销毁顺序一致。暂停或回滚机器后，外部数据库、已交付文件、已发送请求的状态不会随之回滚。
6. **环境成本。** [裸机指南](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/bare-metal-deploy.md#L11-L23)列出 KVM、root、Docker、至少 8 GB 内存和 50 GB 可用磁盘。[快速部署](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/quickstart.md#L31-L47)要求为 `/data/cubelet` 提供支持 reflink 的 XFS。本机 /dev/kvm 可读写，/data 所在文件系统为 ext4，当前挂载表未见 XFS。未访问受限目录内容、未创建虚拟机。标准部署另需维护 CubeMaster、Cubelet、代理及随附存储等服务，不建议直接改开发机。

## 近期先解决哪些问题

1. **分开控制入站、出站和任务间通信。** [启动参数](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sandbox.py#L116-L148)把 SSH 发布到宿主回环地址，但没有指定网络。本机默认 bridge 的容器互通开关开启，[Docker 默认桥接](https://docs.docker.com/engine/network/drivers/bridge/)允许同网容器通信。本次没有探测其他容器或内网。建议按任务隔离网络，保留可信服务到 SSH 的通道，默认拒绝访问宿主敏感服务、其他任务、内网及元数据地址。普通任务默认拒绝公网，需要装包的 Skill 经受控镜像源放行。单独约束[可信 worker 上的 Web 和 MCP](../architecture/execution-directories-and-permissions.md#7-mcp-和联网的范围)，关闭 web 工具无法阻止 Bash 联网。
2. **同时管住单任务和整机消耗。** 当前 1 GiB 内存、256 个进程，缺 CPU 硬上限和持久工作区磁盘硬配额。工作区是[宿主绑定目录](https://docs.docker.com/engine/storage/bind-mounts/)，容器销毁后文件仍占空间。应在存储层限制容量，监测空间和 inode。核对[配置项](../../apps/server/src/orchmesh/config.py#L114-L119)与[实际队列注册](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L220)，未见生产执行路径使用 max_active_runs 或 sandbox_idle_seconds，不能把默认值 4 和 300 当作生效的并发与回收保障。容量控制应让等待中的父任务释放执行槽，同时统计仍保留的沙盒。
3. **按同一套用例决定是否替换。** 用相同任务镜像内容、相同有效资源、相同附件和并发，分别测无 Skill、只读 Skill、Python 表格处理和并行委派。记录从申请到第一条受限工具成功、任务总时长、等待期驻留内存、导出和清理的 P50/P95 及失败率。必须通过跨账号和子任务隔离、只读技能、同会话续写、二进制文件摘要一致、断线取消、超时恢复、重复接管和回收失败重试。失败时不降级到宿主 Shell。只有现有方案无法满足实际信任边界、容量或延迟目标时，才承担新增运维成本。

**核查范围**　通读本地沙盒、远端插件装配、镜像和回收模块，查阅引擎、锁定依赖、架构和验收记录相关段落。外部证据来自上文链接的官方指南、发布说明、源码及基准报告相关章节。没有在本机部署候选方案，也没有完成生产安全审计、跨主机故障演练或真实模型回归。
