# OrchMesh V2 运行时重构与验收

更新于 2026-12-24，按[调研计划](../research/v2-stack-coupling-20261221.md#研究顺序与验收问题)编号。**第 1～7 项已在本地工作区完成。** 业务仍由一个进程调度，独立执行进程负责管理任务沙盒。保留单机范围，不扩展到多机调度。基线为 `research@80ca0ab`，当前工作区执行版本为 `orchmesh-v2.24`。

**下一阶段**　从[产品体验优化交接](product-experience-handoff.md)开始。优先复跑采购简报、长对话和待回答问题，按实际卡点决定改动。

## 真实对话与文件交付 · 2026-12-24

在 Mac mini 开发服务、OrbStack Linux ARM64 和 Ego Lite 上，使用百炼 `qwen4-max` 和合成数据验收。对话以 `[OrchMesh 验收]` 标记。以下是本次样例的表现，不代表模型长期通过率。

- **处理文件。** 上传 7 笔采购记录，下载并逐行复算两版 CSV，合计从 1,984.53 元变为 1,804.64 元。离线 HTML 简报与两版明细一致。把两个下载件放进新对话独立复核，找到了 P002 和 P007 两笔变动，合计减少 179.89 元。
- **首条消息。** 在智能体库、技能库与新对话之间来回切换，草稿文字、两份附件、模型与思考强度保持一致。文件只在当前标签页内存中保留。用超长文件名触发部分上传失败，换新对话重选后只带新文件。已确认的上传在原对话重试时复用。网络丢失回执通过前端模拟验证，直接重传仍可能产生重复文件。
- **对话过程。** 等待选择时间时刷新，选项仍能回答，通知使用所选时间。详情兼容两种工具调用格式，实测移除 5 张空白回复卡并保留 5 次工具操作。开发热更新后切换思考强度，连续三次都能同步列表和当前值。
- **创建和委派。** 在临时库用自然语言创建住宿核报助手、试跑、发布并在新对话点名委派。原先助手把未提发票当作无票。升级到 `agent-creator` v13 后，未提时先问，确认有票后对 463 元按上限 380 元给出自付 83 元，明确无票时只答「待补票」。主助手按要求逐字转达，旧版本绑定保留。另用 `live_collaboration.py --live` 验证中断工作进程后接管、下载和新沙盒读回。

**本地回归**　`./scripts/check.sh` 与前端构建通过。后端 765 项、验收脚本离线校验 23 项、前端 574 项通过。以上浏览器和真实模型验收单独计算。

## 安装、首条消息与历史查找 · 2026-12-24

- 日常只需 `make setup`、`make config`、`make dev` 和 `make run`。CI 和本地使用相同的[检查与验收脚本](../../scripts/acceptance/README.md)。下方历次验收保留当时的命令和测试条件。
- 启动时自动拉起开发用的内置 PostgreSQL。发现旧库但没有原密码时会停止并提示恢复配置。应用存活检查仍用 `GET /api/health`，数据库就绪检查用 `GET /api/ready`。备份前先停写，按[环境选择对应命令](task-runtime-v2.md#做一份能恢复的备份)。外部库另做同一时点的数据库备份。
- 未配置模型时可以写草稿。新对话先上传附件，成功后再发起任务。未发送的文件选择只保留在当前页面。历史按置顶和最近发送时间排序，输入时筛选标题，回车后通过 `POST /api/conversations/search` 搜索本人可见的对话正文。没有另建索引，大规模历史的搜索耗时尚未测量。
- 加载工具后，Pydantic AI 可能在用户输入前插入系统说明。现在仍能识别原请求，在每次模型调用前重新核对偏好和授权。工具返回携带的文字不算新一轮用户请求。

**本地实测**　Mac mini 与 OrbStack Linux ARM64 上，在临时库完成停库重启、断库时就绪检查返回 503、备份还原到空库。独立 Compose 项目通过就绪检查、gVisor 编译探针和内置库备份。浏览器从无模型的草稿开始，配置本地模拟模型，刷新后返回聊天，首条消息附 CSV，按回复内容检索成功。真实沙盒中两份报告经三次进程中断后完成，偏好和文件按账号隔离。本轮未调用付费模型、推送代码或部署到 ECS。

**回归结果**　静态检查、前端构建和 OpenAPI 对照通过。后端 764 项、验收脚本离线检查 23 项、前端 563 项通过。恢复清单中的 21 份脚本分组通过，完整的 gVisor 沙盒与离线还原脚本通过。GitHub 托管 CI 未触发。

## 配置与模型适配 · 2026-12-24

在架构复查后补充了[运行配置说明](task-runtime-v2.md#配置说明)与[部署选库步骤](../../deploy/README.md#选择数据库)。管理员的模型列表接口新增厂商、搜索和运行配置摘要，新增 `PUT /api/settings/search`。前后端一起更新。数据库结构、已有模型文件和任务快照格式保持不变。

- 升级前用 `make config` 核对运行环境。默认读取 HTTP(S) 代理，回环直连。过去只设置搜索密钥的安装需要补齐搜索地址和模型。保存搜索配置后备份数据目录中的 `platform-search.json`。
- 在 Mac 的临时 PostgreSQL 上验证了账号初始化、管理员保存、服务重启和配置优先级。浏览器验证使用模拟凭证。生产 Compose 内置库完成实际登录，外部库只验证配置和应用解析。厂商请求和工具续答用模拟响应验证，未调用付费服务。

## v2.24 架构复查 · 2026-12-24

保留单个业务进程、PostgreSQL、DBOS、Pydantic AI 和独立沙盒执行进程。本轮没有改公开接口、数据库结构、模型配置文件格式或任务执行版本。

- [详情页](../../apps/web/src/features/observation/useConversationDetails.ts)用同一份会话首页确定顺序和显示执行轨迹。[回归测试](../../apps/web/src/features/observation/ConversationDetails.test.tsx)覆盖首屏、跨页和状态过期。首次打开原生根任务，目标在首页时历史请求从 2 次减到 1 次，跨页从 3 次减到 2 次。服务端每页仍逐个读取根任务，长对话的成本仍随轮数增长。
- [共享授权](../../apps/server/src/orchmesh/platform/sharing.py)统一判断哪些结果可领取、哪些文件可借用和转交。[文件存储](../../apps/server/src/orchmesh/platform/artifacts.py)负责原件校验和发布。[沙盒](../../apps/server/src/orchmesh/platform/sandboxes.py)管理草稿归档和写权校验，[回执事务](../../apps/server/src/orchmesh/platform/operations.py)决定何时提交。[回滚测试](../../apps/server/tests/test_task_workspace.py)验证保存回执失败后上版草稿仍有效，重放不会再执行命令。
- [MCP 配置编解码](../../apps/server/src/orchmesh/platform/mcp_config.py)从管理路由中移出。受理和远程工具可直接读取原有密文。[内置技能](../../apps/server/src/orchmesh/platform/builtin_skills.py)沿用技能发布逻辑，保护规则留在技能管理模块。消除了这两处直接相互导入。
- [模型配置与受理](../../apps/server/src/orchmesh/model_registry.py)使用事务级共享锁和排他锁。[服务验收](../../scripts/acceptance/runtime_recovery.py)锁住对话 A 后，对话 B 可以提交并完成。管理员修改模型必须等 A 受理提交，随后因模型在用收到 409。同一对话仍有行锁，请求编号仍按账号去重。

**受理耗时**　Mac mini 上使用 OrbStack Linux ARM64 和临时 PostgreSQL 16.10。每档并发交错对照 45 轮，使用不同账号和独立新对话。计时从调用受理方法到任务和 DBOS 入队事务提交，未启动队列消费端，不含模型、沙盒和 HTTP 时间。含预热共 1,222 个任务，任务编号与 DBOS 入队编号集合一致。

| 并发 | 原进程锁 p95 | 新事务锁 p95 |
| ---: | ---: | ---: |
| 1 | 7.02 ms | 7.24 ms |
| 4 | 25.58 ms | 14.06 ms |
| 8 | 49.43 ms | 34.67 ms |

**本地验证**　`make check` 和 `make test` 通过。后端全量 721 项通过，补充草稿回滚用例后工作区模块 32 项通过。验收脚本离线校验 23 项、前端 534 项通过。`test-platform-recovery` 全部 21 份脚本分三组通过，`make test-sandbox test-restore` 通过。未在 ECS 复测，未调用真实模型。

## v2.24 简化协作与文件读取 · 2026-12-24

智能体选择计算方法、判断工作是否相同、决定读取哪部分材料。框架负责授权、回执、原件完整性和委派时明确声明的交付规则。这次复用已有工具，未新增服务、表或依赖。

- [报告领取](../../apps/server/tests/test_child_delivery.py)默认返回短报告全文或长报告预览。“不要只看第 2 行”不会截断结果。需要精确位置时传入 `line`、`query`、`json_path` 或 `offset`。历史检索仍可根据行号推荐片段。
- [技能读取](../../apps/server/tests/test_assistant_skills.py)的第一页和后续页都只返回所选行。[技能编写能力](../../apps/server/tests/test_capability_loading.py)加载时提供简短的环境说明。内置包和修订校验保持不变。
- [协作委派](../../apps/server/tests/test_shared_tasks.py)中，上海仓和广州仓即使用同一标题也能分别开工。移除 `reviewed_task_ids`。相同且可复用的共享请求仍在根任务锁内去重。换个说法再发起委派会新建任务，助手可以先查分工再按编号加入。独立复核仍需另取证据。

本地通过 `make check` 和 `make test`，后端 720 项、验收脚本离线校验 23 项、前端 531 项。补充近义改写和关键词断言后，定向复跑 110 项通过。Mac mini 上分三组运行了 `test-platform-recovery` 的全部 21 份脚本，均通过。OrbStack Linux ARM64 的 `make test-sandbox test-restore` 通过，包括并行报告、工作区恢复和跨账号下载隔离。

未在本轮重新测量真实模型的行为。长报告可能需要多一次定位调用，近义改写也可能导致重复工作。后续可用 `live_delivery.py` 和 `live_reuse.py` 对照领取次数与实际派发次数。

## v2.24 工作区恢复 · 2026-12-24

已在本地实现[按操作保存工作文件](task-runtime-v2.md#v224-工作文件恢复)。沿用现有沙盒、操作回执和 DBOS 恢复流程。升级前先排空 v2.23 任务。新版尚未推送，ECS 重启记录针对 v2.23。

- Mac mini 和 OrbStack Linux ARM64 上通过 `make check`、`make test`、`make test-sandbox`、`make test-restore`。后端 719 项、验收脚本离线校验 23 项、前端 531 项通过。平台恢复脚本中途因终端退出而中断，前 12 项已通过，剩余 9 项分批重跑通过。
- [回归场景](../../scripts/acceptance/sandbox_recovery.py)在脚本模型收到追加回执后终止任务容器。替换实例读回同一行，封存文件逐字节一致。另用临时脚本同时中断应用和沙盒，写入、编辑及退出码为 7 的追加操作均未重复。后续命令写到一半超时的独立测试中，知悉后仍能读到上次已确认的文件，未混入半成品。
- 单个 64 MiB 测试文件的归档、传输、验证与落盘从 13.67 秒降至 1.88 秒。仅将分块从 384 KiB 调到 6 MiB，前后各测一次。大工作区仍需全量保存。本轮未复测真实模型或 ECS 整机重启。

## v2.23 后续任务

第 1～7 项完成后的生产验收和协作优化单独跟踪，见[生产验收任务与结果](production-acceptance-20261223.md)。其中明确区分开发机、原生 AMD64、真实模型和脚本模型的证据。下文的 v2.23 结果保留本轮重构结束时的状态。

## 本轮执行顺序

[初评](../research/sandbox-deployment-20261223.md)和[普通 ECS 调研](../research/sandbox-runtime-options-20261223.md)记录了切换前的取舍。考虑到目标实例没有 KVM，本轮选用 gVisor systrap，将第 5 项续作插在第 7、6 项之前。目标为单机、单业务进程、每任务按需启动一个 gVisor 沙盒。保留现有授权、等待、封存、紧急撤权与恢复语义。禁止降级到普通容器或宿主 Shell。

1. [x] **5a 环境验证**　在 Mac 的 OrbStack 上实测 runsc、只读授权、读写工作区、断网与资源上限。修复跨平台下载。
2. [x] **5b 替换执行端**　由受控执行进程持有 Docker 权限。固定镜像、运行时和挂载策略，核对实例身份和退出，保留依赖域名白名单。
3. [x] **5c 集成验收**　实测文件交付、等待、重启、异常回收、撤权、网络和还原。同步安装、升级、回退与 CI。
4. [x] **第 7 项**　统一结果领取和执行授权规则，测试立即与延迟领取、撤权和恢复。
5. [x] **第 6 项**　实测订阅开销与更新延迟，按证据优化和复测。
6. [x] **收尾**　全量检查、确定性测试、故障恢复和浏览器验收。分列 ARM64、AMD64 及外部模型结果。

## v2.23 验收结果

| 验证范围 | 实测结果 |
| --- | --- |
| macOS ARM64 | `make check`、生产构建、711 项 pytest、78 个文件共 531 项 Vitest 通过。下载改为使用鉴权时已打开的文件，覆盖路径替换、Range、HEAD、断连与取消 |
| OrbStack Linux ARM64 | 非 root、无外网运行 711 项 pytest 通过。两端均有一条 FastAPI 引用 OpenTelemetry 的弃用警告。全量后调整了沙盒临时挂载的执行选项，复跑 94 项相关测试、真实 gVisor 与容器化编译验收 |
| 临时 PostgreSQL 16.10、DBOS | `make test-platform-recovery` 全部 21 份脚本通过。覆盖迁移、重启、事务回滚、授权、等待、协作和外部效果回执 |
| Docker + runsc 20261221.0 | `make test-sandbox test-restore` 通过。覆盖缺失镜像、只读输入、运行中新增授权、工作区继承、等待释放、进程强停后接管、未知写入不重发、回收事务回滚、紧急撤权和离线还原 |
| 网络和独立部署 | `make test-sandbox-network` 实测仅 PyPI 和仅 npm 的两种策略。Mac 默认 DNS 返回非公网地址，验收时临时使用可信 DNS JSON 解析器。独立 [Compose](../../deploy/README.md) 中业务容器无 Docker socket，重建服务后仍可登录、接回原工作区并确认最终删除 |
| 观察页面 | Ego Lite 对比基线与新版，测试断网、恢复、另一客户端回答、状态更新。另见[查询和交互实测](observation-benchmark.md) |

**部署前仍需按目标环境验收。** [安装脚本](gvisor-install.md)的 x86_64 和 aarch64 归档已校验，CI 已配置 Linux 安装和真实沙盒验收。本轮未触发 GitHub CI，未在公司 ECS、原生 Linux AMD64 或 Intel Mac 上运行，未重启物理主机。模型依赖使用本地脚本，未调用付费模型。重启业务服务可保留同一容器，主机或 Docker 引擎停止后仅已封存的文件有恢复保证。没有对外发布或在目标机升级。

### 容量与兼容性

在隔离测试机准备镜像后运行 `uv run --directory apps/server --locked python ../../scripts/acceptance/sandbox_capacity.py`。该[脚本](../../scripts/acceptance/sandbox_capacity.py)复用真实执行端，每批新建执行进程，测到所有沙盒首次命令完成，并验证各自独立的标记。每个沙盒用 Python 启动 Node、编译并执行 C++、写入 1,000 个小文件、打包校验 ZIP，工作区占用 4,136 KiB。并行探测独立测试服务的 `GET /api/me` 和数据库 `SELECT 1`。

| 并发 | 启动至首条命令完成 | 整批回收 | 每个沙盒内存采样 | Docker PIDs 采样 | API 中位 / 最大 ms | SQL 中位 / 最大 ms |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 0.77 s | 0.31 s | 25.15 MiB | 43 | 2.72 / 18.93 | 0.32 / 0.63 |
| 2 | 0.89 s | 0.32 s | 18.41～24.03 MiB | 42～43 | 3.43 / 9.15 | 0.35 / 1.23 |
| 4 | 1.05 s | 0.39 s | 18.05～25.29 MiB | 42～43 | 3.18 / 5.56 | 0.34 / 6.85 |

OrbStack 分配 4 核、约 5.85 GiB。每批各测一次，API 与 SQL 各采集 21、31、37 组。这里的内存和进程数取自 `docker stats --no-stream`，不能据此推算峰值或生产并发上限。测试特意设为每沙盒 512 MiB，四并发时让其中一个申请 544 MiB。Docker 确认该实例因超限退出，另一沙盒的文件、API 和数据库仍可用。生产默认限制为每个沙盒 1 GiB，需要在实际机器测峰值并留足服务余量。

## 换环境先核对代码

换机前先确认目标分支包含 v2.24。基线 `80ca0ab` 仍使用 v2.22，聊天同步对应 `4092134`，上一轮沙盒重构、紧急撤权和工作区盘点对应 `884a37a`。模型配置和密钥由每台机器单独管理。

```bash
git clone --branch research https://github.com/ABClize/OrchMesh.git
cd OrchMesh
git status --short --branch
git log -1 --oneline
git merge-base --is-ancestor 884a37a HEAD && echo '已包含 v2.22 沙盒重构'
grep '^VERSION =' apps/server/src/orchmesh/platform/dispatch.py
```

已有检出时先用 `git status` 检查本地修改。工作区干净后运行 `git fetch origin`、`git switch research`、`git pull --ff-only origin research`。应核实[执行版本](../../apps/server/src/orchmesh/platform/dispatch.py)为 `orchmesh-v2.24`。

新环境使用独立的开发配置和临时数据。Git 不包含本地密钥、数据库、沙盒镜像和 `.data/`。开发安装见 [README](../../README.md#-快速开始)。接已有部署时先读[升级与回退手册](task-runtime-v2.md#从旧版切换)。升级先在旧版排空任务、沙盒和工作流，停服备份后按[安装说明](gvisor-install.md)配置 runsc 并重建镜像。此轮无新增业务表迁移。

## macOS 兼容性评估（v2.22 历史基线）

以下为切换前的实验记录，复现命令只适用于 `80ca0ab`。原建议保留 BoxLite 和 Harness Workspace，现已改用上面的方案。 2026-12-23 在 Mac mini（Mac18,5，Apple M6，macOS 27.3，arm64，`kern.hv_support=1`）评估 `research@80ca0ab`。使用 Node 24.24.0、npm 12.2.0、uv 0.14.0、Python 3.12.16、BoxLite 0.10.8、Harness 0.83.0。OrbStack（Linux ARM64）只承担镜像构建、临时 PostgreSQL 16.10 和 Linux 对照测试。应用和 BoxLite 运行在 macOS 上。

| 范围 | 原代码实测 |
| --- | --- |
| 前端通过 | 生产构建、531 项 Vitest、Vite 首页及代理到已登录的 `/api/me` 通过。未做浏览器交互验收 |
| 后端部分通过 | `make check` 通过。pytest 654 项通过，12 项失败。临时 PostgreSQL、真实 DBOS 和脚本模型跑通纯聊天、只读 Skill、等待恢复和服务重启，聊天与只读 Skill 均未创建 VM。未调用付费模型 |
| 文件下载受阻 | 列目录正常。普通和 Range 请求均发出响应头后断开，正文 0 字节。9 项失败源于 [workspace.py](../../apps/server/src/orchmesh/workspace.py) 重新打开 `/proc/self/fd/<fd>`，也影响上传文件与交付物下载 |
| 工作区受阻 | 项目 OCI 为 `linux/arm64`。单独使用 SDK 完成启动、执行、停止和非强制删除。用 [Boxes.options](../../apps/server/src/orchmesh/platform/boxes.py) 和 Harness 单独测试，来宾为 aarch64，UID/GID 为 501/20，工作区可写，授权目录写入返回 EROFS，外连返回 ENETUNREACH。应用入口因缺少 `/dev/kvm` 返回 `SANDBOX_HOST` |
| VM 恢复受阻 | 另 3 项失败来自 `process_identity` 读取 Linux procfs。实测 VM 进程存活时，`still_running` 会将 procfs 缺失误判为已退出。现有主机检查阻止了这条路径，不能只放开启动限制 |

**强停实验。** 用独立 BoxLite home、`detach=False` 和 `auto_delete=0` 写入标记并同步后，强停测试 Worker。在 0.1 秒和 1 秒时重开同一实例，旧进程仍在，Harness 初始化报 `execution_exists`。直接调用 SDK 执行读取也复现。另两次根据原进程身份等到退出（2.16 秒、2.12 秒），重开同一磁盘均读回标记。耗时仅供观察，不能按固定延时认定退出。

**适配建议与临时实验。** 下列结果来自仓库外的临时副本，当时未合入仓库。

1. 下载沿用 [open_confined](../../apps/server/src/orchmesh/workspace_access.py)，从已打开的描述符读取并关闭按路径发送的优化。实验复用了 Starlette 1.10.0 的私有 `_open_file`，升级时需复验。越权、链接和路径替换测试通过，另测了单段、多段、越界 Range、HEAD、模拟断连和取消，均释放了描述符。
2. 沙盒保留 Linux 非 root 和 KVM 检查。Mac 侧检查非 root、ARM64 和硬件虚拟化，结合 [BoxLite 生命周期](https://docs.boxlite.ai/manage-sandbox/lifecycle) 的状态、PID、名称和 ID 查询，用 `proc_pidinfo(PROC_PIDTBSDINFO)` 的启动时间和 `kern.bootsessionuuid` 区分进程。查询出错或旧实例仍在时保留名额，避免引入第二个写者。PID 复用和启动标识变化仅做模拟，未重启 Mac。

**对照结果。** Mac 原代码失败的 12 项在 OrbStack Linux ARM64 原代码上全部通过。Mac 使用临时适配，Linux 仅替换下载响应。两边各通过 64 项定向测试，含上述 12 项和工作区、沙盒边界、紧急撤权相关用例。Linux 未实测 KVM。

Mac 临时副本用真实 VM、PostgreSQL 和脚本模型跑通 [sandbox_delivery.py](../../scripts/acceptance/sandbox_delivery.py)、[sandbox_recovery.py](../../scripts/acceptance/sandbox_recovery.py) 和 [restore.py](../../scripts/acceptance/restore.py)。已验证单名额复用、紧急撤权保留上次工作区、Worker 接管后只追加一次、命令中断后不自动重试、VM 删除后释放事务回滚时复用已封存的检查点，以及离线还原后在新 VM 继续。服务重启耗时可能覆盖旧进程的退出窗口，仍需单独测试快速接管。

**复现原代码。** 在独立检出中分步运行，避免 `make setup` 写入开发配置或启动常驻数据库。验收脚本自行创建并清理临时 PostgreSQL。预计 pytest 出现上述失败，最后一条命令返回 `SANDBOX_HOST`。

[BoxLite 官方安装说明](https://docs.boxlite.ai/getting-started/installation)列出 Apple Silicon 上的 Hypervisor.framework，Intel Mac 不在官方支持范围。项目锁定的 [BoxLite 0.10.8](https://pypi.org/project/boxlite/0.10.8/#files) 在 [uv.lock](../../apps/server/uv.lock) 中为 Python 3.12 提供的 Mac 包标记为 `macosx_14_0_arm64`。按锁定包选择 macOS 14 或更新版本及原生 ARM64 Python 3.12。

```bash
sw_vers -productVersion
uname -m
sysctl -n kern.hv_support
node --version
uv sync --directory apps/server --locked --python 3.12
uv run --directory apps/server --locked python -c 'import platform, boxlite; print(platform.machine())'
npm --prefix apps/web ci
npm --prefix tools/skill-import ci --ignore-scripts
npm --prefix apps/web run build
docker context show
docker info --format '{{.OSType}}/{{.Architecture}}'
export ORCHMESH_DATA_DIR="$(mktemp -d)"
make check
npm --prefix apps/web test
uv run --directory apps/server --locked pytest -q --tb=short
uv run --directory apps/server --locked python ../../scripts/acceptance/capabilities.py
uv run --directory apps/server --locked python ../../scripts/acceptance/runtime_recovery.py
uv run --directory apps/server --locked orchmesh build-image
uv run --directory apps/server --locked python -c 'from orchmesh.config import Settings; from orchmesh.platform.boxes import policy; print(policy(Settings()))'
```

**正式实现**　[下载](../../apps/server/src/orchmesh/workspace.py)取消按路径重开，升级 Starlette 时需复测私有 `_open_file` 接口。沙盒接管改用引擎 ID、完整容器 ID 和启动时间，核验策略与授权并禁止隐式重启。无需分别实现 Mac 和 Linux 的宿主 PID 查询。升级 Harness 时复测 [AttachedBackend](../../apps/server/src/orchmesh/platform/engine.py) 的启动行为。

## 已经完成

| 项目 | 已落地的行为 |
| --- | --- |
| 1．任务与运行时职责 | 平台管理 Task 归属、授权和结算。DBOS 负责调度、等待和重放。Pydantic AI 负责 Agent 循环与工具执行 |
| 2．多智能体协作 | 移除 `work_key`，按任务 ID 发现、委派、加入、等待、领取。普通停止沿创建树传播，共享与等待各自校验 |
| 3．Harness 与助手能力 | 会话和分支、提问与审批恢复、工具按需加载、上下文召回、原件和结构化交付。创建助手、试运行、版本发布与个人资源授权已接通 |
| 4．聊天状态同步 | 去掉 Pi 转换层，assistant-ui 使用服务端归属的消息。刷新、断线重连和跨窗口回答已验证 |
| 5．沙盒与工作区 | 自托管 gVisor + Harness Workspace。每个 Task 最多一个活动沙盒，按需启动，等待前封存退出。接管复核挂载和身份，退出证据不足时保留名额。支持并行回收、紧急撤权和离线只读盘点 |

正常撤权在后续访问时复核权限。显式紧急撤权还会请求停止受影响的整组任务，包括借用关联文件的活动分支。收到停止回执只代表请求已受理。已发送的外部请求无法撤回，未知结果不可自动重发。细节见[执行架构](../architecture/agent-platform-v2.md)和[沙盒回收手册](task-runtime-v2.md#紧急撤权与沙盒回收)。

## 运行时收尾

### 第 7 项　统一业务规则与接口错误

- [x] [对照测试](../../apps/server/tests/test_shared_tasks.py)覆盖成功、未加入、授权中途撤销、目标已停止、事务回滚、重启后继续。核对不重复领取、不越权、不泄露私有任务的存在。
- [x] [collect_result](../../apps/server/src/orchmesh/platform/coordination.py)使用业务错误 `ResultUnavailable`。立即领取与恢复都返回相同的 `TASK_UNAVAILABLE` 和下一步提示，不再让业务代码分别解释 HTTP 404。
- [x] [Task.frozen_grants 与 Artifact.grant](../../apps/server/src/orchmesh/storage.py)统一冻结授权和交付物身份。受理、转交、工作区准备及分支恢复复用相同字段，按调用方单独校验权限，保留原事务边界。

### 第 6 项　量化实时同步的查询开销

- [x] 比较空闲、运行、等待答复和重连时的订阅量、SQL 调用与浏览器延迟。12 条订阅运行时从 165.6 降至 99.6 SQL/s，待答从 205.1 降至 122.6 SQL/s，集中重连从每批 281 降至 147 次。
- [x] [观察服务](../../apps/server/src/orchmesh/platform/observation.py)合并重复查询，详情和事件页共用一致性快照。保留每秒轮询，重新核实账号和当前角色。复测重连、历史去重、撤权及跨窗口答题，详见[测量报告](observation-benchmark.md)。

## 上次验证（v2.22）

以下为[旧版验收记录](task-runtime-v2.md#v222-故障验收)。

- `make check`、前端生产构建、前端 531 项和分组执行的后端 666 项测试通过。归档入口最后一次合并后复跑了 75 项相关后端测试。
- `make test-platform-recovery` 覆盖 21 个脚本。真实 PostgreSQL 与 DBOS 验证了故障接管、并发取消和等待恢复。停止子流程命名调整后单独复验运行诊断。
- `make test-sandbox`、`make test-restore`、`make test-sandbox-network` 在本机 KVM 环境通过。归档入口调整后复跑了沙盒故障、交付与还原脚本。无 KVM 的环境可先做第 6、7 项，记录跳过的 VM 验收。
- 浏览器验证过管理员紧急停用 Skill、旧 VM 退出和下一任务恢复原文件。该场景使用脚本模型。真实模型的[协作对照](live-reuse-20261222.md)另有记录，任务发现偏晚、独立复核误用旧结果等效果优化已暂缓。

继续保持单机范围。内置知识库、专用计算引擎和新的调度系统都不在本轮计划内。
