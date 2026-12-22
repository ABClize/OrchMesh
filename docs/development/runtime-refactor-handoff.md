# OrchMesh V2 运行时重构交接与待办

更新于 2026-12-22，按[调研计划](../research/v2-stack-coupling-20261221.md#研究顺序与验收问题)编号。**第 1～5 项已落地，第 6 项还缺性能验证，第 7 项待收尾。** 本轮只做单机、单服务进程。已移除原第 8 项「拆进程与多机部署」。

**在 Mac 上接手时，先做 [macOS 兼容性评估](#macos-兼容性评估)。** 这是独立的开发环境调研，尚未在真机验收。原运行时计划仍建议先做第 7 项的结果领取，再做第 6 项的性能测量。

## 换环境先核对代码

新机器直接检出 GitHub 的 `research` 分支。聊天同步对应 `4092134`，沙盒重构、紧急撤权和工作区盘点对应 `884a37a`。

```bash
git clone --branch research https://github.com/ABClize/OrchMesh.git
cd OrchMesh
git status --short --branch
git log -1 --oneline
git merge-base --is-ancestor 884a37a HEAD && echo '已包含 v2.22 沙盒重构'
grep '^VERSION =' apps/server/src/orchmesh/platform/dispatch.py
```

已有检出时先用 `git status` 检查本地修改。工作区干净后运行 `git fetch origin`、`git switch research`、`git pull --ff-only origin research`。本次交接的[执行版本](../../apps/server/src/orchmesh/platform/dispatch.py)为 `orchmesh-v2.22`。

新环境使用独立的开发配置和临时数据。Git 不包含本地密钥、数据库、沙盒镜像和 `.data/`。Linux 安装见 [README](../../README.md#-快速开始)。接已有部署时先读[升级与回退手册](task-runtime-v2.md#从旧版切换)。v2.22 改了 DBOS 停止工作流的入参和步骤，先在 v2.21 排空旧任务、沙盒和工作流，停服备份后切换。此轮无新增业务表迁移。

## macOS 兼容性评估

**待真机验证。** 目标是在 Mac 上开发并保留 Linux 部署能力。先评估当前自托管 BoxLite 与 Harness Workspace 能否满足要求。如果需要换方案，记录无法满足的具体条件后再比较。

[BoxLite 官方安装说明](https://docs.boxlite.ai/getting-started/installation)列出 Apple Silicon 上的 Hypervisor.framework，Intel Mac 不在官方支持范围。项目锁定的 [BoxLite 0.10.8](https://pypi.org/project/boxlite/0.10.8/#files) 在 [uv.lock](../../apps/server/uv.lock) 中为 Python 3.12 提供的 Mac 包标记为 `macosx_14_0_arm64`。首轮建议用 macOS 14 或更新版本、原生 ARM64 Python 3.12。依赖能安装、项目能启动和沙盒可安全回收需要分别验证。

**第一步**　在仓库根目录记录环境并验证依赖。首次排查先分开运行命令，方便定位失败发生在依赖安装、镜像准备还是 VM 启动。

```bash
sw_vers -productVersion
uname -m
sysctl -n kern.hv_support
node --version
uv sync --directory apps/server --locked --python 3.12
uv run --directory apps/server --locked python -c 'import platform, boxlite; print(platform.machine())'
npm --prefix apps/web ci
npm --prefix apps/web run build
```

- [ ] **基础开发**　核对 [Node 版本](../../.node-version)和 [Makefile](../../Makefile) 的安装步骤。在独立 PostgreSQL 环境验证前后端启动、纯聊天、只读 Skill 和无需 VM 的测试。记录没有虚拟化能力时仍能开发哪些功能。
- [ ] **沙盒启动**　先用官方 SDK 在本机启动、执行命令、停止和删除一台测试 VM，再通过 Harness 用项目的 ARM64 OCI 镜像验证。核对 [boxes.py](../../apps/server/src/orchmesh/platform/boxes.py) 的 `/dev/kvm` 检查、镜像架构、只读挂载、默认断网和用户权限。保留 Linux 的检查，禁止退回宿主机执行 Agent 命令。
- [ ] **退出与接管**　检查 `process_identity` 读取的 `/proc/<pid>/stat` 和 `/proc/sys/kernel/random/boot_id`。优先找 BoxLite 官方可用的退出证据，再评估 macOS 进程与系统启动标识。覆盖 PID 复用、Worker 强停、重启接管、紧急撤权、VM 已删除而释放事务未提交。旧实例未确认退出时不得释放名额或增加第二个写者。
- [ ] **文件下载**　[workspace.py](../../apps/server/src/orchmesh/workspace.py) 通过 `/proc/self/fd` 返回文件。评估从已打开的文件描述符直接响应。保留[目录约束](../../apps/server/src/orchmesh/workspace_access.py)，验证越权、符号链接、路径替换、范围请求和客户端断开后的资源释放。
- [ ] **记录结论**　在本节补上机型、系统和依赖版本、可复现命令及结果。分别标出前端、后端、工作区、故障恢复在 Mac 上通过、受阻或未测的项目。若提出适配方案，说明改动范围和 Linux 回归结果。历史 Linux/KVM 的通过记录仅供对照。

## 已经完成

| 项目 | 已落地的行为 |
| --- | --- |
| 1．任务与运行时职责 | 平台管理 Task 归属、授权和结算。DBOS 负责调度、等待和重放。Pydantic AI 负责 Agent 循环与工具执行 |
| 2．多智能体协作 | 移除 `work_key`，按任务 ID 发现、委派、加入、等待、领取。普通停止沿创建树传播，共享与等待各自校验 |
| 3．Harness 与助手能力 | 会话和分支、提问与审批恢复、工具按需加载、上下文召回、原件和结构化交付。创建助手、试运行、版本发布与个人资源授权已接通 |
| 4．聊天状态同步 | 去掉 Pi 转换层，assistant-ui 使用服务端归属的消息。刷新、断线重连和跨窗口回答已验证 |
| 5．沙盒与工作区 | 自托管 BoxLite + Harness Workspace。每个 Task 最多一台活动 VM，按需启动，等待前封存退出。接管复核挂载和身份，退出证据不足时保留名额。支持并行回收、紧急撤权和离线只读盘点 |

正常撤权在后续访问时复核权限。显式紧急撤权还会请求停止受影响的整组任务，包括借用关联文件的活动分支。收到停止回执只代表请求已受理。已发送的外部请求无法撤回，未知结果不可自动重发。细节见[执行架构](../architecture/agent-platform-v2.md)和[沙盒回收手册](task-runtime-v2.md#紧急撤权与沙盒回收)。

## 运行时剩余待办

### 第 7 项　统一业务规则与接口错误

- [ ] 先补对照测试。同一结果立即领取和等待后领取，分别覆盖成功、未加入、授权中途撤销、目标已停止、重启后继续。确认没有重复领取、越权读取或泄露私有任务是否存在。
- [ ] 收拢拒绝原因。[collect_result](../../apps/server/src/orchmesh/platform/coordination.py#L464) 当前抛出 HTTP 404，[工具调用](../../apps/server/src/orchmesh/platform/collaboration_tools.py#L208)和[等待恢复](../../apps/server/src/orchmesh/platform/lifecycle.py#L371)各自解释。优先复用[现有错误类型](../../apps/server/src/orchmesh/platform/tool_errors.py)，只在各自入口生成 HTTP 响应或模型可处理的提示。
- [ ] 核对受理、执行、授权和恢复如何读取 [ExecutionSpec](../../apps/server/src/orchmesh/platform/admission.py#L117)。先收拢确实重复的字段判断，保留原事务边界和冻结版本语义。若改变 DBOS 重放数据或步骤，按执行版本切换规则处理。

**完成条件**　同一业务判断只维护一处，两条领取路径返回一致的业务含义和重试建议。权限撤销、事务回滚和恢复验收通过。优先跑 `test_task_coordination.py`、`test_shared_tasks.py`、`test_async_collaboration.py` 与 `test_emergency_revocation.py`。

### 第 6 项　量化实时同步的查询开销

- [x] 聊天断线重建、跨窗口同步、服务与数据库中断恢复已验证。18 条并发订阅时仍能答题并完成任务。该实验检查了连接与事务占用。
- [ ] 给[协作图与任务详情订阅](../../apps/server/src/orchmesh/platform/observation.py#L591)补性能基线。目前协作图保持连接时每秒重新查询，任务详情在没有更多分页时也每秒检查。分别记录空闲、运行、等待答复和重连时的订阅数、每秒 SQL 查询数及页面更新延迟。
- [ ] 根据测量结果决定是否减少重复查询。同一负载下复测，保留鉴权、撤权、断线恢复和历史去重。证据显示现状足够时，记录结论即可。

**完成条件**　给出可复现的负载、查询量和延迟数据。断线重连不漏消息、不重复动作，旧状态不会覆盖新任务。优先跑 `test_observation.py`、`test_auth_lifetime.py` 和聊天相关测试，再做浏览器验收。

## 上次验证与收尾

以下为[已有验收记录](task-runtime-v2.md#v222-故障验收)，换环境后需要按改动范围复验。

- `make check`、前端生产构建、前端 531 项和分组执行的后端 666 项测试通过。归档入口最后一次合并后复跑了 75 项相关后端测试。
- `make test-platform-recovery` 覆盖 21 个脚本。真实 PostgreSQL 与 DBOS 验证了故障接管、并发取消和等待恢复。停止子流程命名调整后单独复验运行诊断。
- `make test-sandbox`、`make test-restore`、`make test-sandbox-network` 在本机 KVM 环境通过。归档入口调整后复跑了沙盒故障、交付与还原脚本。无 KVM 的环境可先做第 6、7 项，记录跳过的 VM 验收。
- 浏览器验证过管理员紧急停用 Skill、旧 VM 退出和下一任务恢复原文件。该场景使用脚本模型。真实模型的[协作对照](live-reuse-20261222.md)另有记录，任务发现偏晚、独立复核误用旧结果等效果优化已暂缓。

完成第 6、7 项后更新本页和[验收手册](task-runtime-v2.md)，写明实际提交、运行过的检查和遗漏。继续复用现有框架，保持单机范围。内置知识库、专用计算引擎和新的调度系统都不在本轮计划内。
