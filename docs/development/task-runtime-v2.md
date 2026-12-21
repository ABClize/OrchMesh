# V2 运行、升级与验收

2026-12-21 · 适用于 `orchmesh-v2.6` · [执行架构](../architecture/agent-platform-v2.md) · [安装入口](../../README.md) · [环境变量](../../.env.example)

**范围**　单台 Linux 主机，一个 FastAPI 服务进程，PostgreSQL 保存业务、DBOS 与 Harness 数据，本机目录保存密钥、文件和虚拟机状态。代码推送不会迁移已有服务。启动 `make dev` 或 `make run` 会先运行 `alembic upgrade head`。

## 新环境

1. 按 [README](../../README.md) 安装。使用非 root 服务账号，确认 `test -r /dev/kvm && test -w /dev/kvm`。还需要 Linux 用户命名空间和可用的 BoxLite 宿主保护。云开发机没有 KVM 时允许看代码、跑纯对话和数据库验收，工作区执行会报不可用。
2. `make setup` 安装依赖、准备数据库、构建本机 OCI 镜像。若已有 `ORCHMESH_DATABASE_URL`，使用 `postgresql+psycopg://...`，不会启动项目 Compose 数据库。应用账号要能创建表和 DBOS 所需的 schema。无论方式如何，业务数据与 DBOS 都用同一数据库。SQLite 只用于独立测试与旧数据读取。
3. 镜像构建需要支持 [OCI 导出](https://docs.docker.com/build/exporters/oci-docker/)的 Buildx。当前 builder 不支持时，可用 `docker buildx create --driver docker-container --name orchmesh-oci` 创建专用 builder，之后用 `BUILDX_BUILDER=orchmesh-oci make setup`。只升级镜像时执行 `uv run --directory apps/server --locked orchmesh build-image`。已有活动任务时保持原镜像和沙盒策略。
4. 首次配置管理员、模型后启动 `make run`。管理员已有账号不会被引导设置覆盖。后台保存的模型目录优先于环境配置。先发纯文字，再上传文件要求生成一个可下载结果，下一条消息让助手在原文件上修改。只有需要工作区的步骤才应该分配虚拟机。

### 容量与网络

| 配置项（均以 `ORCHMESH_` 开头） | 默认 | 说明 |
| --- | --- | --- |
| `MAX_ACTIVE_RUNS` | 4 | 同时执行的模型轮次。等待提问和依赖不占用 |
| `MAX_TASKS_PER_ROOT` | 32 | 一次协作包含主任务在内的工作总数。复用不重复计数 |
| `TASK_REQUEST_LIMIT` | 50 | 每 Task 的模型请求预算，恢复提问继续累计 |
| `RUN_TIMEOUT` / `QUESTION_TIMEOUT` | 1,800 秒 / 86,400 秒 | 一轮 Agent 运行和一次提问的期限。任务可以跨多轮 |
| `MAX_ACTIVE_SANDBOXES` | 4 | 已申请、运行中和待确认退出的 VM 总数。等待名额 15 秒仍无空位时工具返回 `SANDBOX_BUSY` |
| `SANDBOX_MEMORY_MIB` / `SANDBOX_CHECKPOINT_MIB` | 1,024 / 64 | 每台 VM 的内存、每次保存普通工作文件的总量。最多 10,000 个条目。把大型临时依赖装在 `/tmp`，需要续用的脚本写入 `/workspace` |
| `SANDBOX_DEPENDENCY_HOSTS` | `[]` | 虚拟机默认断网。示例 `["pypi.org","files.pythonhosted.org"]`。显式域名放行会引入 DNS 和站点访问，不保证阻断所有数据外发 |
| `MCP_TRUSTED_ORIGINS` | `[]` | 私有 MCP 服务的精确来源，例如 `["http://127.0.0.1:8765"]`。该来源向整个平台用户开放直接连接，服务本身还需鉴权 |

网页读取和 MCP 从平台端发起，独立于 VM。普通 `web_fetch` 用 Pydantic AI 的受限下载。若本地网络返回代理合成 IP，可选择配置 `ORCHMESH_PUBLIC_DNS_URL` 指向可信的 HTTPS DNS JSON 服务。此选项会把域名发送给该解析器，并允许网页读取使用已设置的 HTTP 代理。不能靠放行任意内网地址解决解析失败。`web_search` 需要单独的 `ORCHMESH_SEARCH_API_KEY`。MCP 修改 URL 后须重新填写认证，保存同一配置不影响正在运行的授权。

## 从旧版切换

**先停新请求，排空任务，再停止旧应用。** 在维护窗口用旧代码完成待答、取消和清理。保持 PostgreSQL 运行。V1 的检查语句如下，结果应为空。

```sql
SELECT status, count(*) FROM task
WHERE status NOT IN ('completed', 'failed', 'stopped', 'waiting_message')
GROUP BY status;
```

检查旧任务的工作区是否已回收，确认旧 Worker 已停止。迁移会锁定旧表，若仍有活跃状态直接失败。不得把旧任务强制改为成功来绕过检查。V2 后续升级需要额外确认以下结果为空，尤其在要更换工作流步骤、序列化格式、镜像或应用版本时。

```sql
SELECT id FROM task WHERE outcome IS NULL;
SELECT task_id, generation FROM sandbox_binding WHERE released_at IS NULL;
SELECT name, status, count(*) FROM dbos.workflow_status
WHERE status IN ('ENQUEUED', 'PENDING', 'SUSPENDED', 'DELAYED')
GROUP BY name, status;
```

### 做一份能恢复的备份

下例用于默认 Compose 配置，服务已经停止，操作位置是仓库根目录。使用受保护的仓库外目录。命令不修改原数据库。

```bash
set -eu
umask 077
backup="$(mktemp -d "$HOME/orchmesh-backup.XXXXXXXX")"
git rev-parse HEAD > "$backup/revision"
docker compose exec -T db pg_dump -U orchmesh -Fc orchmesh > "$backup/platform.dump"
docker compose exec -T db pg_restore --list < "$backup/platform.dump" > "$backup/contents"
tar --exclude=.data/postgres -cpf "$backup/local.tar" .env .data
tar -tf "$backup/local.tar" > "$backup/files"
(cd "$backup" && sha256sum platform.dump local.tar > SHA256SUMS)
printf '%s\n' "$backup"
```

- [`pg_dump`](https://www.postgresql.org/docs/16/app-pgdump.html) 导出整个数据库，包含业务表、DBOS、Harness 记录和 Alembic 版本。不要仅导出 `public`。数据库角色、实例配置和外部密钥管理另行备份。避免直接复制在线 PostgreSQL 数据目录。
- 保留 `.env`、`.data/jwt-secret`、模型和提示词配置、用户目录、`inputs`、`artifacts`、`checkpoints`、镜像及原有历史文件。MCP 需要原密钥才能解密。自定义数据或镜像路径时单独备份原路径和权限。多处文件记录为绝对路径，恢复到相同挂载位置和服务账号。备份包含敏感信息，隔离保存，禁止提交 Git。
- 部分宿主目录可能需要按运维权限单独归档。出现读取失败先处理备份，不要继续迁移。校验摘要并将备份实际还原到一套空数据库验证。只查看归档清单不足以证明能恢复。

### 切换与回退

1. 记录**实际运行的 Git 修订**和配置，保留旧环境。历史调研基线为 [2c05332](https://github.com/ABClize/OrchMesh/tree/2c05332)。切换到已验证的 `research` 修订，核对数据目录和数据库名，执行 `make setup` 和 `make run`。先限制新用户流量。
2. 检查迁移后的 `task_v1_archive`，抽查只读对话与原文件下载。V1 的 `completed / failed / stopped / waiting_message` 分别映射成 `succeeded / failed / cancelled / expired` 并保留旧状态。旧记录没有新会话的工具配对和虚机状态。创建分支可以查看原历史并接着用授权文件。无需再次导入旧 PostgreSQL 数据。`tools/legacy-import` 只服务于更早的 SQLite 与 DSH 日志。
3. 检查管理员自定义提示词中遗留的 `bash`、`request_execution` 和旧 MCP 加载器名称。新任务使用 `run_command` 和 `search_tools`，首次使用自动准备环境。模型、MCP 与普通任务均通过后再恢复流量。
4. 回退时先停写和停进程，保留异常现场。恢复到与备份相配的**空数据库**和独立干净的原路径，使用原修订、原密钥、原文件与原配置。例中 `orchmesh_restore` 为事先准备好的空测试库。不要在现有业务库执行清空命令。

```bash
(cd "$backup" && sha256sum -c SHA256SUMS)
docker compose exec -T db pg_restore -U orchmesh --single-transaction \
  --no-owner -d orchmesh_restore < "$backup/platform.dump"
```

只恢复可信来源的备份。[`pg_restore`](https://www.postgresql.org/docs/16/app-pgrestore.html) 还原后分别检查用户、历史和文件，再让原代码指向恢复库。没有自动降级脚本。回退会丢失备份之后的数据库写入，不能撤销已发到外部的操作。若切换后已放开流量，先核对新增数据和效果回执。

**区分 DBOS 库升级与工作流协议升级。** DBOS 3.3.0 → 3.9.0 的实验沿用相同工作流代码和应用版本，验证已保存步骤和等待可接管。V1 → V2 更换了 Agent 和业务工作流，必须离线排空。

本次执行版本为 [`orchmesh-v2.6`](../../apps/server/src/orchmesh/platform/dispatch.py)，继续使用 `orchmesh-tasks-v2` 队列。v2.6 调整了能力加载步骤、历史输入和 MCP 授权快照。从 v2.5 或更早版本切换时，先用旧服务把上面三项 V2 检查排空，再停止旧服务并切换。无需重建业务表。不要更改存量工作流的版本号来强制重放。

**按需 MCP 连接需要先测试一次。** 升级后若旧记录只有工具名和简介，连接页会提示“测试连接”。由连接所有者点击，成功后新任务才能使用这份工具目录。新建连接、更改配置或远端工具定义变化后也要重新测试。旧任务不会自动换用新修订。全量模式的连接沿用原有流程。管理员已保存的提示词会继续生效，如需启用新版默认文案，请先核对自定义内容。

## 默认助手按需加载验收

2026-12-21，使用重构前工作区的 v2.5 副本与 v2.6 对照。两组均使用临时 PostgreSQL、真实应用进程、DBOS、Harness 和本地 OpenAI Chat Completions 模型替身。测试不使用已有账号、工作文件和外部模型密钥。

`make check` 与 `make test` 通过，包括生产构建、API 契约、后端 334 项和前端 450 项测试。本轮改动的 9 个服务验收脚本也单独通过 Pyright。仍有上游遥测弃用和前端分包大小提示。

[服务脚本](../../scripts/acceptance/capabilities.py)已加入 `make test-platform-recovery`。单独测试当前实现可执行以下命令。可选的 `--baseline` 接受包含 v2.5 源码的仓库根路径。省略 `--tokens` 时只需检查请求、字节和行为。

```sh
uv run --directory apps/server --locked python ../../scripts/acceptance/capabilities.py --tokens
```

| 场景 | v2.5 估算输入 token | v2.6 估算输入 token | 模型请求次数 | 紧凑 JSON 总字节 |
| --- | ---: | ---: | ---: | ---: |
| 空目录问好 | 3,826 | 1,423 | 1 → 1 | 16,576 → 6,180 |
| 100 个已发布智能体时问好 | 12,668 | 1,423 | 1 → 1 | 40,471 → 6,180 |
| 自然语言创建，提问后重启数据库和应用，回答后存稿 | 54,065 | 11,843 | 4 → 4 | 174,805 → 49,809 |
| 同一对话的下一个任务“谢谢” | 13,940 | 1,742 | 1 → 1 | 45,336 → 7,460 |
| 明确选择 `/agent-creator` 后存稿 | 40,217 | 6,743 | 3 → 2 | 129,807 → 28,236 |

每个任务累计各次 HTTP 请求里的 `messages` 和 `tools`，以 `o200k_base` 估算紧凑 JSON。随机草稿 ID 会造成少量偏差。问候首轮工具从 22 个降到 6 个，工具定义从 12,687 降至 3,788 字节。旧版的系统提示在空目录下为 3,712 字节，发布 100 个智能体后增至 26,007 字节。新版两种情况下均为 2,215 字节，问候消息和工具逐项相同。

- **授权与发现**　加载创建组后有 11 项工具，仍不能保存 Skill 草稿。未加载时直接猜存稿函数不会新增草稿。无协作和执行授权的助手看不到对应的加载入口。精确名称查询只返回 1 项，空查询返回 5 项及下一页位置。提示词面板记录的末次工具集合与 HTTP 请求一致。
- **恢复与预算**　同一任务恢复保留指引、工具及已保存步骤。下一任务保留草稿回执，收起上一任务的工具和指引。[框架测试](../../apps/server/tests/test_capability_loading.py)覆盖预开、同名私稿、本地与原生搜索记录隔离，以及工具展开后才超限时在发送前停止。[历史基准](../../scripts/acceptance/history_cost.py)覆盖 52 项任务、104 条消息。
- **外部连接**　[HTTP 与 SSE 服务验收](../../scripts/acceptance/mcp_recovery.py)检查按需搜索期间不列举远端工具，实际调用前在同一连接核查一次。模拟进程在外部操作后退出，恢复保留已发现工具，未知结果不重发。后续普通聊天没有远端列举。每个按需目录最多 256 项、1 MiB，单项最多 32 KiB，描述最多 4,000 个字符。超限的探测不会保存残缺目录。
- **工作区与客户端**　[沙盒验收](../../scripts/acceptance/sandbox_recovery.py)用本机 KVM 验证查阅 Skill 不开机、文件工具共用工作区、脚本校验和修复后存稿。前端用 jsdom 测试内置 Skill 选择、私稿区分及旧标签解析。普通技能菜单在临时 PostgreSQL 的 100 个可见项、2 个隐藏项下只需 2 条元数据查询。
- **评估范围**　脚本决定模型采取的动作，能验证真实请求与执行结果。自然语言任务可能要增加一次加载和一次查目录的往返。真实模型的自主选组成功率、时延、缓存命中、计费和浏览器交互需要独立验收。其他供应商的原生搜索也可能发送带延迟标记的定义。

## 2026-12-21 工具体系验收

本轮使用临时 PostgreSQL、真实 DBOS、脚本模型、本地 MCP 服务和 Linux KVM。没有使用现有业务库、付费模型或浏览器。工具分组与权限规则见[执行架构](../architecture/agent-platform-v2.md#工具怎样注册和执行)。

| 入口 | 验证内容 |
| --- | --- |
| `make check`、`make test` | 类型、格式、接口契约和生产构建通过，后端 319 项、前端 440 项通过。保留上游遥测接口弃用和前端分包大小提示。包含作者与偏好撤权、草稿局部更新、授权工具集切换、错误投影及无效路径在启动 VM 前被拒 |
| [toolsets.py](../../scripts/acceptance/toolsets.py)，已加入 `make test-platform-recovery` | 对不存在的草稿编辑失败，随后读取空目录。在下一次模型响应前增加草稿并中断应用。接管后复用已记录的失败与原读取结果，新调用能看到新增草稿并局部更新。无作者权限的试运行无法猜名写入 |
| 同一服务验收中的参数纠错 | 未声明字段、字符串页长、布尔值和浮点页长均被拒，修正后成功。工具反馈、公开对话、任务历史和提示词面板均未回显测试标记。失败和成功标记准确 |
| `make test-platform-recovery` | PostgreSQL 与应用同时重启两次，协作等待与提问正常恢复，原有事件前缀保持不变。另覆盖取消传播、超时、提交回滚、MCP 搜索、回执复用和未知结果阻止重发 |
| [MCP 集成测试](../../apps/server/tests/test_mcp_runtime.py) | Streamable HTTP 和 SSE，立即与按需两种加载模式。非法参数没有发出请求，重复的合法调用在远端只执行一次 |
| `make test-sandbox test-restore` | 真实 BoxLite 工作区、命令与文件、Skill 草稿、只读交付、进程退出、跨任务继承和离线还原 |
| `make benchmark-history` | 52 次连续请求共 104 条消息，最后一次输入保留全部提问，轮次恢复记录仍满足脚本的大小限制 |

可单独运行 `uv run --directory apps/server --locked python ../../scripts/acceptance/toolsets.py` 复测工具调用、纠错与恢复。依赖 Docker 提供独立的 PostgreSQL，无需模型密钥。

## 2026-12-21 运行时重构验收

使用独立的 PostgreSQL 16、DBOS 3.9.0、本地模型替身和临时数据目录。沙盒测试在 Linux KVM 上跑真实 BoxLite 虚拟机。本轮未使用付费模型、浏览器或现有业务库。

| 验收入口 | 已验证的行为 |
| --- | --- |
| `make check`、`make test` 与最后一次全量 pytest | 类型、格式、构建和 API 契约通过。后端 310 项、前端 440 项通过。覆盖启动目录冲突、工具尚在清理、重复执行和名额释放。仍有上游遥测接口弃用和前端构建分包大小提示 |
| [runtime_recovery.py](../../scripts/acceptance/runtime_recovery.py)，已纳入 `make test-platform-recovery` | 启动中途失败可重新启动。进程内第二个应用被拒后，原应用仍能接收任务。正常关机再启动后，事件循环线程池可用，原问题可继续回答。未完成的模型请求在接管后重新请求一次，迟到回复没有发布 |
| `make test-platform-recovery` | 同批两问只答一问就中断应用和数据库。重启后仅剩未答题，重复提交相同答案成功，冲突答案被拒。连续 7 次暂停、8 份答案完整继承到下一项任务。另覆盖协作、取消、事务回滚、模型超时、MCP 和 PostgreSQL 故障接管 |
| `make benchmark-history` | 同一组 52 个短问题、104 条消息，最后一次请求保留了全部提问。与重构前的版本对比如下 |
| `make test-sandbox` 与 `make test-restore` | 同进程重新打开原盘并创建新虚拟机，进程接管不重复追加，停止先确认进程退出。提问后重启、仅用文字回答，下一任务仍能读取先前文件。离线还原后可继续使用账号、授权和工作区 |

[同一基准脚本](../../scripts/acceptance/history_cost.py)分别使用两套空库运行。下表按 PostgreSQL 的 `length(output)` 统计两类步骤的序列化文本字符数。

| 执行版本 | `read_turn` 合计 | `DBOS.getResult` 合计 | 两类输出合计 |
| --- | ---: | ---: | ---: |
| [v2.3](https://github.com/ABClize/OrchMesh/tree/b1f4b5f2c13c865261e9ebaed457e81fde42eecf) | 1,353,400 | 401,388 | 1,754,788 |
| v2.4 | 825,124 | 222,776 | 1,047,900 |

两类输出合计减少 **40.3%**。单独统计 DBOS 表、索引和 TOAST，本次从 4,210,688 降至 3,391,488 字节。两项指标只描述这组输入的存储开销，不能据此推算模型费用或延迟。

**运行约束**　一个进程只运行一个应用。BoxLite 默认实例首次启用后绑定其数据目录。切换目录时需要新进程，旧进程会在启动阶段拒绝新目录。关闭应用时逐台停机并保留待接管磁盘，任务结束时再按原有退出证明和清理规则回收。没有完整持久化响应的模型请求可能再次产生费用。

仅数据库重启时，本次从提交答案到任务完成用了 59.64 秒，符合下文记录的监听重连情况。主动取消时，DBOS 可能打印 `DBOSAwaitedWorkflowCancelledError`。验收会检查用户看到的最终状态、原虚拟机进程和占用名额，保证取消已完成。

## 2026-12-20 本机验收

以下记录来自 Linux x86_64、Python 3.12、Node 24、PostgreSQL 16、DBOS 3.9.0。验收使用独立数据库、临时数据目录和合成业务内容，没有升级开发者的原库。具体入口见 [Makefile](../../Makefile)。故障注入会故意杀进程、断开数据库和拒绝提交，日志中会出现连接失败和请求错误。以脚本退出码和恢复后的断言为准。

### 本地模型替身与真实存储

| 执行 | 检查结果 |
| --- | --- |
| `make check` | Python 与前端静态检查、格式和接口生成一致性通过 |
| `make test` | 后端 305 项、前端 77 个文件 440 项通过。前端生产构建通过，仍有大分包提示。后端有一项依赖弃用警告 |
| `make test-db-upgrade` | [V1 迁移](../../scripts/acceptance/migration.py)拒绝活跃任务并归档旧记录。[DBOS 跨版本实验](../../scripts/acceptance/dbos_upgrade.py)强停旧 Worker 并重启数据库，3.9 接回 3.3 的原等待，同一已记录操作只出现一次 |
| `make test-platform-recovery` | 包含上一行。真实 PostgreSQL 和 DBOS 配合本地可控的模型、MCP 服务。详见下表 |
| `make benchmark-history` | [52 次连续请求](../../scripts/acceptance/history_cost.py)产生 104 条消息，最后一次模型输入保留全部 52 个提问。检查恢复记录大小，原会话仍然完整 |

| 场景 | 已验证的关键结果 |
| --- | --- |
| [父子任务接管](../../scripts/acceptance/platform_recovery.py) | 动态试运行、发布、委派并等待。两次同时强停应用与数据库后仍是两个原任务，共 7 次模型请求，用户答案只记一次，时间线保留原前缀 |
| [数据库单独中断](../../scripts/acceptance/database_recovery.py) | 在事务提交时拒绝写入，分别验证新任务与入队、答案与唤醒一起回滚。应用存活时强停 PostgreSQL，恢复后能答题并开始下一轮。模型返回时中断数据库的样本中没有重复请求 |
| [共享委派](../../scripts/acceptance/collaboration.py) | 一个可用执行名额、四个任务、两组等待。恢复后只执行一次共享工作，取消第二个调用方不影响第一个 |
| [历史与预算](../../scripts/acceptance/history_recovery.py) | 中间位置分支、停止后继续、过期停止请求、流式历史、跨轮请求预算和会话隔离 |
| [并发与失败](../../scripts/acceptance/task_failures.py) | 八次相同请求只产生一个 Task 和一次模型调用。结果提交失败回滚历史。验证预览到提交、模型超时释放资源、重启后提问过期和已过期请求不重发 |
| [外部操作](../../scripts/acceptance/mcp_recovery.py) | HTTP 和 SSE 工具在搜索后可用。远端已执行但本地回执丢失时转人工核实，换智能体走同一连接也不能重复发起同一未决操作 |
| [技能审核](../../scripts/acceptance/skill_review.py) | 八次并发提交只生成一个快照，八次审批仅发布一次，验证同名冲突、过期编辑、撤回及提交回滚 |

**提交失败后的连接**　[一次云端失败](https://github.com/ABClize/OrchMesh/actions/runs/50530952759/job/155917116140)发生在故意拒绝事务之后的下一次 HTTP 读取。旧路径由 [Starlette](https://github.com/Kludex/starlette/blob/1.10.0/starlette/middleware/errors.py#L175-L183) 先发送 500，再抛出异常，[Uvicorn](https://github.com/Kludex/uvicorn/blob/0.54.0/uvicorn/protocols/http/httptools_impl.py#L420-L433) 随后关闭客户端刚准备复用的连接。本地复现了连接重置。[请求中间件](../../apps/server/src/orchmesh/main.py)现在对发出响应头之前的未处理异常返回脱敏 JSON 和请求编号。常规回归会核实 HTTP 500、同一 TCP 连接的后续请求以及数据库回滚。[浏览器提交](../../apps/web/src/features/chat/commands.ts)遇到 500 或 503 后不会自动重发。同一页面中按原内容主动重试会沿用原请求编号。另一次本机连续试验在同一连接上拒绝 25 次任务提交和 25 次回答，最终仍只恢复了一次。这不覆盖流式响应已开始后的断线。

**恢复时间**　仅重启数据库、监听连接尚未重新建立时提交答案，本机多次复测从提交到任务完成约 59 秒。DBOS 3.9 在启用监听时有 [60 秒兜底复查](https://github.com/dbos-inc/dbos-transact-py/blob/3.9.0/dbos/_sys_db.py#L5045-L5060)。这不是恢复时限承诺。先查询原任务，网络重试沿用原请求标识，避免重新创建工作。

**恢复数据量**　同一组 52 个短问题，在[改进前的版本](https://github.com/ABClize/OrchMesh/tree/f303f13)上，DBOS 表及索引、TOAST 合计 25,550,848 字节。压缩可重放输入、只回传本任务的新增消息后，复测为 4,243,456 字节，约减少 83%。统计范围为临时库中 `dbos` 模式的普通表，使用 `pg_total_relation_size`。没有计入业务表、文件、WAL 或模型费用。真实对话的内容、长度和可压缩性会改变结果。

### 本机 KVM 与还原

- `make test-sandbox` 运行[真实虚拟机与进程接管](../../scripts/acceptance/sandbox_recovery.py)及[跨任务交付](../../scripts/acceptance/sandbox_delivery.py)。纯查阅 Skill 不开机。六个工具复用同一个非 root、默认离线环境，输入与技能只读。验证文本和二进制下载、分支隔离、等待释放 VM、回答后恢复文件、技能脚本修正。Worker 被杀后接回同一台可确认身份的 VM，文件只追加一次。命令中断且结果未知时进入核实。超时从 1 秒改为 8 秒后，原命令没有重发，也没有多开 VM。停止须确认退出。子任务只交付领取的文件，临时目录不可见。单名额下取消排队者后其他会话仍能使用该名额。
- `make test-restore` 完成[离线还原](../../scripts/acceptance/restore.py)。排空后导出临时数据库和工作文件，在空库还原，不复制运行中的 VM。验证原账号、加密的 MCP 配置、历史、授权下载、相同请求去重，随后在新 VM 中接着使用原工作区。
- `make test-sandbox-network` 需要外网。[两台虚拟机](../../scripts/acceptance/sandbox_network.py)分别只放行 PyPI 或 npm 的站点。两次允许的 HTTPS 请求都得到 200，另一个站点均被拦截。这项测试只覆盖指定目标。
- 在干净的源码导出目录用独立 Compose 项目运行 `make setup`、`make run`，登录临时管理员账号、打开构建后的首页，在真实 VM 中运行 Python。桌面浏览器另用可控模型和真实服务检查刷新后恢复子任务提问、回答、下载字节、下一条消息读文件、停止和问题关闭。1280×720 和 390×844 视口均检查过，窄屏无横向溢出。

### 虚拟机资源与启动失败

- 每台虚拟机配置 1 个 vCPU 和 4 GiB 系统盘，镜像与工具占用一部分空间。本机检查了 512、768、1,024、1,536 MiB 四档。BoxLite 返回的 CPU 和内存配置都匹配，应用在创建和接回时均会核对。每台 VM 都实际触发了命令超时并通过退出检查。
- [libkrun 的 x86 内存映射](https://github.com/boxlite-ai/libkrun/blob/e12b9b3780ffa8df9f3e1797b217d13453479167/src/arch/src/x86_64/mod.rs#L54-L107)与 [Linux 的 `MemTotal`](https://www.kernel.org/doc/html/latest/filesystems/proc.html#meminfo) 统计对象不同。512 MiB 和 1,024 MiB 两档在客体内分别看到 528,896 和 1,044,992 KiB。不要把 SDK 请求值当作宿主进程的内存占用上限。
- 遇到 `SANDBOX_STORAGE` 时核对 OCI 索引引用的内容、目录权限、存储和临时文件空间。验收过程中有一次 `StorageError`，清理临时构建目录后复测通过，未能确认那一次的具体原因。另用缺失镜像内容的独立用例，验证只占一个名额时启动失败没有发送命令、失败记录已删除，切换为完整镜像后服务无需重启即可继续工作。
- GitHub 的 `recovery` 作业会给不具备 KVM 或用户命名空间的执行器发出提示并跳过真机步骤。[首轮 CI](https://github.com/ABClize/OrchMesh/actions/runs/50529582849) 的恢复和构建均通过，跳过了这一步。发布前须另看本机的 `make test-sandbox test-restore` 结果。

### 真实模型与成本

下面两项使用已配置的模型，**会向模型服务发送验收内容并产生用量**。默认 CI 不运行。仅使用合成的订单、问题、验证码和文件。

1. `make test-live-collaboration` 运行[真实协作](../../scripts/acceptance/live_collaboration.py)。`deepseek-flash` 实际完成委派、等待与子任务提问。强停 Worker 后再生成随机答案，重启提交答案，由父任务领取结果、在 KVM 中生成报告。鉴权下载与预期字节一致，下一条消息通过新 VM 读取了相同内容。
2. `make benchmark-mcp` 运行[工具加载对照](../../scripts/acceptance/live_model.py)。相同中文请求只描述订单和签收凭证，没有告诉模型服务名或工具名。每组都用真实 `deepseek-flash` 和本地 MCP 服务，含一个匹配工具和其余干扰工具。四组均只执行一次实际查询，返回随机凭证匹配。

| 工具总数 | 全量加载的输入 token | 按需加载的输入 token | 模型请求次数变化 | 总输入变化 |
| --- | ---: | ---: | --- | ---: |
| 25 | 12,527 | 14,685 | 2 → 3 | +17.2% |
| 100 | 23,184 | 14,129 | 2 → 3 | −39.1% |

按需组的第一次请求都只用了 4,578 个输入 token。但搜索工具会增加交互，小目录可能更贵。因此默认保留全量加载，长目录可以按连接启用按需加载。每个条件仅一次样本，统计全程输入 token，不等于实付金额。模型版本、缓存命中和搜索轮数都会影响实际成本。

### 仍需按部署条件验证

当前证据覆盖单机重启、同一数据卷和备份还原，不覆盖多主机高可用、不可恢复的磁盘损坏或生产流量压力。记录过的结果可以重放，外部服务在收到请求后丢失回执仍有不确定性，无法保证远端恰好执行一次或模型只计费一次。网页读取已单独连接公开页面，网页搜索仅有适配层测试，缺少独立搜索密钥，未做真实搜索验收。
