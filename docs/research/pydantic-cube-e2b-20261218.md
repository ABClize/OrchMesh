# Pydantic AI 的 E2BSandbox 能直接接 CubeSandbox 吗

2026-12-18 · OrchMesh `475e08f` · [Pydantic AI 2.82.0](https://github.com/pydantic/pydantic-ai/tree/v2.82.0) / Harness 0.82.0 · [E2B Python 2.68.0](https://pypi.org/project/e2b/2.68.0/) · [CubeSandbox 和 Python SDK 0.9.0](https://github.com/TencentCloud/CubeSandbox/releases/tag/v0.9.0)

**基础文件和命令协议兼容。开启每台沙盒的独立访问令牌后，原样接入会在第一条文件请求收到 403。** 对 OrchMesh，建议复用 Pydantic AI 的 Workspace 接口、FileSystem 和 Shell。由平台写一个 Cube 工作区后端，直接调用 Cube 官方 Python SDK。保留私有访问、按需启动和每个 Task 独立的工作区。

## 实际跑了什么

[复现脚本](../../.scratch/cube-sdk-execution/probes/pa_cube_e2b_lab.sh)下载校验发布包，启动官方 CubeAPI。Nginx 加载发布包内的 CubeProxy Lua 路由和令牌校验逻辑。命令实际在临时 QEMU/KVM 虚拟机执行，来宾系统采用 [Cube 官方基础镜像](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docker/Dockerfile.cube-base#L22-L87) `2026.16` 的文件系统，运行其中的 Go envd 0.5.13（b8ca332），补入启动脚本、BusyBox 和 ripgrep 16.0.0。未运行 Docker、SSH、DSH Helper、bwrap 或自建来宾常驻程序。

[实验替身](../../.scratch/cube-sdk-execution/probes/pa_cube_e2b.py#L53-L153)模拟 CubeMaster 分配、状态、续期和删除，预填代理缓存替代 Redis。两组测试 ID 共用一台来宾机，私有令牌由测试程序随机生成。框架使用 FunctionModel 按固定顺序调工具。没有验证多机隔离、真实挂载、生产认证、证书、网络规则强制执行、实例停机、DBOS 故障接管或真实模型选工具的准确性。实验中的“重连”指另一个客户端或进程重新访问仍在运行的同一环境。

| 实验 | 观察到的结果 |
| --- | --- |
| [原装 E2BSandbox](../../.scratch/cube-sdk-execution/probes/pa_cube_e2b.py#L548-L610) 接本机 CubeAPI 和 CubeProxy，代理不要求独立令牌 | 建目录、运行命令、写入、读取、重连再读成功，删除请求送到模拟 Master |
| 同样配置挂 FileSystem，模型仅回答一句话 | 第一次调用模型前已发出创建请求 |
| 关闭公开访问，直接用 E2BSandbox | 创建成功，`MakeDir` 返回 403。跳过建目录后能读取创建返回的令牌，直接执行命令仍返回 403。错误令牌也被拒绝 |
| [补上令牌的 E2B 后端](../../.scratch/cube-sdk-execution/probes/pa_cube_e2b.py#L292-L316) 和 [Cube SDK 工作区原型](../../.scratch/cube-sdk-execution/probes/pa_cube_e2b.py#L333-L400) | 两条路径各自通过 6/6。写入 apple，改成 pear，读回、按文件名找、查内容，再运行 cat 得到 pear |
| [Cube 原生文件和命令](../../.scratch/cube-sdk-execution/probes/pa_cube_e2b.py#L402-L436) | 验证执行账号为 user、创建目录、列目录、读写 256 种字节、删除、退出码 7 和 stderr |
| [新 Python 进程接管](../../.scratch/cube-sdk-execution/probes/pa_cube_e2b.py#L480-L519) | 两个 SDK 的 connect 均能返回对象，均未取得原令牌。直接读文件都被拒绝。给 E2B 客户端传普通 headers 同样无效。经管道交接原令牌并重建数据连接后，两边均能读回文件和运行 cat，未发新建请求 |
| 限时 0.45 秒，前台命令计划在 1.3 秒后写文件 | 两条路径均未见延迟写入。E2B 抛 WorkspaceTimeoutError，Cube 多次运行分别出现 deadline_exceeded 和 ReadTimeout |
| [确认命令已启动，再取消等待](../../.scratch/cube-sdk-execution/probes/pa_cube_e2b.py#L521-L546) | E2B 路径本例没有后续写入。Cube 同步 SDK 经 asyncio.to_thread 调用，协程取消后，来宾命令仍在 1.5 秒后写入文件 |

**取消和超时要分开验收。** 前一个测试把超时传给了远端。后一个测试取消了本地等待，远端仍有执行时间。即使上层协程返回了取消结果，也要阻止新执行者接手原可写目录。未出现延迟写入只代表该条命令的观察结果。

## 为什么能连上却用不了

1. **申请实例和访问实例走两条连接。** [Harness 的入口](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/e2b_sandbox/_capability.py#L165-L207)可以注入 E2B 客户端。`api_url` 指向 CubeAPI，`sandbox_url` 指向 CubeProxy。[CubeProxy 可以按 SDK 的实例 ID 和端口路由](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeProxy/lua/rewrite_phase.lua#L23-L53)。出网开关和入站访问令牌互相独立。两条创建路径的禁外网参数都到达了模拟 Master。
2. **私有访问的请求头缺了一项。** [CubeProxy 校验](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeProxy/lua/sandbox_backend.lua#L14-L52)要求 `E2b-Traffic-Access-Token` 或 `Cube-Traffic-Access-Token`。[E2B 创建](https://github.com/e2b-dev/E2B/blob/67221bb43a8e1acb4c2eeeafa48ecc04cae3a670/packages/python-sdk/e2b/sandbox_async/main.py#L1363-L1388)会保存令牌，但[重连](https://github.com/e2b-dev/E2B/blob/67221bb43a8e1acb4c2eeeafa48ecc04cae3a670/packages/python-sdk/e2b/sandbox_async/main.py#L1236-L1261)和创建都只自动加入路由头与可选的 envd 凭据。[普通 headers 未透传给文件和命令](https://github.com/e2b-dev/E2B/blob/67221bb43a8e1acb4c2eeeafa48ecc04cae3a670/packages/python-sdk/e2b/connection_config.py#L460-L467)。额外注入数据请求头可行，但实验用的 [AsyncSandbox 构造函数已被标为弃用](https://github.com/e2b-dev/E2B/blob/67221bb43a8e1acb4c2eeeafa48ecc04cae3a670/packages/python-sdk/e2b/sandbox_async/main.py#L103-L116)。
3. **恢复需要自行保管秘密。** Cube SDK [创建后自动发送令牌](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/python/cubesandbox/sandbox.py#L1468-L1486)，[只在创建时返回一次](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/python/cubesandbox/sandbox.py#L196-L212)。实验用 `Sandbox(data=..., config=...)` 重建对象，依赖当前版本响应字段。[connect 本身](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/python/cubesandbox/sandbox.py#L497-L542)没有接收旧令牌的参数。应封装这处版本依赖，升级时复跑，优先争取上游支持显式传入旧令牌。
4. **挂载和生命周期还需要单独处理。** [Harness 创建](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/e2b_sandbox/_backend.py#L606-L652)固定请求到期暂停，未传 Cube 的 `metadata["host-mount"]`、节点限制或卷参数。实验捕获到 `auto_pause=true`。Cube SDK 创建时，测试挂载声明和操作标记分别到达 Master 的 annotations 和 labels。见[服务端逐项核对](cube-e2b-server-contract-20261218.md)及[目录挂载条件](cubesandbox-workspace-persistence-20261218.md)。

## OrchMesh 需要自己做什么

[现有 Engine](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L688-L729)遇到执行授权或 Skill 就准备环境。[TaskWorkspaces](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/task_workspace.py#L45-L92)在回收前核验正式成果，这条规则值得保留。建议分三处改动。

| 位置 | 要做的事 |
| --- | --- |
| 工作区提供方 | 先校验用户、Task、授权和执行代次。给框架稳定的逻辑引用和固定目录 `/workspace`。纯聊天、查已授权 Skill 不分配。首次工作区工具调用才创建或接回 Cube，实际检查目录、用户和权限。同一 Task 串行，独立子任务各自绑定 |
| [工作区后端](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/workspaces/protocol.py#L141-L237) | 沿用 [6 个工具](../../.scratch/cube-sdk-execution/probes/pa_cube_e2b.py#L438-L477)。文件名和内容查找分别映射 find_files、grep，模板内带 rg。适配同步 SDK、路径、二进制、文件元数据、异常、超时和输出上限。固定非特权用户。Cube 的 [read](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/python/cubesandbox/_filesystem.py#L133-L151) 对缺失文件报通用 OSError，原型核实缺失再转为 FileNotFoundError，解决首次写入失败。仍需覆盖链接、权限、并发和大输出 |
| Task 执行与恢复 | 创建前记录意图和唯一操作号，创建后保存实例 ID、模板、工作副本版本和加密凭据引用。令牌不进入模型上下文、WorkspaceRef、普通日志或 DBOS 步骤返回值。DBOS 恢复后先查归属和执行代次，再验证原实例、令牌和工作区标记。丢失令牌或操作结果未知时先核实，禁止盲重发 |

[Cube 的同步命令接口](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/python/cubesandbox/_commands.py#L240-L347)没有返回可供另行停止的命令句柄。[E2B 后端会另外发停止命令](https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/e2b_sandbox/_backend.py#L791-L852)。选择纯 Cube SDK 时，取消后先撤销旧执行者的发布权限，记录未决操作并请求回收。若无法确认停写，[新一代只能使用已确认版本的独立副本](../architecture/task-recovery-and-sandbox-state.md#L9)，旧副本隔离待清理。直接重挂同一可写目录仍需[节点侧退出证据](cubesandbox-exit-evidence-20261218.md)。文件隔离也无法撤销已经发生的外部操作。

## 复现和下一步

在独占的 Ubuntu 26.04 amd64 开发机以可访问 KVM 的普通用户运行。需要 gh、uv、skopeo、静态 BusyBox、cpio、curl，以及可从 apt 下载的当前内核。脚本在临时目录解包运行，测试服务只绑定回环地址，退出时关闭虚拟机并删除临时目录。测试中使用的令牌是临时合成值。

```bash
bash .scratch/cube-sdk-execution/probes/pa_cube_e2b_lab.sh
```

本机从空目录复跑通过。`PASS` 表示复现表中观察结果，包含预期的 403 和取消后的迟到写入。原型只接受固定测试输入，不能直接作为生产权限边界。

下一轮在真实单节点 CubeMaster、Cubelet、Redis 和持久存储上跑同一组工具，加入开出网例外、只读 Skill、并行子任务隔离、强杀 Worker 后 DBOS 接管，以及旧实例失联后禁止发布的验收。最后销毁一个 Task 的实例，在同一对话的新 Task 中读回上一版文件，确认完整交接。
