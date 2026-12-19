# 执行目录与权限

核对日期：2026-11-06；已按用户确认恢复持久挂载与同对话工作文件复用。本文描述当前实现，目录以项目默认数据目录 `/project/OrchMesh/.data` 为例。

实际 agent 使用成本与内置 Skill 的镜像兼容性缺口，另见[执行流程易用性审视](../development/agent-execution-usability-review-20261106.md)。

容器属于 Task，工作文件单独持久保存。主对话的 `/workspace` 绑定该账号与对话的目录，后续 Task 复用；并行子任务绑定各自独立目录。绑定 Skill 整包仍只读挂载到 `/skills`。

## 1. 谁在哪里运行

| 运行部分 | 所在位置 | 主要职责 |
| --- | --- | --- |
| FastAPI、DBOS、DSH worker | 平台宿主机的可信进程 | 认证、资源归属、任务调度、模型调用、Session、平台业务工具 |
| 模型发起的 Bash、Python、Node 脚本 | 对应 Task 的 Docker 容器 | 处理任务文件、运行 Skill 脚本、安装任务依赖、生成结果 |
| MCP 工具 | 平台 worker 通过 HTTP/SSE 连接的 MCP 服务 | 由该服务实现对应业务能力，独立于任务容器的 Bash |

平台启动容器内的 SSH 服务；模型命令通过 SSH 以非 root 的 `node` 用户运行。输入导入、文件归档、容器删除由可信平台代码管理，不属于模型可自由调用的 Docker 权限。

```mermaid
flowchart TB
  P[平台与 DSH worker] -->|SSH 命令| C[Task 容器中的 node 用户]
  P -->|HTTP 或 SSE| M[绑定的 MCP 服务]
  S[平台保存的技能快照] -->|只读挂载| R[容器 /skills]
  D[持久工作目录] -->|读写绑定| W[容器 /workspace]
  A[平台保存的输入与成果] -->|授权输入复制| W[容器 /workspace]
  C -->|读取脚本| R
  C -->|处理文件| W
  W -->|present 受控导出| A
```

## 2. 容器里的目录

| 路径 | 内容 | 模型工具的读写范围 | 生命周期 |
| --- | --- | --- | --- |
| `/workspace` | 脚本、工作文件、依赖、缓存、待交付结果 | 执行阶段可读写；默认命令工作目录 | 主对话后续 Task 复用；子任务各自持久保存，容器回收不删除 |
| `/workspace/inputs/<文件ID>/<文件名>` | 获授权的附件或既有成果副本 | 副本归 `node` 所有，可读写；再次导入不覆盖已有编辑，不跟随链接 | 随持久工作区保留，原件独立归档 |
| `/skills/<技能名>` | 本任务绑定版本的 `SKILL.md`、脚本、参考资料、资源 | 只读挂载，可读取；有执行能力时可用解释器运行脚本 | 容器结束后卸载，平台临时技能快照一并清理 |
| `/opt/orchmesh/node_modules` | 官方 SSH helper 所需的锁定运行依赖 | 只读挂载；不用于安装任务依赖 | 宿主安装目录保留，挂载随容器结束 |
| `/tmp` | 临时文件 | `workspace-write` 文件策略允许临时区写入 | Docker 层为 tmpfs；命令沙盒可能提供更短命的临时区，不用于保存成果 |
| `/home/node` | 容器用户目录及 SSH 公钥入口 | OS 层由 `node` 使用，但默认模型工具的可写根是 `/workspace` 和临时区，不能把 HOME 视为任意可写工作区 | 容器销毁时释放；公钥是只读挂载 |
| `/usr`、`/bin` 等 | 镜像中的解释器和系统程序 | 可读取和执行已有程序，不作为模型安装或修改系统文件的目标 | 镜像内容保留，任务的可写层随容器释放 |

另外，平台会把锁定的 `rg` 二进制按相同绝对路径只读挂入容器。

这里有三种不同含义的“只读/可写”：Docker 的只读挂载、Linux 用户权限、DSH 的文件沙盒策略。模型命令同时受这些条件约束。平台管理员直接运行 `docker exec` 的权限，不能当作模型命令工具的权限。

## 3. 平台保存的目录

```text
/project/OrchMesh/.data/
├── inputs/<文件ID>/<文件名>                 # 上传原件，持久保存
├── workspaces/<owner>/<对话摘要>/work/      # 主对话持久目录，读写挂到 /workspace
├── tasks/<任务ID>/
│   ├── work/                              # 仅子任务使用，各自持久保存
│   ├── skills/<技能名>/...                 # 版本快照，只读挂到 /skills
│   ├── ssh/                               # 私钥、配置、known_hosts、SSH 包装器
│   ├── artifacts/<成果ID>/<文件名>          # 正式成果，持久保存
│   └── effective-prompt.json               # 提示词观察快照，存在时保留
├── dsh/
│   ├── sessions/                          # 原生 Session、历史及恢复记录
│   └── tool-outputs/                      # 超长工具结果的受控留存
├── logs/                                  # 平台轮转日志
└── jwt-secret                             # 平台密钥资料，不挂入任务容器
```

主对话目录按 owner 与对话 ID 摘要定位，子任务按 Task 定位。路径不依赖模型传入的目录。宿主工作目录的未挂载父目录保持私有；挂载根允许镜像固定 `node` UID 写入。已有历史目录不批量搬动或删除。

宿主的 `apps/runtime/node_modules` 通过只读挂载提供运行依赖。平台 `.env`、SSH 私钥、DSH Session、业务数据库和整个用户目录不挂入任务容器；SSH 公钥单独只读挂载。当前部署的业务、DBOS 与 A2A 数据保存在 PostgreSQL，不属于容器 `/workspace`。

工具结果留存并不等于文件交付。`read_tool_output` 使用原生 Session 中的授权记录和不透明句柄读取大结果，不能拿任意宿主路径当 locator。

## 4. 三种工具权限

智能体定义的 `tools` 配置控制工具装配。任务受理时冻结本次定义；之后编辑智能体不会偷偷改变这项已受理任务的配置。

| 配置 | 控制什么 | 与目录的关系 |
| --- | --- | --- |
| `execution` | 是否提供 `request_execution`，以及后续启用容器命令和文件处理工具 | 获得执行阶段后使用 `/workspace`，读取 `/skills` 中的脚本 |
| `web` | 官方网页读取工具；配置了搜索服务时还提供搜索 | 工具注册开关，不是 Docker 的断网开关 |
| `collaboration` | 发起子智能体任务、等待、查询任务列表、获取任务结果 | 各子任务使用自己的容器和 `/workspace` |

`discover_agents` 是目录查询工具；关闭协作任务能力时，目录查询仍可存在，但发起委派的工具不再提供。

每个任务应用自己智能体的配置。委派后的子任务使用子智能体自己的工具、Skill 和 MCP 绑定；父智能体关闭执行能力，并不会自动关闭子智能体的执行能力。

平台业务工具另外按账号、作者、管理员和任务归属校验。执行权限不会自动授予发布智能体、管理他人资料或读取平台数据库的能力。

## 5. 执行阶段怎么启用

| 任务阶段 | 容器/文件服务 | 模型可用能力 |
| --- | --- | --- |
| 无 Skill、未请求执行 | 不因普通聊天而启动容器 | 平台业务工具，以及已启用的 Web/MCP 等工具 |
| 已绑定 Skill、未请求执行 | 提前准备任务容器与 SSH 文件服务 | 官方技能目录、说明加载及文本 `read`；可读附属参考文件，不提供 Bash、写入、编辑或 `present` |
| 定义允许执行，但尚未启用 | 提供 `request_execution`；若有 Skill，可能已提前有容器 | 模型可请求进入执行阶段，执行工具尚未装配 |
| `request_execution` 已受理 | 保留或准备同一 Task 的容器，原生 Session 继续执行 | Bash、文件读写与搜索、`present` 等官方远端工具 |

默认 OrchMesh 当前绑定内置 Skill，因此通常会提前准备文件服务容器。看到容器或 `/workspace` 存在，并不表示已经启用了 Bash。

`request_execution` 是已经获准的能力装配请求，不是每次运行脚本前的人工确认弹窗。它把 `Task.sandbox` 标记为已启用，随后通过现有 DBOS/DSH 生命周期继续同一 Task。

获准的 `request_execution` 入口在启用后仍可调用；已就绪时返回 `execution_ready`，不再结束 Turn 或重新装配。只有成功返回 `execution_requested` 才触发能力切换，失败或未知工具调用不会被误判为已请求执行。

正常启用执行后的原生续接会明确说明工具已就绪，保留任务受理时冻结的管理员继续提示。读取已绑定 Skill 的参考文件不需要先请求执行。

同一主 Session 的最近主 Task 已启用执行、且本次冻结定义仍允许执行时，后续 Task 直接准备自己的执行容器和工具。当前权限被撤销则不继承；之后恢复许可也不会越过最近一次未启用的 Task 回溯更早记录。子任务、新对话及历史分支不继承其他 Task 的执行激活状态。图片读取需要另行接入原生附件服务，本轮只验证文本读取。

命令和文件工具配置为 `workspace-write`：允许修改 `/workspace` 和平台临时区。官方命令 provider 在 SSH 端选择文件沙盒后端；没有可用后端时按错误处理，不回退到宿主 Shell。

当前平台组合没有注册额外的沙盒提权审批通道。锁定 SDK 的提权逻辑在缺少审批服务时拒绝请求；不能依赖自行切到 `danger-full-access` 来解决目录写入问题。

## 6. Skill 脚本如何运行

技能包在平台保存为版本化快照，每项任务仅解包它绑定的版本。可读取、预览的市场技能不等于本任务已绑定的技能。

有执行能力后，agent 用容器里的 Python、Node 或 Bash 读取 `/skills/<技能名>/scripts/...` 来运行脚本，把输出位置指向 `/workspace`。只读约束不阻止解释器读取脚本，但阻止脚本修改原技能目录。

当前技能包解包按文件字节恢复，不保留单独的 Unix 可执行位。应显式调用对应解释器；需要直接执行、修改或在自身目录生成文件的脚本，可先将所需技能目录复制到 `/workspace`，再在那里安装依赖和运行。

绑定 Skill 不保证它要求的第三方依赖已经安装。标准任务镜像基于 `node:24-bookworm-slim`，提供 Node.js、Python 3、`python` 别名、PyYAML、Python venv 和 Bash；宿主机安装的软件不会自动出现在任务容器里。需要额外 Python 依赖时，在 `/workspace` 创建虚拟环境，通过该环境的 `python -m pip` 安装和执行，不修改系统 Python。额外依赖、包管理器缓存和中间结果放到 `/workspace` 后会保留；写到系统层或 `/tmp` 的内容随容器回收。自定义镜像需自行验证相应能力。

内置 `skill-creator` 的已知版本另外获得可信运行适配说明：模块脚本的调用目录、可写输出位置、静态评审及平台草稿入口。仅匹配本任务已绑定的 builtin 身份和准确版本；不修改上游 Skill 包，也不把同名市场技能当内置技能。Claude CLI 专属评测与描述优化流程仍不具备运行条件，不能据此声称所有脚本均适配。

重建标准镜像后，可运行 `uv run --directory apps/server python ../../scripts/check-sandbox-skills.py`。该探针在非 root、断网、Skill 只读挂载的容器里实际校验、打包并核对 ZIP 内容，同时验证虚拟环境 pip 可用；不调用模型或安装任务依赖。变更前的轨迹见[易用性审视](../development/agent-execution-usability-review-20261106.md)，本次完整验收见[Skill 易用性修复](../development/skill-usability-20261106.md)。

## 7. MCP 和联网的范围

默认 OrchMesh 读取当前用户为它启用的 MCP 连接。自建智能体使用自己版本中明确绑定的连接；已发布智能体由平台验证版本与作者归属后，使用作者的同一份连接配置。绑定集合随版本固定，连接的当前配置在装配时读取。

当前 MCP 只支持 Streamable HTTP 和 SSE 连接，由可信 worker 装配官方客户端；MCP 调用不要求先启用容器执行能力。

`web`、`execution`、MCP 绑定分别控制不同工具入口。当前 Docker 配置没有全局断网、域名白名单或网络出口配额；开启执行能力后，命令仍可能联网，绑定的 MCP 也可独立访问其业务服务。

## 8. 回收与存储边界

主任务与 A2A 子任务各有 Task ID 和容器。同一主对话后续任务沿用 Session 历史，也挂载同一个持久工作目录；不同对话及每项并行子任务的目录隔离。当前容器消失不代表工作文件消失。

同一 Task 的执行能力切换、提问和依赖等待保留容器。终态日志与成果成功封存提交、实际写入者退出后，平台核验正式副本，再回收容器和临时技能/SSH 目录。导出或封存失败时保留执行文件。完整状态规则见[任务工作区生命周期](../development/task-workspace-lifecycle.md)。

`present` 交付的文件保存到独立持久 `artifacts`，后续下载由 FastAPI 按成果 owner 校验；技能草稿通过 `save_skill_draft` 独立导出并保存。写在 `/workspace` 的普通文件也会保留，但不会自动成为正式交付或技能库条目；聊天里的路径文字本身不构成下载授权。

成果链接中的 `@artifacts/<成果ID>/<文件名>`（部分工具记录带有 `/workspace/` 前缀）是平台下载引用，不代表容器中另有这个挂载目录。后续任务获授权使用该成果时，会把它复制到自己的 `/workspace/inputs/`。

当前已设置容器内存上限 `1g`、进程上限 `256`。尚未设置任务磁盘硬配额和 CPU 硬配额。持久工作区中的 npm 包和缓存、上传附件、正式成果、Session、工具大结果及平台日志仍会使用宿主存储；任务回收不删除这些持久资料。

## 9. 核查依据

| 核查点 | 主要源码 |
| --- | --- |
| 容器、只读挂载、SSH 用户、输入复制 | [sandbox.py](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/server/src/orchmesh/platform/sandbox.py)、[sandbox.Dockerfile](../../deploy/sandbox.Dockerfile) |
| 任务工具配置、版本冻结、执行阶段 | [catalog.py](../../apps/server/src/orchmesh/platform/catalog.py)、[engine.py](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/server/src/orchmesh/platform/engine.py)、[task-worker.mjs](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/runtime/task-worker.mjs) |
| 远端文件与命令能力、文件策略 | [task-remote.mjs](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/runtime/task-remote.mjs) |
| Skill 快照和解包 | [skills.py](../../apps/server/src/orchmesh/platform/skills.py) |
| 输入、成果与安全导出 | [inputs.py](../../apps/server/src/orchmesh/platform/inputs.py)、[artifacts.py](../../apps/server/src/orchmesh/platform/artifacts.py)、[workspace_access.py](../../apps/server/src/orchmesh/workspace_access.py)、[workspace.py](../../apps/server/src/orchmesh/workspace.py) |
| Session 与工具大结果 | [sessions.py](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/server/src/orchmesh/platform/sessions.py)、[task-output.mjs](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/runtime/task-output.mjs) |
| MCP 归属与装配 | [mcp.py](../../apps/server/src/orchmesh/platform/mcp.py)、[task-mcp.mjs](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/runtime/task-mcp.mjs) |
| 终态回收与保留条件 | [task_workspace.py](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/server/src/orchmesh/platform/task_workspace.py) |

文件沙盒、审批缺失时拒绝提权、命令环境传递另核对了锁定安装的官方 `dsh-sandbox-local`、`dsh-sandbox`、`dsh-tool-bash`、`dsh-bash-local` 与 `dsh-subprocess-ssh` 实现。本文为源码梳理，并补充了上述指定 Skill 脚本的运行验收；这些证据不等同于对所有外部 MCP 服务或所有 Skill 脚本完成了权限测试。
