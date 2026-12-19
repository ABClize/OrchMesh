# 方案 B 评审 · CubeSandbox SDK 能替代 DSH 的 SSH 吗

2026-12-18 · [OrchMesh 当前依赖](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/package.json#L12-L48) · OrchMesh `475e08f` · [DSH 0.3.0-rc.3](https://github.com/deepseek-ai/deepseek-harness/tree/181d6850adc0aee018af2e4d66def7f42f23e3be) · [CubeSandbox v0.9.0](https://github.com/TencentCloud/CubeSandbox/tree/2e20c5e33cfc72febb80987eec03efe5af328c34)

**可以去掉 SSH。只换成 `sandbox.commands.run()` 和 `sandbox.files.*` 会损失现有能力。** 我建议第一阶段继续用 Cube 管理微虚拟机，拿官方 DSH SSH 做验收基线。无 SSH 方案里，最值得验证的是 DSH 的实验性执行主机接口 `ExecHostTransport`。它能复用官方文件操作和部分命令逻辑，仍要自己接通双向通信、处理断线回收，并修改工具的执行位置。是否切换取决于真实部署能否接受 SSH 私网接入，以及两条路径的故障测试结果。

[架构分工](../architecture/task-execution-boundaries.md)和[一个 Task 一个逻辑沙盒](cubesandbox-task-refactor-20261218.md)不变。Agent 代码只在 Cube 微虚拟机里运行。没有绑定 Skill、也无需代码执行的普通聊天不分配实例，同一任务多次调用复用同一实例。DBOS 等待与接管、DSH 会话与模型密钥、平台的成果授权均留在可信服务端。当前项目仍在用 Docker 跑任务，本文只评审迁移路径。

## 1. SSH 在这里做了哪些事

以「按月统计销售额，交付一张图」为例。Agent 读取 Skill、写 `plot.py`、运行、看报错、改文件、再运行，最后调用 `present`。创建虚拟机只发生一次。下面四个环节需要在同一个文件系统、同一套权限下工作。

| 环节 | 现在谁负责 | 直接接 SDK 后会碰到什么 |
| --- | --- | --- |
| 先读 Skill，稍后授权执行 | [平台分配环境](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L676-L745)，[Worker 分两阶段装配工具](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-remote.mjs#L13-L48) | 只有只读文件工具的阶段也要能用，不能因为已有虚拟机就提前开放 Bash |
| 修改脚本 | DSH 的[文件观察策略](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/fs/fs-observation-policy/src/index.ts#L62-L79)记录读过的版本，[文件操作](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/util/file-operations/src/index.ts#L284-L300)检查是否过期 | 读完后另一个进程改了脚本，普通上传仍可能覆盖新内容 |
| 运行和停止脚本 | [Bash](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/shell/bash-local/src/index.ts#L157-L189)控制输出和超时，[进程接口](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/subprocess/subprocess/src/types.ts#L160-L196)区分「命令返回」和「受管进程已退出」 | 停止父进程后，子进程可能继续改图。同一 Task 后面的工具还会看到这些改动 |
| 交付图片 | [DSH 声明文件](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/deliverables/tool-present/src/index.ts#L77-L104)，[平台单独快照](../../apps/server/src/orchmesh/platform/artifacts.py#L11-L55) | 一次远程下载无法替代归属检查、[禁止跟随链接、大小与一致性校验](../../apps/server/src/orchmesh/workspace_access.py#L16-L59)和正式成果归档 |

当前的 [SSH 连接](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/ssh/ssh/src/index.ts#L283-L327)会启动并校验远端助手，维持心跳。[助手](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/ssh/ssh/src/helper.ts#L30-L46)在执行机内复用 DSH 的文件、进程和权限实现。[进程数据](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/ssh/ssh/src/index.ts#L146-L197)还要通过独立的 Unix 套接字转发。SSH 在这里同时提供身份校验、控制消息和独立数据流。现有 `SshConnection` [配置](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/ssh/ssh/src/index.ts#L32-L59)没有替换底层传输的参数。仅用 SDK 启动同一个 helper 也接不回这些通道。

## 2. SDK 能直接做到哪一步

Cube 提供 [Node SDK](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/package.json#L1-L28)，可以在现有 Node Worker 里使用。Python 可以继续负责创建、查询和销毁实例，无需给每次工具调用再加一层 Python 转发。

| 能力 | SDK 与底层服务的区别 | 保留当前体验需要的工作 |
| --- | --- | --- |
| 普通命令 | [Node 请求](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/commands.ts#L232-L281)固定使用登录 Shell 和命令字符串，关闭 stdin。[收集器](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/commands.ts#L309-L381)收齐两路字节再转 UTF-8 返回，调用方拿不到普通命令的实时 PID、可写 stdin 或输出流 | 参数数组、输出上限、截断与溢出文件、取消和退出确认。[搜索](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/fs/tool-fs-search/src/index.ts#L7-L25)还依赖固定的 ripgrep 参数 |
| 其他命令入口 | [PTY](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/pty.ts#L411-L442)能交互，使用终端语义。[Python](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/python/cubesandbox/_commands.py#L240-L292)同样关闭 stdin。[Go](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/go/envd.go#L324-L399)有两路回调，同时保留完整输出 | 交互终端不适合透明承载分离的二进制管道。换语言也没有解决文件和进程回收问题 |
| 文件 | [读取](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/filesystem.ts#L109-L164)支持流和字节，[上传](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/filesystem.ts#L166-L206)没有版本条件。首次 HTTP 状态码 ≥ 400 时会改用 multipart 再发一次 | [DSH 文件接口](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/fs/fs/src/index.ts#L160-L415)还需要路径身份、链接信息、范围读取、按版本编辑、仅在不存在时创建、原子发布和错误映射。分两次请求先查再传，中间仍可能被修改 |
| 权限 | [命令默认用户](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/commands.ts#L14-L52)为 `root`，文件读写也默认请求该用户。[列表与 stat](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/filesystem.ts#L226-L240)走另一套 RPC，未暴露相同的用户参数。[示例基础镜像](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docker/Dockerfile.cube-base#L72-L80)里的 `user` 还可以免密 sudo | 显式使用受限用户，验证各接口实际 UID、只读 `/skills`、工作区权限和管理接口隔离。虚拟机隔离宿主，机内权限仍需单独执行。禁止把 `confine()` 做成无条件放行 |

Cube 仓库确实有 [DSH 接入实战](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docs/zh/blog/posts/2026-09-30-openclaw-dsh.md#L99-L125)。案例注册了四个 `cube_*` 工具并禁用部分原生工具，按 DSH Agent ID 复用。作者[列出的实测范围](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docs/zh/blog/posts/2026-09-30-openclaw-dsh.md#L692-L700)明确把透明替换列为未实现。我们按 Task 绑定，释放权归平台，不能让模型自己选择或销毁沙盒。

## 3. 最容易低估的是取消和故障接管

Cube 的 [进程协议](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/cube-envd/proto/process.proto#L8-L122)比普通 SDK 接口更丰富。可以指定程序和参数、开启 stdin，收到 PID、独立的输出字节、心跳与退出事件，还能发输入和信号。直接对接这层协议意味着我们负责维护协议兼容性。

- **默认镜像**使用 [Go envd 2026.16](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docker/Dockerfile.cube-base#L18-L46)。[进程独立于请求](https://github.com/e2b-dev/infra/blob/b8ca332f435370397bf42be614b2a5b620d65d39/packages/envd/internal/services/process/start.go#L70-L90)，[信号发给直接进程](https://github.com/e2b-dev/infra/blob/b8ca332f435370397bf42be614b2a5b620d65d39/packages/envd/internal/services/process/handler/handler.go#L348-L358)。[重新订阅](https://github.com/e2b-dev/infra/blob/b8ca332f435370397bf42be614b2a5b620d65d39/packages/envd/internal/services/process/connect.go#L19-L45)只针对仍在册的进程，[输出分发](https://github.com/e2b-dev/infra/blob/b8ca332f435370397bf42be614b2a5b620d65d39/packages/envd/internal/services/process/handler/multiplex.go#L15-L60)没有历史回放游标。
- **可选的 [Rust cube-envd](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/cube-envd/README.md#L5-L15)** 有一个直接的[反例测试](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/cube-envd/tests/process_controls.rs#L334-L381)。终止父进程或让它超时后，子进程仍能写下标记。测试随后收到结束事件，进程列表也为空。[重连](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/cube-envd/tests/process_output.rs#L83-L146)不补发遗漏输出，[同名标签](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/cube-envd/tests/process_start_list.rs#L153-L177)也无法防重复启动。这里引用的是上游测试断言。
- **DSH SSH 基线**有 [helper 租约](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/ssh/ssh/src/helper.ts#L70-L91)和[终止后等待](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/ssh/ssh/src/helper-processes.ts#L362-L386)，当前项目设为 5 秒。租约到期会启动清理，无法据此承诺 5 秒内所有后代都退出。[连接断开时](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/ssh/ssh/src/index.ts#L304-L316) DSH 也会把远端结果和清理状态视为未知。

因此要分开处理三种操作。

1. **停止一条命令**时，终止并核实该命令的受管进程。每个 Task 共用一台机器，直接销毁会中断同机其他工具。
2. **Worker 掉线**时，先核对 Task、实例代次、旧写入者和未决工具。启动请求已发出但回执丢失时，禁止自动重发有副作用的命令。DBOS 能恢复工作流，无法由此推断远端命令有没有写文件。
3. **取消整个 Task 或无法确认回收**时，停止接收新工具，必要时销毁整机。Cube [请求同步销毁](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L619-L640)，但[节点信息丢失的分支](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/sandbox_remove.go#L212-L280)可能跳过节点销毁并清路由，[上游测试](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/sandbox_remove_test.go#L66-L92)覆盖了这一点。节点失联时，仅凭删除成功或后续查不到实例不能开放新写入。应拿到旧实例退出证据，或由存储撤销旧实例写权。两者都做不到就保持阻塞。

## 4. 三条无 SSH 路径，哪条值得做

| 路径 | 我们要维护的东西 | 判断 |
| --- | --- | --- |
| B1 · 直接用 SDK 写工具 | 替换模型看到的命令、读写、编辑、搜索和交付工具，重新处理授权、版本冲突、输出预算和取消。只做执行、上传和下载会很短 | 适合功能受限的演示。按当前需求，后续要逐项补回 DSH 已有的功能，放弃 |
| B2 · 为 DSH 执行主机接一条 Cube 通道 | 保留 DSH 官方执行进程，增加认证传输、租约回收、工具路由和少数兼容处理。协议层需要越过普通 SDK | **值得做一个有限原型**。先证明断网后旧进程无法继续写入，并确认工具组合可以工作 |
| B3 · 维持现有工具组合，自己实现底层服务 | 按 [FileSystem](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/fs/fs/src/index.ts#L160-L415)、[SubprocessRuntime](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/subprocess/subprocess/src/index.ts#L124-L170)、[SandboxProvider](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/sandbox/sandbox/src/index.ts#L223-L241) 三个接口适配。还要有可信的机内进程管理和文件操作实现 | 兼容目标最完整。每次 DSH 接口或 Cube 协议升级都要维护适配。当前不立项 |

B3 可以复用 [DSH 的本地实现](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/ssh/ssh/src/helper.ts#L30-L39)，减少手写编辑和进程管理的代码，但仍需安装机内助手、设计传输和管理版本。仅文件服务就有 16 个抽象方法。当前[关闭了后台提升和 apply_patch](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-remote.mjs#L29-L47)，未装交互终端工具。第一轮只覆盖在用路径，对其余能力明确拒绝，避免为了理论上的完整替换额外实现 PTY 和后台作业。

### B2 应该怎样接

DSH 有[实验性执行主机](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/experimental/exec-host/README.zh.md#L9-L14)。[传输接口](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/experimental/exec-host/src/types.ts#L367-L382)只要求实现 `open()`，专用文件拷贝可以省略。它需要[经过身份验证、能双向传原始字节的通道](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/experimental/exec-host/src/types.ts#L265-L291)。控制端保持现有模型循环，虚拟机里只运行官方 [daemon.js serve --stdio](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/experimental/exec-host/src/daemon-entry.ts#L22-L54) 和任务代码。以下是待验证的接法。

```mermaid
flowchart LR
  subgraph trusted[可信服务端]
    P[平台任务工作流] -->|分配和回收| C[Cube 控制 API]
    P -->|绑定 Task 和实例代次| W[DSH Worker]
    W -->|MCP、提问、委派、成果归档| T[平台与外部工具]
    W -->|文件、搜索、Bash| E[DSH 执行主机接口]
  end
  E <-->|自研双向通道| X[CubeProxy]
  subgraph guest[该 Task 的 Cube 微虚拟机]
    G[envd 进程接口] <-->|标准输入输出| D[DSH 官方执行进程]
    D --> F[工作区和只读 Skill]
    D --> B[受限的命令进程]
  end
  X <--> G
```

**要自己做的五件事**

1. **接通字节流。** 在固定模板预装匹配版本的 Node、daemon、ripgrep 和 bwrap。通过 envd 的 `Start` 直接启动 daemon，启用 stdin，解析 PID，仅把 stdout 字节交给 DSH，stderr 单独限量收集。用有序的 `SendInput` 写回，处理分片、流量控制、半关闭和退出。禁止用登录 Shell 或 PTY 承载协议。需要实测 CubeProxy 的长连接、空闲超时和大帧限制。
2. **认证与回收。** 按 Task 和实例代次下发最小权限的连接信息。通过 [CubeProxy 请求头](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/sandbox.ts#L484-L509)传实例令牌，启用私有访问并校验 TLS。受限流量令牌需在创建时安全保存，[重新连接](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L695-L714)不会再次提供。控制面密钥不得进入虚拟机，机内代码也不能冒充 daemon 或调用特权接口。只有证实通道身份后才能声明 `authenticated-transport`。机内需要能在 Worker 掉线后独立到期的租约，或可靠地撤销旧实例写权。
3. **定向分配工具。** [平台选择目标](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/experimental/tool-exec-host/src/service.ts#L110-L129)，禁用[模型切换主机](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/experimental/tool-exec-host/src/index.ts#L52-L70)。只把支持远端的[文件](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/fs/tool-fs/src/index.ts#L1-L27)、[搜索](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/fs/tool-fs-search/src/exec-host.ts#L23-L55)、[Bash](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/shell/tool-bash/src/index.ts#L336-L375)调用送入当前任务。平台请求、提问、Web、[MCP 按需加载](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/mcp/mcp-client/src/tool-loading.ts#L52-L74)与调用、[读取长输出](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-output.mjs#L110-L151)留在可信端。逐项核对允许的工具，未授权或远端不可用时直接报错，禁止回退宿主机执行。
4. **兼容 Skill 与成果。** [现有 Skill 路径](../../apps/server/src/orchmesh/platform/skills.py#L385-L397)没有主机标识，固定远端时 [DSH 会筛掉目录所属主机不匹配的 Skill](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/skill/tool-skill/src/index.ts#L96-L119)。装配时要补一致的标识。[工作目录](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/session/working-directory/src/index.ts#L99-L107)、[文件工具](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/fs/tool-fs/src/index.ts#L23-L28)、[搜索](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/fs/tool-fs-search/src/index.ts#L72-L77)和 [Bash](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/shell/tool-bash/src/index.ts#L37-L45)仍有服务依赖。需要接入任务限定的文件视图，关闭未绑定的本机执行路径。让 `present` 校验同一实例的文件，保留 `dsh.deliverables` 事件与平台归档。
5. **验证能力差异。** [执行主机的文件操作](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/fs/fs-exec-host/src/index.ts#L135-L146)能复用版本保护，但大文件受消息大小限制，文本一次返回，也没有覆盖任意外部并发写的全局锁。[Bash 返回有界尾部](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/shell/tool-bash/src/exec-host.ts#L94-L116)，需测长日志和完整输出取回。Linux 受限执行[只列出 bwrap](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/experimental/exec-host/src/sandbox.ts#L20-L27)，必须在真实模板下通过[功能探测](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/experimental/exec-host/src/sandbox.ts#L104-L133)。daemon 会[向进程组发信号](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/experimental/exec-host/src/daemon.ts#L455-L463)并[等待自己启动的进程](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/experimental/exec-host/src/daemon.ts#L346-L359)，还需覆盖通道丢失、脱离进程组和旧实例继续写入。

## 5. 本轮实际做过的实验

全部在临时目录用 Node 24.24.0 完成，未改项目依赖。下表把实际运行的代码和替代掉的部分分开列出。

| 实验 | 怎么测 | 观察结果 |
| --- | --- | --- |
| Cube Node SDK 普通命令 | 转译固定版本源码，只替换 HTTP 传输。喂入 PID、第一段输出、字节 `0xff`、stderr 和退出码 7，另测缺少结束事件 | 请求为 `/bin/bash -l -c`，`stdin=false`。第一段到达时调用未返回，最终返回文本和退出码，`ff` 变成 `ef bf bd`。断流报 `process stream ended without EndEvent` |
| Cube Node SDK 写文件 | 让模拟 HTTP 服务连续返回 409 | 一次写入发了两次 POST，先 Buffer 后 FormData，缺省请求包含 `username=root`。只验证了客户端行为，未断言真实服务会返回 409 或重复落盘 |
| DSH 的本地文件实现 | 在临时目录用 `SandboxedFileSystem` 创建版本一，改成版本二，再尝试基于版本一覆盖、重复创建 | 分别报 `FS_STALE_VERSION`、`FS_NOT_OBSERVED`，版本二保留 |
| DSH 无 SSH 文件通道 | 校验 [npm 发行包](https://registry.npmjs.org/@deepseek-ai%2Fdsh-exec-host/0.3.0-rc.3)摘要，用本地标准输入输出连接真实 daemon 与 `ExecHostRegistry`，调用 `ExecHostFiles` | 一条连接完成路径解析、创建、更新和读取。过期覆盖报 `FS_STALE_VERSION`，只读写入报 `FS_SANDBOX_DENIED`，原文件保留，daemon 退出码 0。只验证 DSH 这一端 |
| DSH 工具路由 | 用[项目运行时核心](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/runtime-core.mjs)加载真实工具执行管线，给项目的 `read_tool_output`、官方 `present`、[MCP 工具定义](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/mcp/mcp-client/src/tools.ts#L431-L453)和按[平台注册方式](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/runtime/task-worker.mjs#L158-L182)构造的模拟 `request_execution` 强制指定远端目标 | 四者均在执行前报 `HOST_UNSUPPORTED`，声明 `independent` 的对照工具成功。符合 [DSH 调度规则](https://github.com/deepseek-ai/deepseek-harness/blob/181d6850adc0aee018af2e4d66def7f42f23e3be/packages/core/tools/src/pipeline.ts#L283-L294)。未启动完整主机选择插件或真实 MCP 服务 |

未启动 Cube 集群或虚拟机，未跑真实模型、真实 SSH 对照、DBOS 接管或远端取消。没有实测延迟、吞吐或资源成本。上述结果支持接口判断，尚不能证明 B2 的整条链路可用。

## 6. 怎样决定值不值得

**A 留下的成本**包括 sshd、每实例主机身份、私网路由、连接复用与套接字转发。[Cube 直连端点](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/sandbox.ts#L913-L925)默认关闭，暂停恢复或节点重启后会变化，直连还绕过代理的流量令牌检查。A 也需要用真实 Cube 模板证明身份校验和重连。**B2 能省掉这部分 SSH 专用运维**，代价是维护进程协议、断线租约、实验性 DSH 接口和工具路由。两条路径都要承担模板维护、持久工作区授权、成果归档和故障接管。

建议只投一个有明确停止条件的 B2 原型。使用同样的资源规格、任务数据和测试脚本，按下列顺序与 A 对照。

| 顺序 | 验证什么 | 通过条件 |
| --- | --- | --- |
| 1 | 私有 CubeProxy → envd → daemon 握手，同实例连续读写 100 次 | 非特权用户、身份可验证、字节无损、无跨任务访问。错误令牌和旧代次必须拒绝。受限命令实际能运行 |
| 2 | 命令产生持续写标记的子进程，分别取消、断网、杀 Worker、丢失启动回执、模拟节点失联 | 已确认停止的命令不再写入。无法确认时阻止下一位写入者，不能重复执行未决命令。覆盖同机其他命令不被误杀 |
| 3 | 只读 Skill → 授权执行 → 读写编辑和搜索 → MCP 按需加载 → 提问与继续 → `present` | 无宿主回退、无越权、无工具丢失。成果版本固定，历史会话可恢复，跨任务文件规则与[原计划](../development/cubesandbox-refactor-plan.md)一致 |
| 4 | 相同负载比较冷启动、热调用、长输出和故障恢复 | 分开记录首个工具可用时间、热调用 p50/p95、峰值内存、取消到停止写入的时间及运维步骤。单独统计虚拟机创建时间 |

前两项任一无法通过，就停止扩展 B2。若部署允许私网 SSH 且 A 通过验收，优先 A。若必须只走 CubeProxy，或 A 的主机身份与路由成本确实高，且 B2 通过全部验收，再切到 B2。只维护最终选中的一条执行路径。一个 Task 复用实例带来的收益，两条路径都能获得。
