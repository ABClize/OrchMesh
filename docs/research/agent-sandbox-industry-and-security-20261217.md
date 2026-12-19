# Agent 沙箱方案调研与安全基线

核对日期为 2026-12-17。本文比较 10 款产品和开源项目，用于选型、设计评审和验收。OrchMesh 的实测数据、当前实现和迁移成本另见[任务沙盒选型](task-sandbox-selection-20261217.md)。

**选型时先确定三件事。** 谁提供计算资源，谁隔离不可信代码，谁决定这段代码能接触哪些数据和服务。三者可以分别由云平台、隔离运行时和应用授权层承担。例如，Kubernetes 可以给任务分配一台预热好的机器，但只有业务系统知道这次任务是否可以读取上一轮对话的附件。

## 一、行业方案

### 四种常见路线

| 路线 | 代表方案 | 首先要回答的问题 |
| --- | --- | --- |
| 云端托管 | E2B Cloud、Blaxel、Modal、Cloudflare、Northflank | 文件、日志和密钥能否交给提供商？使用自有云账号时，控制面和数据面分别在哪里？ |
| 私有化部署 | CubeSandbox、OpenSandbox、E2B 自部署 | 是否具备虚拟化、存储、网络和升级维护能力？需要独立内核，还是统一的沙箱管理接口？ |
| 开发与调试 | Docker Sandboxes、Daytona | 本地代码如何同步？终止环境后哪些文件会留存？编码工具如何使用凭证？ |
| 容器编排 | Kubernetes Agent Sandbox | 集群如何分配和回收环境？底层运行时、持久卷和网络策略由谁配置？ |

这四类按主要使用场景划分，可以重叠。E2B 按同一产品计一次。Daytona 也面向线上工作负载。自带云账号（BYOC）和完全自行运维需要分别评估。样本由选型需求指定，不用于估计市场份额。

### 十款方案对照

| 产品与交付方式 | 核心定位 | 典型功能 | 关键优势与适用条件 | 技术形态 |
| --- | --- | --- | --- | --- |
| E2B，商业云及开源自部署 | 给 Agent 提供独立 Linux 环境 | [执行、暂停、恢复和销毁](https://docs.e2b.dev/sandbox)，文件、快照和出站控制 | 应用可沿用 SDK 选择托管或自运维。云端连续运行窗口按套餐区分，Hobby 1 小时，Pro 24 小时，暂停可重置窗口 | [Firecracker 微虚拟机](https://e2b.dev/security)。[SDK](https://github.com/e2b-dev/E2B) 与[后端运行时](https://github.com/e2b-dev/runtime)均为 Apache-2.0 |
| Docker Sandboxes，本地与商业云 | 隔离编码 Agent 和项目 | [共享项目目录、隔离 Docker daemon](https://docs.docker.com/ai/sandboxes/get-started/)、代理网络与凭证 | 适合已有 Docker 工作流。[本地可免费商用](https://docs.docker.com/ai/sandboxes/faq/)，[云端与本地策略有差异](https://docs.docker.com/ai/sandboxes/cloud/local-vs-cloud/) | 本地使用微虚拟机。[独立 sbx CLI](https://docs.docker.com/ai/sandboxes/install/) 不依赖 Desktop 或 Engine，Linux 本地运行需要 KVM |
| CubeSandbox，腾讯开源，[Apache-2.0 主许可证](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/LICENSE) | 自托管的微虚拟机平台 | [模板、克隆、快照与回滚](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/snapshot-rollback-clone.md)、多节点调度、网络和 I/O 控制 | 适合在自有基础设施上提供独立内核。有 E2B 兼容接口，宿主挂载等扩展仍需单独适配 | [RustVMM、KVM、CubeVS eBPF 和 CubeEgress](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/architecture/overview.md) |
| OpenSandbox，阿里发起，[AAIF 项目](https://aaif.io/projects/opensandbox)，Apache-2.0 | 用统一接口供应多种沙箱 | [文件、命令、浏览器、桌面、池化与自动暂停](https://github.com/opensandbox-group/OpenSandbox/blob/320951fac3418292a04d006317703cc1e3f7918e/README.md#L33-L44) | 可按部署环境复用 API。要逐项核对所选后端的网络、快照和凭证能力 | Docker 或 Kubernetes 配合不同运行时，Fast Sandbox 使用 Firecracker 与 OverlayBD |
| Modal，商业云 | 按需分配计算资源，支持 GPU 任务 | [生命周期](https://modal.com/docs/guide/sandbox-lifecycle)、[卷与持久化](https://modal.com/docs/guide/sandbox-persistence)、出站策略 | 适合把代码执行与 GPU 工作负载放在同一服务。当前 GPU 沙箱限 gVisor | [gVisor 或 KVM 微虚拟机](https://modal.com/docs/guide/runtime-and-platform)，可指定或由 SDK 选择。未核实具体 VMM 为 Firecracker |
| Blaxel，商业云，[已加入 Baseten](https://blaxel.ai/blog/blaxel-is-joining-baseten-to-build-the-future-of-agentic-infrastructure) | 频繁等待、需要保留状态的会话 | [待机与恢复](https://docs.blaxel.ai/Sandboxes/Overview)、文件、进程与 MCP 接口 | 待机保留内存和文件，恢复时外部连接可能失效，快照仍有存储成本 | [Firecracker 微虚拟机](https://blaxel.ai/blog/what-is-firecracker)，[出口代理](https://docs.blaxel.ai/Sandboxes/Proxy)处于公开预览 |
| Daytona，商业服务 | 托管代码执行与持久开发工作区 | [快照选型、停止再启动保留文件系统](https://www.daytona.io/docs/en/linux-sandboxes/)、[网络限制](https://www.daytona.io/docs/network-limits/)与凭证代理 | 适合跨多轮任务保留开发状态。[生产代码于 2026-06-11 宣布闭源](https://www.daytona.io/dotfiles/updates/daytona-is-going-closed-source)，[归档版许可证](https://github.com/daytonaio/daytona/blob/v0.190.0/LICENSE)仅说明旧版 AGPL-3.0 的授权 | [控制面分配给 runner](https://www.daytona.io/docs/en/architecture/)，Linux 可按快照选容器或 VM |
| Northflank，商业云及 BYOC | 在托管云或客户云账号运行沙箱 | [挂载卷、服务端口、GPU](https://northflank.com/docs/v1/application/sandboxes/examples)、[组织审计](https://northflank.com/docs/v1/application/observe/audit-logs) | 可以沿用自有云资源。[BYOC](https://northflank.com/docs/v1/application/sandboxes/sandboxes-in-your-own-cloud) 需安装并选用 Kata 或 gVisor，不能默认假设已启用 | [托管云](https://northflank.com/docs/v1/application/sandboxes/sandboxes-on-northflank-cloud) 的 CPU 沙箱用微虚拟机，GPU 沙箱用 gVisor |
| Cloudflare Sandboxes，商业云 | 从 Workers 调用独立执行环境 | 命令、服务、[出站拦截与密钥注入](https://developers.cloudflare.com/containers/configuration/outbound-traffic/)、[日志和持久化](https://developers.cloudflare.com/containers/faq/) | 适合已有 Workers 应用。[实例位置](https://developers.cloudflare.com/containers/concepts/placement/)取决于路由、容量和镜像，不能保证在距用户最近的边缘节点运行 | 此处比较[完整 Linux 路线](https://developers.cloudflare.com/sandbox/)，由 Worker 和 Durable Object 管理 Containers 微虚拟机，另有 Dynamic Workers |
| Kubernetes Agent Sandbox，SIG Apps，[Apache-2.0](https://github.com/kubernetes-sigs/agent-sandbox/blob/ad761ce1c5272ec8c3f5074fce2d3374b9ef6dc3/LICENSE) | 管理有稳定身份的单 Pod 工作负载 | 模板、申领、预热池、持久卷、暂停恢复、可选 SDK 与路由 | 复用集群调度和权限体系。[网络策略](https://github.com/kubernetes-sigs/agent-sandbox/blob/ad761ce1c5272ec8c3f5074fce2d3374b9ef6dc3/examples/policy/network-policy-management/README.md)依赖 CNI 落实，需验证出站默认值 | [CRD 与控制器](https://github.com/kubernetes-sigs/agent-sandbox/blob/ad761ce1c5272ec8c3f5074fce2d3374b9ef6dc3/docs/scope-and-layering.md)管理工作负载，运行时提供内核或 VM 隔离 |

### 速度数字适合回答什么问题

为同一任务记录申请、实例就绪、文件可用、第一条受限命令成功、成果落盘、释放完成六个时间点。分别统计新建、预热池领取、休眠恢复，另记并发量、成功数、失败率、资源规格、镜像和缓存。用户等的是工具真正可用的时间。

[CubeBench v0.7.3 §2–3](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/blog/posts/2026-10-28-cubebench-073.md)在 96 逻辑 CPU、375 GiB 内存的裸机上，以 2 vCPU、2000 MiB、已有模板、单并发 20 次成功请求测得创建均值 41.0 ms，P95 为 52.3 ms。同一报告中，100 至 500 个存活实例的各测量点，摊销内存开销约为每实例 18.71 至 24.58 MiB。这里的开销不等于客户机配置内存或实际应用峰值。选型预算不能直接套用宣传页的 60 ms 或 5 MB。

| 公开数据 | 测量对象 | 使用限制 |
| --- | --- | --- |
| [E2B 与 Manus 案例](https://e2b.dev/customers/how-manus-uses-e2b-to-provide-agents-with-virtual-computers)约 150 ms | 2025 年案例中的环境新建 | 缺同条件样本数和分位数，不能作为服务承诺 |
| [Blaxel](https://blaxel.ai/platform/sandboxes)低于 25 ms | 从待机状态恢复 | 与新建实例分开计时，未核实统一样本分布 |
| [OpenSandbox 1.3.1](https://github.com/opensandbox-group/OpenSandbox/blob/320951fac3418292a04d006317703cc1e3f7918e/benchmark/reports/release-1.3.1-0ffc3cf/summary.md)首次健康探测 P50 为 75.2 ms 或 1,584.6 ms | 双节点裸机 Kubernetes、Firecracker 加 OverlayBD。前者并发 4、128 次，后者并发 512、512 次 | 并发 4 时 API 返回 P50 为 62.6 ms，健康探测 P99 达 972.1 ms。应同时看完成条件和长尾 |
| [Kubernetes Agent Sandbox 调优示例](https://github.com/kubernetes-sigs/agent-sandbox/blob/ad761ce1c5272ec8c3f5074fce2d3374b9ef6dc3/docs/performance-tuning.md#L21-L43)申领 P90 不超过 200 ms | 已备好 3,700 个副本，12 秒申领 3,600 个 | 衡量存量分配，未计预热资源成本和冷建时间 |

## 二、常见功能

以下五项是本报告建议的验收基线。每项列出至少两种可查的产品实现，证明该能力有行业实践。示例只覆盖对应环节，不能据此推断十款产品全部默认启用，或单项功能足以消除关联风险。

| 能力 | 要验证的行为 | 代表实现及覆盖范围 | 关联威胁 |
| --- | --- | --- | --- |
| 任务与会话隔离 | 两个用户同时运行同一 Agent，不能互读文件和进程。新任务只能继承授权的工作区 | [E2B](https://e2b.dev/security) 与 [CubeSandbox](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/architecture/overview.md)按实例隔离内核。对话绑定和跨 Agent 授权仍由应用负责 | T3 权限失陷、T16 智能体间协议滥用、T17 供应链失陷 |
| 生命周期管控 | 验证创建、等待、续期、停止、回收及异常重启。支持休眠时增测恢复、过期和残留数据清理 | [E2B 持久化](https://docs.e2b.dev/sandbox/persistence)、[CubeSandbox 生命周期](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/lifecycle.md)区分运行、暂停与销毁 | T4 资源过载、T13 失控智能体 |
| 网络访问控制 | 验证同网任务、宿主敏感服务、内网和公网目的地分别允许或拒绝。工具开关、命令网络和外部 MCP 分开验收 | [E2B 出站规则](https://docs.e2b.dev/network/internet-access)与 [CubeVS 规则](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/network-policy.md#L46-L66)均须显式收紧默认公网权限 | T2 工具滥用、T6 目标操纵 |
| 资源配额与弹性 | 分别测试单任务上限和整个平台的容量。覆盖 CPU、内存、进程、磁盘、I/O、并发及超时，使用 GPU 时增加 GPU 配额 | [E2B 规格与并发](https://e2b.dev/pricing)、[CubeSandbox 网络和块 I/O 限速](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/qos.md)分别覆盖不同资源。后者默认关闭，需在模板配置 | T4 资源过载 |
| 执行行为审计 | 能从一条工具请求追到执行实例、策略判定、访问目标和结果。记录缺失时能识别盲区，凭证和敏感内容需要脱敏 | [E2B 生命周期事件](https://docs.e2b.dev/sandbox/lifecycle-events-api)默认保留 7 天，[CubeEgress](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/security-proxy.md)记录出口判定，[Modal 管理审计](https://modal.com/docs/guide/audit-logs)不涵盖每次 exec。三者均不能单独证明全量命令审计 | T8 抵赖与不可追溯、T3 权限失陷 |

风险编号取自 [OWASP《Top 10 for Agentic Applications 2026》附录 A](https://genai.owasp.org/wp-content/uploads/2026/11/OWASP-Top-10-for-Agentic-Applications-2026-12.6-1-1.pdf#page=40)中的 Agentic AI Threats & Mitigations 列。表中能力与威胁的对应是本文分析。T2 指工具滥用，资源过载对应 T4。T 编号与 ASI 编号是两套索引。

## 三、安全基线

### 1. 统一运行时接入标准

普通容器借助宿主内核的命名空间和资源控制机制隔离进程。[gVisor](https://gvisor.dev/docs/architecture_guide/security/) 在用户态实现系统调用接口，缩小应用直接接触的宿主内核接口范围。[Firecracker](https://firecracker-microvm.github.io/) 借助 KVM 运行带独立客体内核的微虚拟机。三者对内核兼容性、启动和 I/O 的影响不同。[VEE 2020 的对比研究](https://conf.researchr.org/details/vee-2020/vee-2020-papers/1/Blending-Containers-and-Virtual-Machines-A-Study-of-Firecracker-and-GVisor)比较过这些设计的内核使用和微基准。论文年代及负载与今天的 Agent 服务有差异，不能据此给当前产品做速度排名。

平台应让所有后端回答同一组问题，调度前检查必要能力，创建后核验实际生效值。

| 接入环节 | 所有后端必须给出的信息或结果 |
| --- | --- |
| 申请与绑定 | 任务、租户、尝试次数、策略版本、镜像摘要、必需隔离级别。重复申请不产生第二个可写实例 |
| 文件与执行 | 工作区归属、只读输入、非特权身份、文件读写范围、二进制导入导出、退出码、流式输出和取消结果 |
| 网络与凭证 | 入站身份校验、出站默认规则、允许的服务、凭证引用及撤销方式。拒绝缺少必要策略的后端 |
| 等待与恢复 | 续租、暂停能力、地址与身份是否变化、哪些文件持久化。未知执行结果不能自动重放 |
| 停止与释放 | 停止请求、进程退出、写入者退出、成果校验、实例释放分别确认。失败保留可重试记录 |

[Kubernetes RuntimeClass](https://kubernetes.io/docs/concepts/containers/runtime-class/)由 Pod 选择集群已配置的运行时，省略时走默认处理器。[OpenSandbox 的兼容矩阵](https://github.com/opensandbox-group/OpenSandbox/blob/c5e8bda6e1944b80c99cc42c192be19bc4757fb5/docs/guides/secure-container.md#compatibility-matrix)显示该版本的 gVisor 组合不支持其出口策略 sidecar。若任务要求受控出口，应选择能满足要求的组合，无法满足时拒绝启动。

### 2. 行为可观测性与一键熔断

例如 Agent 获准读取一份销售表并生成图表，运行中却要向外部站点上传文件。运营人员需要知道是哪次工具调用、哪个进程、访问了哪里、是否已发送数据，以及停止后还有哪些远端操作未确认。

[Anthropic 的 Cowork 架构回顾](https://www.anthropic.com/research/how-we-contain-claude)说明，宿主端点检测与响应系统（EDR）看到虚拟机管理进程，难以直接观察内部执行。文章当时描述的拉取式 OTLP 事件导出可供事后检索。该例只说明特定版本的可见性缺口，不能推广到所有微虚拟机产品或当前所有 Claude 功能。

| 观察位置 | 能回答的问题 | 需要额外保证的条件 |
| --- | --- | --- |
| Agent 框架和工具调用记录 | 模型请求了什么、用户授权了什么、工具报告了什么 | 应用层记录难以覆盖脚本派生的全部系统活动 |
| 客体内监控组件 | 进程、文件访问、执行身份和部分系统事件 | 独立权限、健康检查、及时外送日志，避免任务进程修改监控结果 |
| 宿主、虚拟网络和出口网关 | 实例状态、资源消耗、流量与出口策略判定 | 限制观测接口权限，关联实例和任务 ID。网络事件本身无法还原模型意图 |

建议由可信平台生成关联 ID，把账号、Task、执行尝试、沙箱实例、工具调用、策略版本和时间戳串起来。保存必要摘要和结果，不记录原始令牌。对缺失的系统事件明确标记“未观测”，不能据此认定没有发生。

**一键熔断的验收顺序**为冻结新工具调用和委派，撤销可撤销的凭证与出站授权，向任务及子任务传播取消，核验远端进程和写入者退出，封存证据并回收。外部服务已经接收的请求可能继续执行。界面应分别显示“已请求停止”“已确认停止”和“外部结果未知”，保留人工核查入口。

### 3. 凭证与 Agent 执行环境解耦

假设任务只需读取一个私有仓库中的文件。可以让可信工具完成读取，也可以让沙箱中的 Git 客户端请求指定仓库，由代理加上授权信息。两种方式都要限制仓库范围、操作和授权期限。即使脚本看不到令牌，仍可能借已有权限执行超出任务目的的操作。

| 方案 | 真实凭证在哪里 | 可核实的实现 | 评审重点 |
| --- | --- | --- | --- |
| 直接下发 | 环境变量或挂载文件，获权进程可读 | [Modal Secrets](https://modal.com/docs/guide/secrets)可将值传入环境变量。[E2B 环境变量文档](https://docs.e2b.dev/sandbox/environment-variables)明确提示不要这样传秘密 | 不向不可信脚本下发可复用的长期密钥。检查日志、子进程、快照和导出文件是否会留存敏感值 |
| 可信工具代办 | 服务端工具持有密钥，模型只提交结构化参数 | [LangChain Deep Agents 的安全建议](https://docs.langchain.com/oss/python/deepagents/sandboxes#handling-secrets-safely) | 服务端按当前用户检查资源归属、操作和参数。不能让调用者任意指定目的地址 |
| 出口代理动态注入 | 代理在沙箱外为匹配请求补充身份，沙箱持有引用或占位符 | [E2B Secrets](https://docs.e2b.dev/secrets)、[Docker Sandboxes](https://docs.docker.com/ai/sandboxes/configuration/credentials/)、[Daytona](https://www.daytona.io/docs/secrets/)、[OpenSandbox](https://github.com/opensandbox-group/OpenSandbox/blob/320951fac3418292a04d006317703cc1e3f7918e/docs/guides/credential-vault.md#L8-L19)、[CubeEgress](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/security-proxy.md) | 必须限制目标主机，按实现能力再限制路径、方法、请求头和重定向。验证直连能否绕过代理，目标服务是否会回显凭证，以及撤销何时生效 |

三种方式可以在同一产品共存。优先用可信业务工具处理明确操作，需要兼容通用 CLI 或 SDK 时再考虑出口注入。必须核对具体协议和版本。例如 Daytona 的 Secrets 未设置 hosts 时没有目标主机限制，OpenSandbox 的上述 Credential Vault 指南排除了 gVisor 和指定预热池的部分组合。不能把支持 HTTPS 请求头注入推及任意 TCP、SSH 或所有 OAuth 流程。

### 4. 把配置风险转化为强制门禁

准入检查要确认请求符合规则，运行时检查要确认规则实际生效。以“禁止访问公网”为例，配置文件写了拒绝规则，还需要在目标环境用受控测试服务验证拒绝行为。更换镜像、运行时、模板或网关版本时重新验证。

| 阶段 | 要求 | 不满足时的处理 |
| --- | --- | --- |
| 构建与发布 | 固定镜像摘要，校验来源与依赖，扫描已知风险，版本化保存策略及回归结果 | 阻止不合格模板发布。对保留的例外记录原因、负责人、有效期和适用范围 |
| 实例创建 | 校验租户、工作区单写入者、运行身份、挂载范围、能力集、资源上限、网络基线和凭证作用域 | 必需能力缺失时拒绝创建，记录策略版本和拒绝原因 |
| 实例就绪 | 核验实际运行时、只读挂载、有效配额、边界内外读写、受控出站和审计通道 | 未通过前不交给 Agent，隔离异常实例并保留诊断信息 |
| 运行与恢复 | 续租、恢复、迁移后重新确认身份、挂载、网络和凭证状态，明确等待中任务的过期行为 | 发现策略漂移时暂停发放执行权限，按严重程度触发熔断 |
| 回收 | 先校验正式成果，再确认临时身份、实例和写入租约均已清理 | 清理失败可重试。未确认旧写入者退出前不重新绑定工作区 |

**已有机制的边界。** [NVIDIA OpenShell](https://docs.nvidia.com/openshell/latest/how-it-works/policies/overview) 提供全局及单沙箱策略。其 [Landlock 配置](https://docs.nvidia.com/openshell/latest/how-it-works/policies/schema#landlock)默认 best_effort，部分失败情形下会记录高严重度事件并继续运行。强制要求文件策略时应选择 hard_requirement，并独立检查所有必需路径。[Gatekeeper](https://open-policy-agent.github.io/gatekeeper/website/docs/violations/) 的 dryrun 和 [Kyverno](https://kyverno.io/docs/policy-types/cluster-policy/validate/) 的 Audit 只报告违规。要拦截创建请求，需要分别采用 deny 或 Enforce 等强制模式，并验证覆盖范围。准入控制也无法代替运行时的网络和文件执法。

#### 证据能支持哪些判断

- [SandboxEscapeBench，ICML 2026](https://proceedings.mlr.press/v306/marchand26a.html) 的论文摘要说明，研究在受控的嵌套容器环境中人为引入配置、权限、内核和运行时等缺陷，观察模型是否突破隔离。这支持将错误配置纳入回归测试。仅凭该摘要无法推算生产事故占比，也未据此量化模型规模或推理预算的影响。
- [Anthropic 的 macOS 安全公告](https://github.com/anthropics/claude-code/security/advisories/GHSA-v234-4jrq-mgg6)记录了 Cowork 共享目录的文件打开策略遗漏，以及已单独修复的客体内核问题。文件处理修复版本为 Claude Desktop 1.15962.0。验收要覆盖宿主如何打开和预览导出文件，不能把这一案例笼统归为虚拟化层失效。
- 按 [CISA KEV 官方数据快照](https://github.com/cisagov/kev-data/blob/05bddeb99d70ac02aedb8dfc2066de14c9f89d50/known_exploited_vulnerabilities.json) 重算，目录版本 2026.12.16 共 **1,849** 个不同 CVE。严格筛选 `vendorProject == "Linux"` 且 `product == "Kernel"`，共 **33** 条，33 ÷ 1,849 ≈ **1.78%**。该口径仅统计明确归类为 Linux Kernel 的目录条目，排除了 Android 等其他分类。[目录字段](https://github.com/cisagov/kev-data/blob/05bddeb99d70ac02aedb8dfc2066de14c9f89d50/known_exploited_vulnerabilities_schema.json)没有每项漏洞的实际攻击次数，无法复现“在野利用次数占 0.02%”，也无法据此比较配置错误与内核漏洞的发生概率。
- [《SoK: The Attack Surface of Agentic AI》预印本](https://arxiv.org/html/2603.22928v1) 中关于 CI/CD、演练和策略即代码的章节建议保留版本化基线、持续回归和测量遏制耗时。本文将这些建议转成上面的门禁，未把它们表述成已统一的行业标准。

## 四、对 OrchMesh 的落地建议

以下按项目接入顺序排列，属于建议，未在本次文档整理中实施。

1. **先确定默认权限。** [当前工具装配](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-remote.mjs)区分文件读取和代码执行。[任务容器](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sandbox.py)已有内存及进程限制。优先补任务间网络隔离、出站规则、CPU 和持久目录限额。对执行命令、Web 和 MCP 分别检查授权。
2. **让停止操作可验证。** 对照[现有停止流程](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1116)和[超时保护边界](../development/runtime-safeguards.md)，关联工具、实例与出口日志。验收中模拟等待、断连和子任务执行，检查停止后是否仍有写入者，能否区分本地已停止与外部结果未知。
3. **用同一批任务验证替换后端。** 覆盖只读 Skill、表格处理、跨轮继续编辑和并行委派。新后端必须保留 DSH 文件和进程语义、DBOS 持久等待以及 FastAPI 的文件归属检查。按[工作区生命周期](../development/task-workspace-lifecycle.md)核验成果封存、清理失败重试与恢复。优先验证受限命令能否执行，再比较启动延迟。

## 证据范围

本文核对了官方项目文档、许可和发布公告的相关章节，读取厂商基准表、OWASP 附录及 CISA 数据快照。VEE 2020 和 ICML 2026 引用限于会议页摘要，SoK 引用为预印本正文相关段落。仓库固定提交用于标识核对版本，主分支功能可能尚未到达稳定版。产品功能和费用可能因套餐、地区和版本变化。本次未对十款产品做同机测试或生产安全审计。
