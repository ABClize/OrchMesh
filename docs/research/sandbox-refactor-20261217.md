# OrchMesh 沙盒重构决策建议

2026-12-17 · 基于 `475e08f` 和 DSH `0.3.0-rc.3`。本文延续[任务沙盒选型](task-sandbox-selection-20261217.md)和[行业方案与安全基线](agent-sandbox-industry-and-security-20261217.md)。本轮只用临时 Docker 容器做了兼容性实验，应用仍沿用原配置。

## 决策

按 [README 的少量可信用户自托管场景](../../README.md#L110-L118)，**先让现有 Docker 后端支持离线执行和真正的只读工作区，保留 DSH 官方 SSH 工具链。** 下一种隔离后端先测 gVisor。如果目标已经变成向陌生用户开放任意代码或未经审核的 Skill，直接优先在独立执行节点验证 CubeSandbox，以 Kata 作对照，开放前另做安全验收。

这次调研改变了近期的实施顺序。验证表明，**容器只剩回环网络，DSH 仍可正常工作**。因此可以先把处理本地文档的任务与网络隔开，无需等到引入微虚拟机。会受影响的是运行期间安装依赖、下载资料、直连 API 的脚本。先盘点常用 Skill，提供预装依赖的版本化镜像，确实需要网络的任务再申请限定目的地的策略。

## 现有架构里，哪几件事必须分开

以两轮表格分析为例。第一轮交付报表，第二轮修改脚本重算。第二轮需要原脚本，用户手里的第一版下载链接仍要返回第一版。若同时委派两个子任务，它们也不能互相改文件。这个例子决定了三种资源的归属。

| 资源 | 谁负责 | 换后端时必须保留的行为 |
| --- | --- | --- |
| 任务和执行进度 | FastAPI 管授权、版本和业务 Task，DBOS 管调度与持久等待，DSH 管 Session、工具和检查点，A2A 管委派协议 | 接管继续使用已有身份和历史。沙盒快照无法判断远端写入是否已完成。[架构约束](../architecture/agent-platform-v1.md#L109-L127) |
| 工作区和正式成果 | 平台管理工作目录、授权输入和成果归档 | 账号与主对话复用目录，子任务和历史分支独立。输入不覆盖已编辑副本，正式成果单独保存并校验摘要。[生命周期](../development/task-workspace-lifecycle.md) |
| 执行实例 | 每个 Task 按需申请，可替换 | 新实例能接回原工作区。只有旧写入者确定退出，才能交给新写入者。封存后核验成果，通过后回收，失败可重试。[回收实现](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/task_workspace.py#L47-L94) |

[上次故障演练](dsh-upgrade-20261217.md#L27-L41)已经验证同机、原卷保留时，API 和 PostgreSQL 两次中断后，父子任务能继续、旧文件能读回。还暴露了 SSH helper 从协议 2 升到 3 时旧容器不能直接复用的问题。**跨节点恢复仍缺两份证据**，一是新节点能取得相同的工作文件和 Session，二是失联的旧节点已无法继续写入。只恢复数据库或重启一台微虚拟机都不足以证明这两点。

## 逐项对照当前代码

| 观察 | 影响和建议 |
| --- | --- |
| [任务装配](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L677-L729)在有 Skill 或已启用执行时创建环境。[远程工具](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-remote.mjs#L14-L36)按授权隐藏写工具和 Bash，策略仍为 `workspace-write`，[工作区挂载](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sandbox.py#L151-L182)仍可写。 | `task.sandbox` 表示执行工具授权。状态面板应另报实例是否存在、实际挂载模式、网络策略。只读阶段同时收紧工具、文件策略和挂载。无 Skill 且无执行的对话继续零实例。 |
| 现有容器发布 `127.0.0.1::22`，没有指定网络。Docker [默认网桥](https://docs.docker.com/engine/network/drivers/bridge/)通常允许容器间通信及外连。 | 限制宿主 SSH 入口只解决了一个方向。离线任务用 [none 网络](https://docs.docker.com/engine/network/drivers/none/)，不发布端口。联网任务单独验证目标服务、其他任务、内网、元数据地址、IPv6、DNS 和重定向边界。 |
| [Web 和 MCP](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-worker.mjs#L126-L157)由可信 worker 装配，独立于任务内 Bash。 | 容器断网后仍能按授权使用这些工具。若承诺整项任务离线，还要限制 worker 侧 Web、MCP 及模型可接收的数据。MCP 按需加载仅改变工具声明的时机。 |
| [复用](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sandbox.py#L112-L149)核验标签、挂载和 helper 摘要。[导出和删除](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sandbox.py#L244-L297)仍依赖容器名。 | 统一按归属、工作区、实例代次和不可变 ID 操作。旧清理请求延迟到达时不得删除新实例。复用还需检查镜像、挂载读写位和网络配置，不能只检查 helper。 |
| 当前有 1 GiB 内存和 256 个进程的限制，未设 CPU 上限。持久目录不会随回收释放。[并发与空闲配置](../../apps/server/src/orchmesh/config.py#L116-L118)在服务端源码只找到定义。 | 为 CPU、临时盘、工作区字节和文件数分别设限，记录等待中的实例占用。单独验证超限行为和清理，避免将配置值当成已经生效的限制。[Docker 资源约束](https://docs.docker.com/engine/containers/resource_constraints/) |
| [等待用户](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1080-L1115)时 worker 可能还在轮询，[停止](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L1116-L1155)先写业务状态，再取消工作流和回收。 | 执行中的并发名额和仍占内存的实例分开计数。父任务等待时要让子任务能获得执行名额，并限制委派数量和等待时间。面板分别展示停止请求、进程退出、资源回收，外部工具结果未知时保留未知。 |

## 本机验证了什么

使用已有镜像 `orchmesh-sandbox:0.3.0-rc.3`（`8b88ce33afec`）、Docker 29.10.2 默认 runc、仓库锁定的 DSH SSH、文件、进程和沙盒插件。每个实例重新生成客户端密钥，严格校验从本机 Docker 读取的服务端公钥。临时目录只放合成数据。两组主要实验如下。

| 探针 | 实际结果 |
| --- | --- |
| 保持镜像原有 sshd，连续启动 3 个离线容器，同一临时工作区 | 3/3 完成协议 3 握手、创建及编辑、过期版本拒绝、只读策略拒写、受限 Bash、输出和取消。后两次读回前一实例的文件。均只见 `lo`，无端口映射。三台实例的 SSH 主机公钥相同。 |
| 运行时在临时内存盘生成服务端密钥，两个转发选项均设为 `local`。先启动 1 个只读实例，再启动 3 个可写实例 | 4 个不同主机公钥。只读实例能读预置文件，DSH 写入返回 `FS_IO_ERROR`，直接以 node 写入返回 `EROFS`。3 个可写实例重复以上文件、进程和跨实例续读检查，全部通过。 |

**通道做法。** 设置 `--network=none --cpus=1 --memory=1g --pids-limit=256`，不发布 SSH 端口。可信侧用 [OpenSSH ProxyCommand](https://man.openbsd.org/ssh_config.5#ProxyCommand) 经 [docker exec -i](https://docs.docker.com/reference/cli/docker/container/exec/) 启动固定的 node 字节转发程序，只连接该实例的 `127.0.0.1:22`。DSH 继续使用 SSH 主连接和[独立流转发](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/ssh/ssh/src/index.ts#L143-L197)。容器内不挂 Docker socket。产品化时由可信适配器固定实例 ID、命令和目的地，模型参数不得参与拼接。

**两项容易误判的结果。** 当前[镜像](../../deploy/sandbox.Dockerfile)和 [sshd 配置](https://github.com/ABClize/OrchMesh/blob/79919a2/deploy/sandbox-sshd_config)复用同一个主机身份。客户端凭据彼此独立，未发现跨任务登录的证据。建议在镜像构建的安装步骤内移除生成的主机密钥，实例启动时单独生成并通过可信渠道绑定。另一个问题是，把 `AllowTcpForwarding` 设为 `no` 后仍能登录和读文件，命令流却失败，sshd 日志明确拒绝 stdout 和 stderr 的 socket 连接。两个转发项均为 `local` 时通过，再加 `PermitOpen none` 又失败。这是本机组合的实测，不能仅凭 SSH 登录验收后端。

探针报告 `landlock/full`，它描述 DSH 文件限制。此次没有测试真实网络目标、容器逃逸、全部 Skill、平台端到端取消、真实模型或跨机恢复。没有修改宿主网络和项目配置。旧文档的延迟基线属于 DSH 0.2.1，本轮没有据此推算新版性能。

## 第二个后端怎么选

以下为上游资料核对及工程判断，仅 Docker/runc 做过上述实测。候选按要解决的问题排序。

| 何时选 | 方案和必须先通过的检查 |
| --- | --- |
| 继续单机自托管，想减少对宿主内核的直接暴露 | **Docker + gVisor**。可[逐容器启用 runsc](https://gvisor.dev/docs/user_guide/quick_start/docker/)。[amd64 只支持 Landlock ABI 1](https://gvisor.dev/docs/user_guide/compatibility/linux/amd64/)，要验实际文件后端、强制等级、越界拒绝和 SSH 流。避免把绑定目录放进[临时 overlay](https://gvisor.dev/docs/user_guide/filesystem/#filesystem-overlay)，销毁后必须读回文件。 |
| 要开放陌生用户的任意代码，能单独运维虚拟化节点 | **CubeSandbox v0.9.0** 优先试点。[直连地址](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/sdk/python/cubesandbox/sandbox.py#L221-L249)恢复后可能改变，要重新解析并核验 SSH 身份。[宿主目录要求原节点恢复](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/CubeMaster/pkg/service/sandbox/hostdir_mount.go#L37-L40)，多节点前先验证共享存储和旧写入者隔离。[网络默认允许公网](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/network-policy.md#L50-L66)，[更新策略](https://github.com/TencentCloud/CubeSandbox/blob/v0.9.0/docs/guide/network-policy.md#L312-L318)也要重新验证拒绝规则。 |
| 已有 containerd 或 Kubernetes，主要需要虚拟机边界 | **Kata Containers** 作对照。其 [Docker 路线](https://github.com/kata-containers/kata-containers/blob/2d5c89b44838ad04547e419758f5e60ae11c20a8/docs/how-to/how-to-use-kata-with-docker.md#L13-L16)依赖已弃用的 Go runtime。重点测[目录共享](https://github.com/kata-containers/kata-containers/blob/2d5c89b44838ad04547e419758f5e60ae11c20a8/docs/design/architecture/storage.md#L3-L30)、UID、只读文件和原子改名。 |
| 多个产品需要统一供应和池化 | 再评估 **OpenSandbox**。其 [HTTP 代理](https://github.com/opensandbox-group/OpenSandbox/blob/320951fac3418292a04d006317703cc1e3f7918e/docs/architecture/network/single-host-network.md#L14-L29)需另配 SSH 可达通道。[所查版本](https://github.com/opensandbox-group/OpenSandbox/blob/320951fac3418292a04d006317703cc1e3f7918e/docs/guides/secure-container.md#L15-L28)不支持 gVisor 和内置出口 sidecar 组合。若允许第三方处理任务文件，再比较 [E2B 托管路线](task-sandbox-selection-20261217.md)。 |

## 建议的实施顺序

1. **冻结行为，先写验收。** 在[现有探针](phase-a-probes/ssh/probe.mjs)和[整体验收](../../scripts/acceptance/platform_recovery.py)基础上，为现行 Docker 跑通一组可重复的后端测试。覆盖无实例、只读、同 Task 提权、主对话续用、子任务独立、输入链接防护、成果和 Skill 目录导出、取消及清理重试。记录创建到首读、首条受限命令和释放的 p50/p95，区分缓存和并发量。
2. **拆开平台文件与执行实例。** 平台保留任务目录、工作区授权、成果登记和回收时机。将 Docker 相关的创建或复用、检查、输入导入、受控导出、停止、释放收进一个小接口。返回实例 ID、实际策略和 DSH 连接信息。继续让 DSH 管模型命令与文件编辑。先只接 Docker，不新增调度器。
3. **上线离线和只读模式。** 用非 root、拒绝链接的受控步骤先导入授权输入，关闭导入写入者后只读挂载，配套 DSH 只读策略。批准执行后在同一 Task 和 Session 内替换实例，确认旧实例已退出再挂成可写。离线优先给文件型 Skill 试用，联网例外由平台明确授权。策略无法兑现时拒绝启动，禁止自动退回开放网络。
4. **补齐接管和容量限制。** 持久记录工作区当前持有者、实例 ID、代次与策略摘要，条件更新防止旧请求修改新记录。数据库代次本身不能阻止旧进程写盘，失联时要由执行节点或存储层确认旧写权限已撤销，否则暂停接管。注入创建后未登记、旧清理晚到、只读转可写中断、等待占满名额、磁盘耗尽、API 与数据库中断，验证无双写、无误删、子任务可推进。复跑 `make test-dsh-upgrade` 和 `make test-platform-recovery`。
5. **同一套测试再跑候选。** 隔离和恢复先过关，再比较耗时、空闲成本、运维和真实 Skill 成功率。新后端只分配给新 Task，旧任务按原绑定完成。回退时暂停新分配，保留旧任务的接管和清理能力。要求强隔离的任务不能静默降级到 runc。

建议首个改动止于第 1 步。只要旧 Docker 与离线 Docker 能用同一份任务样本对比，后面换内核、换虚拟机或引入沙盒服务，都有可复查的依据。
