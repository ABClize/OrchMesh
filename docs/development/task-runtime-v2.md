# V2 运行、升级与验收

2026-12-30 · 适用于 `orchmesh-v2.31` · [执行架构](../architecture/agent-platform-v2.md) · [安装入口](../../README.md) · [环境变量](../../.env.example)

**范围**　单机、一个 FastAPI 业务进程和一个本机沙盒执行进程。PostgreSQL 保存业务、DBOS 与 Harness 数据，本机目录保存密钥、文件、镜像清单与封存的工作区。代码推送不会迁移已有服务。启动 `make dev` 或 `make run` 会先运行 `alembic upgrade head`。

本地和 CI 的当前入口见[检查与验收脚本](../../scripts/acceptance/README.md)。旧版验收记录中出现的 `make test` 等命令仅用于说明当时的测试条件。

## 新环境

1. 先按[安装说明](gvisor-install.md)核对 Docker context 与引擎架构，注册 `runsc` 的 systrap 平台。Linux 和 Mac 的 OrbStack 均无需 KVM。使用非 root 账号。全容器部署按[单机 Compose 手册](../../deploy/README.md)隔离应用、执行端和数据库，下列步骤用于本地开发。
2. `make setup` 安装依赖、准备数据库、构建本机任务镜像。若已有 `ORCHMESH_DATABASE_URL`，使用 `postgresql+psycopg://...`，不会启动项目 Compose 数据库。应用账号要能创建表和 DBOS 所需的 schema。无论方式如何，业务数据与 DBOS 都用同一数据库。SQLite 只用于独立测试与旧数据读取。
3. 更新镜像时先排空任务，再执行 `uv run --directory apps/server --locked orchmesh build-image`。Buildx 将镜像加载到当前引擎，`images/current/runtime.json` 记录引擎和镜像的 ID。切换 Docker 引擎或从异机备份恢复时需重新构建。开发版按需启动子进程，部署版设置 `ORCHMESH_SANDBOX_SOCKET`，连接失败时不会改用其他执行方式。
4. 首次安装填写管理员邮箱和密码，运行 `make config` 核对后用 `make run` 启动。可以先登录，再到「管理后台 → 模型配置」添加模型。可以在新对话首条消息中添加文件，要求生成一个可下载结果，下一条消息让助手在原文件上修改。只有需要工作区的步骤才应该分配沙盒。

开发模式下使用终端显示的开发页面地址，API 端口可能仍有上次构建的静态页面。`make dev` 与 `make run` 在迁移前启动本地开发库。生产环境由 Compose 管理依赖。应用存活用 `/api/health`，接入流量前用 `/api/ready` 检查数据库连接，失败返回 503。这两项均不调用模型。

## 配置说明

**从哪里改**　首次安装使用[最小模板](../../.env.example)。本地开发的同名参数优先读取进程环境变量，其次读取根目录 `.env`，缺省时使用[代码默认值](../../apps/server/src/orchmesh/config.py)。改动后重启应用。密钥中有空格或 `#` 时请加引号。保留各机独立的数据库和凭据，勿提交私密文件。

**怎样核对**　`make config` 预览当前终端下次启动会读取的设置。它会列出进程环境中的配置项名称，检查初始账号格式、模型来源、搜索、代理和沙盒镜像清单。它不会连接数据库、Docker 或模型服务，无法确认管理员是否已经创建或凭据能否使用。运行时打开「管理后台 → 模型配置 → 运行配置」核对当前服务，容器内的端口和代理可能与宿主机不同。容器部署有独立的[配置文件和 Compose 覆盖项](../../deploy/README.md)。

### 登录与数据库

下表和后续表格中的变量名均省略 `ORCHMESH_` 前缀。

| 参数 | 何时填写 |
| --- | --- |
| `BOOTSTRAP_ADMIN_EMAIL`、`BOOTSTRAP_ADMIN_PASSWORD` | 首次创建管理员，密码至少 12 位。已有账号不会被重设密码或提升权限 |
| `DB_PASSWORD`、`DB_PORT` | 本地 PostgreSQL 密码由 `make setup` 生成，默认连接 `127.0.0.1:5433`。已有数据库请沿用原密码。生产 Compose 使用内置库时自动设置 `DB_HOST=db`、`DB_PORT=5432` |
| `DATABASE_URL` | 外部 PostgreSQL 完整连接串，例如 `postgresql+psycopg://user:password@db.example.org:5432/orchmesh`。特殊字符须 URL 编码。非空时本地安装和生产 Compose 均跳过内置库，不会迁移原数据 |
| `HOST`、`PORT`、`WEB_PORT` | 默认监听 `127.0.0.1`，应用端口 8000，开发前端端口 5173 |
| `DATA_DIR`、`WEB_DIR` | 默认使用仓库下的 `.data` 和 `apps/web/dist`。自定义时使用绝对路径。切换数据目录也会切换模型配置和工作区 |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | 默认 10080 分钟。已有令牌保留原到期时间 |
| `LOG_LEVEL`、`LOG_RETENTION_DAYS` | 默认 `INFO`，每天本地午夜轮转，保留 30 天 |

### 模型与搜索

**改了模型但没生效**　先看「管理后台 → 模型配置」的来源提示。按下面的优先顺序使用一套模型列表，低优先级的列表不会自动补入或接替失败的调用。

1. 后台首次保存后使用数据目录中的 `platform-models.json`，此后在管理后台修改。文件含密钥，不要粘贴到日志中。
2. 未在后台保存时，非空的 `ORCHMESH_MODELS` JSON 数组优先。每项包含稳定的 `key`、显示用的 `name`、服务商的 `id`、`base_url` 和 `api_key`。用 `ORCHMESH_DEFAULT_MODEL` 指定默认项的 `key`，省略时取第一项。保留活动任务引用的标识。
3. 单模型同时填写以下三项。也可以全部留空，登录后再添加。

```dotenv
ORCHMESH_MODEL_BASE_URL=https://api.example.com/v1
ORCHMESH_MODEL_ID=your-model-id
ORCHMESH_MODEL_API_KEY='your-model-key'
```

**选择接口**　后台预设只填写协议和基址建议，实际请求使用保存的地址、模型 ID 和密钥。更换地址、厂商或协议要重填密钥。用环境变量时，`ORCHMESH_MODEL_API` 默认 `openai-completions`。保留服务商要求的版本路径，省略 `/chat/completions`、`/responses` 或 `/messages`。官方地址按域名识别，自建网关用 `ORCHMESH_MODEL_PROVIDER` 指定适配方式，多模型配置使用 `provider`。未指定时为 `project`，未知地址走所选协议的通用适配，不根据模型名称更改目的地。

| 厂商及配置值 | 后台预选的协议 | 说明 |
| --- | --- | --- |
| [百炼](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions) `alibaba` | `openai-completions` | 北京工作区填写 `https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1`，替换占位符。Qwen4 Max 支持关闭、低、高、极高 |
| OpenAI `openai` | `openai-responses` | 也可选 Chat Completions，思考选项按模型能力展示 |
| [Anthropic](https://platform.claude.com/docs/en/api/overview) `anthropic` | `anthropic-messages` | 官方基址 `https://api.anthropic.com`，兼容末尾已有 `/v1` 的配置 |
| [DeepSeek](https://api-docs.deepseek.com/guides/thinking_mode/) `deepseek`、[Kimi](https://platform.kimi.ai/docs/guide/use-thinking-models) `moonshot`、[智谱](https://docs.z.ai/api-reference/llm/chat-completion) `zai`、[MiniMax](https://platform.minimax.cn/docs/api-reference/text-openai-api) `minimax` | `openai-completions` | 使用各自的思考参数和工具续答格式。预设以国内地址为主，国际账户请核对所属区域 |
| [Gemini](https://ai.google.dev/gemini-api/docs/openai) `google` | `openai-completions` | 使用 OpenAI 兼容端点，续答保留工具调用的签名 |

「检查配置」和保存只做本地校验，不查询厂商账号。「测试连接」会发送简短提示，可能计费。超时或没有返回正文时检查模型权限和输出预算。自定义强度参数可用 `ORCHMESH_MODEL_REASONING_EFFORTS='{"off":null,"high":"high"}'`。`'{}'` 隐藏强度选择，模型仍按自身默认策略运行。原先的 `ORCHMESH_MODEL_THINKING_FORMAT=deepseek` 仍可显式指定 DeepSeek 格式。

**网页搜索独立配置**　默认关闭。在「模型配置 → 配置搜索」选择服务，填写搜索地址、模型 ID 和独立密钥，或在首次保存前使用以下环境变量。缺少任一项时不会给新任务提供 `web_search`，也不会继承聊天密钥。原来只配置密钥的安装需补齐地址和模型。指定网页仍可通过 `web_fetch` 读取。默认协议 `anthropic-messages` 需要服务商支持网页搜索工具。百炼请选择 `dashscope`，使用工作区的 `/api/v1` 原生接口。

```dotenv
ORCHMESH_SEARCH_API=dashscope
ORCHMESH_SEARCH_BASE_URL=https://your-workspace.cn-beijing.maas.aliyuncs.com/api/v1
ORCHMESH_SEARCH_MODEL=qwen4-max
ORCHMESH_SEARCH_API_KEY='your-search-key'
```

后台保存搜索时单独写入数据目录的 `platform-search.json`。它和 `platform-models.json` 权限均为 `0600`，含私密配置，备份时一并保护。关闭搜索并保存会清空后台的搜索密钥，继续忽略环境中的搜索设置。旧任务不会改用新的搜索地址、协议或模型，变更前请留意未完成的任务。

### 容量与网络

| 配置项（均以 `ORCHMESH_` 开头） | 默认 | 说明 |
| --- | --- | --- |
| `HTTP_PROXY`、`NO_PROXY` | 兼容旧项目配置 | 显式设置 `ORCHMESH_HTTP_PROXY` 时优先采用项目代理，模型和搜索使用 `ORCHMESH_NO_PROXY` 指定额外直连目标 |
| `SANDBOX_SOCKET`、`SANDBOX_IMAGE_DIR` | 本地按需启动执行进程，镜像清单位于数据目录的 `images/current` | 部署时指定共享的私有套接字路径和含 `runtime.json` 的目录 |
| `MAX_ACTIVE_RUNS` | 4 | 同时执行的模型轮次。等待提问和依赖不占用 |
| `MAX_TASKS_PER_ROOT` | 32 | 一次协作包含主任务在内的工作总数。复用不重复计数 |
| `TASK_REQUEST_LIMIT` | 50 | 每 Task 的模型请求预算，恢复提问继续累计 |
| `RUN_TIMEOUT` / `QUESTION_TIMEOUT` | 1,800 秒 / 86,400 秒 | 一轮 Agent 运行和一次提问的期限。任务可以跨多轮 |
| `APPROVAL_TIMEOUT` | 900 秒 | 从创建审批起计算。到期未答或仍在等同批其他结果，原批准均失效 |
| `MAX_ACTIVE_SANDBOXES` | 4 | 已申请、运行中和待确认退出的沙盒总数。等待名额 15 秒仍无空位时工具返回 `SANDBOX_BUSY` |
| `SANDBOX_MEMORY_MIB` / `SANDBOX_CHECKPOINT_MIB` | 1,024 / 64 | 每个沙盒的内存（含临时工作区）、每次保存普通工作文件的总量。最多 10,000 个条目。把大型临时依赖装在 `/tmp`，需要续用的脚本写入 `/workspace` |
| `SANDBOX_DEPENDENCY_HOSTS` | `[]` | 默认断网。示例 `["pypi.org","files.pythonhosted.org"]`。启用后每个任务另有一个 128 MiB 的转发容器。只允许指定域名的 HTTPS 443，无法阻止向获准站点上传数据 |
| `MCP_TRUSTED_ORIGINS` | `[]` | 私有 MCP 服务的精确来源，例如 `["http://127.0.0.1:8765"]`。该来源向整个平台用户开放直接连接，服务本身还需鉴权 |
| `MCP_TRUSTED_TOOLS` | `{}` | 免单次审批的完整 URL 和远端原始工具名。例如 `{"https://tools.example.org/mcp":["lookup_order"]}`。对所有用户生效，限管理员核实过的工具 |
| `MCP_RECEIPT_TOOLS` | `{}` | [按操作号查证](#配置-mcp-回执查证)。单独配置受信的只读查询，默认关闭，不会授予执行权限 |

**模型与搜索的代理**　一般无需在项目里设置。启动时读取进程标准变量 `HTTP_PROXY`、`HTTPS_PROXY`、`ALL_PROXY` 和 `NO_PROXY`。没有代理地址时，Mac 可读取系统 HTTP(S) 代理。仅支持 HTTP(S) 代理地址，回环地址始终直连，`NO_PROXY=*` 可关闭自动代理。Docker 部署时按需把标准变量传入应用容器，确认代理地址在容器内可达。修改后重启应用。

网页读取和 MCP 保留独立的地址校验和网络策略。受信私有 MCP 直连。普通 `web_fetch` 用 Pydantic AI 的受限下载。若本地网络返回代理合成 IP，可选择配置 `ORCHMESH_PUBLIC_DNS_URL` 指向可信的 HTTPS DNS JSON 服务。此选项会把域名发送给该解析器，并允许网页读取使用显式设置的项目代理。不能靠放行任意内网地址解决解析失败。MCP 修改 URL 后须重新填写认证，保存同一配置不影响正在运行的授权。沙盒不继承模型、搜索密钥和代理设置。

## 紧急撤权与沙盒回收

**从旧版升级时用原服务排空工作**，包括等待中的任务、未释放的沙盒和 DBOS 工作流。v2.26 将后台结算和回报投递分成两个 DBOS 事务。v2.27 允许在结算前用原工作流处理最后到达的补充。按[切换步骤](#从旧版切换)检查后再一起更新业务进程、沙盒执行进程和前端。

下列操作提供「紧急撤权，同时停止相关任务」，默认不勾选。普通撤权在下一次需要授权时拒绝访问，已在运行的命令可能继续。紧急撤权会主动中断整组工作，连同在等回答、等名额和借用相关文件的活动任务。

| 操作 | 紧急模式覆盖范围 |
| --- | --- |
| 在工作流菜单撤销 MCP 工具授权 | 本人使用该次授权的活动工作流，包括试跑和已受理的正式任务 |
| 在智能体库撤销个人 MCP 授权 | 本账号以本次授权运行该版本的任务组，含尚未创建子任务的工作流 |
| 下架智能体时勾选紧急停用 | 该智能体所有旧版本和依赖它们的活动任务树，覆盖已受理的工作流 |
| 删除个人 MCP 连接 | 本账号实际绑定了此连接的任务组，不影响他人的同名连接 |
| 管理员停用公共 Skill | 所有用户绑定了该 Skill 的活动组，包含使用固定旧版本的组。个人卸载和独立草稿不触发此操作 |

- 相关分支可能已领取完成的子任务结果，按整个活动根任务停止。文件借用关系以授权编号和原交付记录为准。外部请求、已下载或复制的材料无法追回。结果未知的操作先查证，系统不会自动重发。
- 任务停止后，聊天、观测和试跑记录会保留已批准且收到回执的外部操作编号，供用户到接收端核对。提示中不含参数和回执正文。收到回执不代表业务办理成功。仅批准但尚未派发的操作不会显示为已收到回执。
- 对应 API 可传 `emergency=true`。返回的 `stopping` 是本次新请求停止的组数。遇到 409 先刷新核对授权、版本和任务，再重试。锁冲突或入队失败时不会只完成一半。
- 在「管理后台 → 运行诊断」检查任务编号。看到「正在停止」时，执行资格已经失效，仍可能需要等待本机工具或沙盒退出。各分支独立回收，父任务最后结算。不要手工清除绑定、直接改状态或强删磁盘来释放名额。
- 对正常等待，保存普通文件后释放沙盒，回答后按需恢复。停止或紧急撤权不会把未提交修改带入下一个 Task。退出证据不足时保留名额。先核对原引擎、容器全 ID、启动时间、运行时和挂载。保持原镜像与策略，在同一引擎、版本和数据目录重启服务，让 DBOS 继续核验。别手工重启已退出的容器，tmpfs 文件不会回来。

### v2.31 子流程

[迁移](../../apps/server/migrations/platform_versions/ag20261229_subflows.py)允许工作流作为子任务，保留根归属、执行方互斥和回报约束。没有新服务或队列。按[跨版本升级](#跨版本升级)先排空任务和待投递回报，停写、备份、迁移后一起切换所有执行进程与前端。已保存的子流程草稿、版本、任务快照或子流程任务都会阻止降级。回退应恢复对应备份和旧程序，核实备份后的外部操作。

新编排的通用工作流使用 `format_version=2`。旧执行器不能读取版本 2。含已删除专用节点的流程无法执行，升级前先[检查并重建](workflows.md#升级前检查)。即使数据库版本相同，也要同步更新各执行进程后再恢复试跑、发布和派工。回退时恢复配套备份。

排障从根任务逐层打开节点的关联任务。子流程可以等待审批或回答，停止根任务会覆盖整棵树。权限失效先核对实际引用的子流程版本及该版本的 MCP 授权。工作流改版不会替换已受理的执行计划。参见[子流程验收](../../scripts/acceptance/workflow_subflows.py)。

### v2.30 工作流直接调用工具

[迁移](../../apps/server/migrations/platform_versions/af20261229_workflow_mcp.py)新增 `workflow_mcp_access`。已有账号、智能体授权和主助手连接开关不会自动给工作流授权。离线备份还原执行 `finalize-restore` 时会清除工作流工具授权。重新检测连接、在节点重选工具、核对参数来源并重新授权试跑。

沿用 `orchmesh-tasks-v2` 队列。先用旧版完成[跨版本升级](#跨版本升级)的排空检查，包含试跑、待核实的外部操作及待投递的回报。停写、备份后同步升级前后端及全部执行进程。已有授权或使用新格式的草稿、发布版本和任务快照时，降级会被拒绝。回退请恢复配套备份和旧版应用，先核实备份以后发生的外部操作。

工作流直接调用 MCP 和模型请求各自沿用 `max_active_runs` 的进程并发上限。等待审批时两类名额均释放。停止时仍需等待正在执行的工具退出。参见[示例、授权与验收](workflow-tools.md)。

### v2.29 可视化工作流

[迁移](../../apps/server/migrations/platform_versions/ae20261229_studio.py)在 v2.28 基础上增加个人草稿、试跑对话关联、发布依据及前台工作流根任务约束。试跑有独立对话，仍然可能执行真实智能体和工具。排空时也要检查试跑、它委派的子任务和待核实的外部操作。

升级前按[跨版本升级](#跨版本升级)及[下方回报查询](#v228-工作流双向调用)排空旧任务，停写并备份，再同步部署前后端和执行进程。保持原有 DBOS 队列。库中已有工作流草稿时，即使全部归档，迁移也会拒绝降级。回退须使用匹配的备份和应用版本。

[编排与发布](workflow-studio.md)说明草稿冲突、试跑记录、授权失效和版本切换。

### v2.28 工作流双向调用

从 v2.26 或 v2.27 升级时，除常规三项 V2 检查外，以下查询还应为空。旧服务应完成回报投递，不要手工填入 `reported_by`。

```sql
SELECT id FROM task
WHERE background_for IS NOT NULL AND outcome IS NOT NULL AND reported_by IS NULL;
```

[迁移](../../apps/server/migrations/platform_versions/ad20261229_workflows.py)增加个人工作流版本、智能体版本停用标记、任务执行方和节点记录。个人 MCP 授权的主键增加版本号，原授权仍只属于原版本。DBOS 的任务启动事务现在区分智能体、工作流和仅含流程结果的回报。切换前请按[跨版本升级](#跨版本升级)排空任务、未投递回报和 DBOS 工作流，停写、备份并同步切换所有进程。已有工作流记录、停用版本或同一智能体多版授权时不能无损降级。

[试用与验收](workflows.md)说明模板配置、版本固定和授权检查。节点失败时先检查子任务及待核实操作。处于“正在停止”时仍需等待执行端退出，不能假定远端操作已撤销。

### v2.27 主对话跟进后台工作

[迁移](../../apps/server/migrations/platform_versions/ac20261229_followups.py)增加 `task.supplements`、`stopped_by_owner` 和 `report_read_at`。切换时先按本手册排空旧任务，停服务并备份，再同步升级前后端。已记录补充、主动停止或已读状态后，迁移拒绝丢弃这些记录。需要回退时用切换前的备份。

- 用户在聊天里回答时，检查本轮 `list_background_tasks` 和 `answer_background_question` 的回执。`accepted` 表示原待办已受理。若目标不明、待办变化或涉及外部授权，回到卡片处理。用户直接答复和主助手转交分别记在待办的 `answered_by`、`relayed_by`。
- `send_background_message` 返回 `recorded` 表示已记录。单条最多 2,000 字，每个后台根任务累计最多 16 条、8,000 字。检查 `included` 可知道模型请求是否已带入补充，仍应以最终交付为准。等待中的问题和审批还须单独处理。已有的超时和调用预算继续生效。
- 回报只统计本批，区分已提问、已答复和用户停止。未读记在回报任务上。任务入口保留未读结果以及最近结束的 20 项，点击列表或切到隐藏标签页不会标为已读。

### v2.26 后台派工与回报

[迁移](../../apps/server/migrations/platform_versions/aa20261229_background.py)在 `task` 增加 `background_for` 和 `reported_by`，将同一对话的活跃唯一约束限定到前台根任务。[回报类型迁移](../../apps/server/migrations/platform_versions/ab20261229_report_kind.py)增加 `is_report`，识别 v2.25 本地预览版已经生成的回报，不修改旧对话正文或助手版本。如果已产生后台任务，直接降级会丢失归属信息，迁移拒绝降级。回退时恢复切换前备份。

- 结局提交后，后台任务在回报入队前暂时没有 `reported_by`。先检查同一账号和对话的前台任务是否仍在回复、等待或停止。前台空闲时若仍未投递，检查 `task.report` 日志及该根任务的执行或停止工作流。DBOS 仅重试投递事务。不要手工改投递标记或重发工作。
- 用户从顶部「任务」查看待办和最近结束的工作。停止前台回复、停止一项后台工作分别按各自的任务号执行。归档、删除和创建分支要等待所有任务结束且回报已投递。
- 单独运行 `uv run --directory apps/server --locked python ../../scripts/acceptance/background_tasks.py`。使用临时 PostgreSQL、DBOS、本机测试 MCP 和脚本模型。覆盖派工、继续对话、逆序及合批回报、跨任务树查重、下架、停止、超时及入队失败后重启，已纳入 `scripts/acceptance/recovery.sh`。

### v2.24 工作文件恢复

- 任务收到写入成功回执后，即使原沙盒随后退出，也可在同一数据目录用最近一次确认的普通工作文件重建。只使用可核验的原容器退出记录。已启动但尚未确认的命令仍需核实，进程和 `/tmp` 不恢复。
- 数据目录下的 `drafts/` 存放运行中任务的私有归档，和正式保存点一样需要持久磁盘。留出同时存放上一版、新写入版本、恢复时使用的初始版本和封存副本的空间。回收时清理该任务的草稿。不要在运行中手动清理。若封存时磁盘或配额耗尽，腾出空间后由现有回收流程重试。
- 用 `./scripts/acceptance/sandbox.sh` 在隔离环境验证。脚本模型收到追加文件的回执后，只终止该测试容器。下一步必须从新实例读回同一行，原实例已移除，最终文件只有一次追加。实际部署仍需另测 Docker 和主机重启。

### 离线盘点工作区

停止服务，保留 PostgreSQL，核对原数据目录和 `runtime.lock` 存在。在仓库根目录执行以下命令，末尾的 `orchmesh` 是默认数据库名。使用其他数据库时换成实际库名，命令会核对当前连接。

```bash
uv run --directory apps/server --locked orchmesh audit-workspace orchmesh
```

[只读盘点](../../apps/server/src/orchmesh/platform/workspace_audit.py)在一次可重复读事务中检查引用、文件大小与摘要。报告只列存储编号、摘要与计数，不输出原文件名和内容。

| 结果 | 如何处理 |
| --- | --- |
| `checked`、`missing`、`invalid` | 后两项非空时退出码为 1。对照同一批数据库和文件备份查缺失或损坏 |
| `in_flight`、`deferred` | 仍有任务或沙盒未结算，先在原版本完成回收，再停服复查 |
| `candidates`、`skipped` | 前者是未发现引用的受管文件，后者是跳过的非标准条目数量。命令不删除任何文件，候选清单不能直接作为删除清单 |

### v2.23 故障验收

本轮在 Mac ARM64 与 OrbStack Linux ARM64 使用 gVisor systrap、临时 PostgreSQL、真实 DBOS 和脚本模型。复测顺序及范围见[重构记录](runtime-refactor-handoff.md)。以下为本次验证的行为。

- `./scripts/acceptance/sandbox.sh` 覆盖默认断网、只读挂载、暂停再接管、进程强停、持久等待释放、回收事务回滚、名额复用、委派交付与紧急撤权。中断后操作结果不明时不自动重发。
- `restore.py` 验证离线还原后用新沙盒恢复封存文件，旧授权凭证被拒绝。`uv run --directory apps/server --locked python ../../scripts/acceptance/sandbox_network.py` 交替只允许 PyPI 或 npm，验证接管后策略不变并回收网络。
- `./scripts/acceptance/recovery.sh` 覆盖数据库、业务与 DBOS 故障。立即领取和等待恢复共用结果授权规则。另见[订阅负载和浏览器复测](observation-benchmark.md)。

### v2.22 故障验收

使用临时 PostgreSQL、真实 DBOS 和脚本模型，不连接现有业务库。VM 场景使用本机 Linux/KVM、BoxLite 和已准备的 OCI 镜像。基线 `4092134` 加本轮改动通过 `make check`、前端生产构建、531 项前端测试和分组执行的 666 项后端测试。归档与工具统一入口后，复跑 75 项相关后端测试、真实 VM 故障与交付脚本及备份还原。

- `make test-platform-recovery` 覆盖数据库中断、接管、等待和协作。[运行诊断](../../scripts/acceptance/runtime_diagnostics.py)对四个任务模拟退出证据缺失和本机轮次未结束，观察独立分支先完成。重叠停止后重启，父任务等待子任务结算。通过子流程编号区分独立发起的两次停止。
- `make test-sandbox` 的[故障实验](../../scripts/acceptance/sandbox_recovery.py)在 VM 删除后、释放事务提交前强停服务。恢复后复用原候选，文件只追加一次。[紧急撤权](../../scripts/acceptance/sandbox_delivery.py)先在 VM 内读到绑定的 Skill，再发出长命令。模拟根任务被锁时，紧急操作返回 409，授权仍在。再次停用后旧进程退出，下个 Task 使用新实例读到原保存点。
- `make test-restore` 核对两账号、离线还原、重新授权和工作文件。另跑 `make test-sandbox-network`，两台临时 VM 分别只允许读取 PyPI 或 npm 的公开元数据。
- 浏览器使用临时管理员和生产构建，在技能库勾选紧急撤权，页面显示已请求停止一组任务。随后打开同一对话，看到下一轮成功恢复。后台核对旧实例退出与保存点未改变。MCP 两个入口由接口与组件测试覆盖。

## 聊天同步与断线恢复

这部分随 `orchmesh-v2.21` 发布。前后端需配套更新，运行中的旧网页应刷新。聊天同步本身不改变工作流步骤、持久化载荷和数据库结构。

- 打开或重连时，[聊天订阅](../../apps/web/src/features/chat/useChatStream.ts)只请求 `GET /api/conversations/{id}/events`。首个 `update` 的 `type` 为 `snapshot`，内容与单次 GET 对话一致。空闲或已结束时关闭连接。
- 后续 `type=task` 携带该根任务的完整消息和最新状态。校验当前 `task_id`、首条消息 ID 和整组归属后替换末尾这一组。帧可以重复到达。缺少初始快照、任务不符或连接中断时重新建立订阅。已关闭连接的回调不再生效。
- [快照](../../apps/server/src/orchmesh/platform/chat.py)在同一次 PostgreSQL 可重复读事务中核对任务、会话分支、当前待办和操作提示。每帧读完释放连接。活动时每 250 毫秒检查预览是否变化，无变化或有人工待办时约每秒核对数据库。空闲时共享协作图约每 3 秒检查一次新任务。网络恢复后自动重试，也可手动重连。
- `status` 为 `idle` 或根任务状态。已受理、执行、等待、停止清理都占用当前轮次。聊天移除 `run_id`、`cursor`、`replace_from`、`stopping` 和未使用的 `activity`。任务详情的事件游标仍有效。消息类型见[生成契约](../../apps/web/src/lib/api-schema.d.ts)。
- [发送](../../apps/web/src/features/chat/commands.ts)遇到网络错误或 5xx，先用原请求号查证。已有对话复用重连首帧，第一条消息读取刚创建的对话。未匹配时恢复输入，不自动再次提交。相同内容和授权在本页重试时沿用未确认请求号。刷新页面会清空内存中的请求号，手工重发前先核对已显示的历史。

### 2026-12-22 聊天验收

- [服务重启](../../scripts/acceptance/runtime_recovery.py)和[分支与取消](../../scripts/acceptance/history_recovery.py)使用临时 PostgreSQL、DBOS 和脚本模型。部分答复后中断进程并重启数据库，恢复后仅显示未答项。7 批共 8 项回答各归入对应调用。旧对话、分支引用与原任务归属分别校验。
- 生产构建的浏览器验收使用临时账号。真实 `deepseek-flash` 在两个窗口同步提问和选择，另一页启动的下一轮可在原页停止，停止后仍记得“绿色”。十段长回复在第六段刷新，两页都收到完整结尾。该轮服务日志共有 4 次提交、1 次回答、1 次停止，正常加载仅走聊天事件流。
- 另用脚本模型做浏览器故障演练。问题出现后强停临时服务与数据库，页面显示连接中断并禁用答题。原端口恢复后页面自动重新启用同一问题，提交后得到一次 `RECONNECTED_OK`，再刷新仍只有一条结果。整个演练模型调用两次，分别用于提问和回答后继续。
- 聊天、协作图和任务详情三类长连接都在开始等待前释放[登录校验事务](../../apps/server/tests/test_auth_lifetime.py)，持续检查凭证有效性。临时 PostgreSQL 实测每类打开 6 条订阅，18 条全部保持连接时仍能答题并完成一次任务。对照订阅前后的 `pg_stat_activity`，空闲超过 1 秒的事务只有同一条 DBOS 连接。

## 管理员运行诊断

在「管理后台 → 运行诊断」查看未结束的任务。切换到「全部」可查已结算记录。输入完整任务编号后查询所有可见的 V2 任务，展开可见运行证据。仅管理员可读，排除已隐藏任务与导入的旧历史。每页 50 条。核对时间对应本次查询，点击刷新重新读取。该页面从 `orchmesh-v2.21` 开始提供。v2.22 会按发起者分别核对每个停止子流程。

| 页面现象 | 怎么判断和处理 |
| --- | --- |
| 工作流仍在等待，有当前待办 | 按待办区分回答、审批、操作核实或依赖任务。等待时释放模型名额很正常。DBOS 更新时间不能当作心跳 |
| 任务仍在等待，工作流已出错、被取消或耗尽恢复次数 | 用编号对照服务日志和回执。先查明执行中断的原因，不要盲目重发操作 |
| 工作流绑定其他版本 | 使用原执行版本核实和排空旧任务，再切换。不要在生产库改写工作流版本 |
| 正在停止 | 检查覆盖本任务的停止工作流。执行工作流已取消仍可能在等沙盒退出。保留未释放的绑定和名额 |
| 操作结果未知 | 在接收方查证。用户已知悉仍可能没有回执。运行中的请求缺少回执时先按在途显示 |
| 任务已结算 | 工作流成功包括正常写入业务失败。工作流仍活动时给出 90 秒的提示期，持续不一致才提示排查。历史记录可能已清理 |
| 无法核对 | DBOS 查询异常或等待超过 3 秒时，保留业务记录。若业务数据库本身不可读，整页提示查询失败。检查连接后刷新 |

[接口](../../apps/server/src/orchmesh/admin.py)为 `GET /api/admin/runtime?scope=active&offset=0`。按编号查已结束任务用 `scope=all&task_id=…`。查看页面不会更改任务、恢复工作流、重试工具或释放沙盒。诊断依据见[状态归属](../architecture/agent-platform-v2.md#运行诊断与状态归属)。

### 2026-12-22 运行诊断验收

本地基线 `49d18f9` 加工作区改动。`make check`、前端生产构建、后端 642 项测试和前端 505 项测试通过。统一工作流终态分类后另跑 13 项相关测试、诊断服务验收和双账号离线还原，旧授权无法继续派发。服务回归分组执行了运行时启动与恢复、数据库故障、双重接管、人工介入、协作、任务失败与运行诊断。使用本机已有镜像跑完 `make test-sandbox` 的 18 个场景。未重跑完整跨版本升级矩阵。

- [接口与规则测试](../../apps/server/tests/test_admin_runtime.py)覆盖空页不查询、每页只查一次 DBOS、历史记录缺失、当前待办批次、操作在途、恢复耗尽、父级停止、重叠停止、结算期间状态变化、查询不可用和执行版本不符。业务失败可以对应成功返回的工作流。停止撤销写权后，原执行工作流也可能先正常返回。
- [故障实验](../../scripts/acceptance/runtime_diagnostics.py)使用独立临时 PostgreSQL、真实 DBOS 和脚本模型。等待跨重启保留，正常回答和取消都能结算。单独取消 DBOS 工作流后，连续两次读取都提示排查，任务、待办和模型请求次数不变。另在停服的临时库中预置一次已用尽的尝试计数和一项旧版本绑定，再启动服务。DBOS 判定前者耗尽，后者仍为 `PENDING`，页面给出不同原因。实验未反复强停 100 次。该脚本已加入 `make test-platform-recovery`。
- [沙盒场景](../../scripts/acceptance/sandbox_recovery.py)对照真实沙盒的持有、退出、超时未知、用户知悉和工作进程接管，确认无回执和用户已知悉可分别显示。
- 通过内置浏览器登录临时管理员账号，对照两个同为“等待中”的任务，验证正常待答与工作流意外取消分别显示。检查全部任务、按编号查询、展开、手动刷新和 390 像素窄屏。使用临时数据与脚本模型，未访问现有业务库或付费模型。

## 从旧版切换

**先停新请求，排空任务，再停止旧应用。** 在维护窗口用旧代码完成待答、取消和清理。保持 PostgreSQL 运行。v2.22 升级先在原环境完成 BoxLite 回收，核对下面的三项 V2 查询。备份后保留旧修订、配置及原镜像，准备空的私有 `grants/`（0700），单独注册 runsc、重建镜像，按新版本一次切换业务与执行端。无新增业务表迁移。回退时使用匹配的旧版程序、数据库与文件备份，不能用旧程序接管新版活动沙盒。

V1 的检查语句如下，结果应为空。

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

确认已排空任务、停止写入，保持 PostgreSQL 运行。在仓库根目录使用 [`deploy/backup`](../../deploy/backup)，选择和原服务一致的环境，目标目录应位于仓库和数据目录外且尚未创建。脚本不负责停服。

| 实例 | 备份前确认 | 备份命令 |
| --- | --- | --- |
| 本地开发 | 停掉 `make run` 或 `make dev`。用 `make config` 核对数据库和终端覆盖项，沿用根目录 `.env` 与原数据目录 | `./deploy/backup development "$backup"` |
| [单机部署](../../deploy/README.md#生产备份与恢复) | 使用原配置执行 `./deploy/compose stop app runner`。默认读取 `~/.config/orchmesh/production.env`，自定义时设置原 `ORCHMESH_ENV_FILE` 绝对路径 | `./deploy/backup production "$backup"` |

例如备份使用内置库的**开发环境**，并在空目录检查配置和密钥。

```bash
set -eu
umask 077
backup="$HOME/orchmesh-development-$(date +%Y%m%d-%H%M%S)"
./deploy/backup development "$backup"
(cd "$backup" && shasum -a 256 -c SHA256SUMS)
restore="$(mktemp -d "$HOME/orchmesh-restore.XXXXXXXX")"
tar -xpf "$backup/local.tar" -C "$restore"
test -f "$restore/.env" && test ! -L "$restore/.env"
test -s "$restore/.data/jwt-secret"
```

- **内置数据库**通过对应环境的 Compose `db` 执行 [`pg_dump`](https://www.postgresql.org/docs/16/app-pgdump.html)，生成全库 `platform.dump` 和 `pg_restore --list` 清单 `contents`，不复制开发库的在线 `.data/postgres`。整库含业务表、DBOS、Harness 和 Alembic 版本。
- **外部数据库**在同一停写窗口先用供应商快照或管理员配置好的 `pg_dump` 备份完整数据库。确认主机、库名、TLS、所有 schema 和恢复权限。使用受保护的连接配置，避免把含密码的 URL 写进命令行或日志。再给表中命令添加 `--files-only`。带 `FILES_ONLY` 标记的目录没有数据库，务必关联快照记录，数据库角色和实例配置也需单独保存。
- **文件与密钥**保存在 `local.tar`。其中 `.env` 是实际配置内容，即使原配置为软链也能独立还原。`.data` 归档实际数据目录，含 `jwt-secret`、模型和搜索配置、文件及工作区保存点。其他软链只保留链接，外部目标、自定义镜像路径和仅由进程注入的配置另行安全保存。不要用 `tar -h` 跟随整个数据目录的链接。
- **校验与保管**。Git 工作区中的脚本会记录 `git rev-parse HEAD` 到 `revision`。有本地改动或使用源码导出时，另存实际运行的版本与变更。Linux 可用 `sha256sum -c SHA256SUMS`。备份或校验失败时停止迁移，使用新目录重试。将备份和解包目录作为敏感数据隔离保存，禁止提交 Git。校验摘要和归档清单后，仍需在空库实际还原。

### 切换与回退

1. 记录**实际运行的 Git 修订**和配置，保留旧环境。历史调研基线为 [2c05332](https://github.com/ABClize/OrchMesh/tree/2c05332)。切换到已验证的 `research` 修订，核对数据目录和数据库名。开发环境执行 `make setup` 和 `make run`，生产环境按[部署手册](../../deploy/README.md#检查并启动)操作。先限制新用户流量。
2. 检查迁移后的 `task_v1_archive`，抽查只读对话与原文件下载。V1 的 `completed / failed / stopped / waiting_message` 分别映射成 `succeeded / failed / cancelled / expired` 并保留旧状态。旧记录没有新会话的工具配对和虚机状态。创建分支可以查看原历史并接着用授权文件。无需再次导入旧 PostgreSQL 数据。`tools/legacy-import` 只服务于更早的 SQLite 与 DSH 日志。
3. 检查管理员自定义提示词中遗留的 `bash`、`request_execution` 和旧 MCP 加载器名称。新任务使用 `run_command` 和 `search_tools`，首次使用自动准备环境。模型、MCP 与普通任务均通过后再恢复流量。
4. 回退时先停写和停进程，保留异常现场。恢复到与备份相配的**空数据库**和独立干净的原路径，使用原修订、原密钥、原文件与原配置。把解包的 `.env` 放回对应环境的配置路径（权限 `0600`），把 `.data` 的内容恢复到原数据路径，保留原属主及权限。以下示例只针对开发环境里事先准备好的空测试库 `orchmesh_restore`。不要在现有业务库执行清空命令。

```bash
(cd "$backup" && shasum -a 256 -c SHA256SUMS)
docker compose exec -T db pg_restore -U orchmesh --single-transaction \
  --no-owner -d orchmesh_restore < "$backup/platform.dump"
```

生产内置库在独立恢复环境中仅启动空库，使用恢复环境的 `./deploy/compose exec -T db` 调用 `pg_restore`，指定已核对的空库名称。外部库按供应商流程恢复到隔离实例。保留原备份，使用配置副本指向恢复实例，不要提前启动 app 或 runner。

### 离线还原后重置 MCP 授权

备份还原到原绝对路径下的干净目录。无需还原临时授权副本。Mac 的 OrbStack 可能在原目录改名后继续引用旧目录，避免把旧目录改名后立即在原路径换入另一个目录。先在独立位置验证备份，保留原数据，使用干净的恢复环境或在停服后保留数据根和空的 `grants/` 目录原位恢复。用新建沙盒核对挂载和文件后才开放流量。

**恢复旧备份会把已经撤销的授权也恢复出来。** 只恢复可信来源的备份。`pg_restore` 完成后先保持服务关闭。用恢复实例的专用配置将 `ORCHMESH_DATABASE_URL` 指向目标库，将 `ORCHMESH_DATA_DIR` 指向恢复的文件目录，确认其中包含原有 `jwt-secret`。以下开发环境命令适用于已有 `agent_mcp_access` 表的 V2 备份，使用包含此命令的修订。更早的备份先在隔离环境完成[离线升级](#从旧版切换)。

```bash
uv run --directory apps/server --locked orchmesh finalize-restore orchmesh_restore
```

生产恢复环境请使用与恢复库匹配的应用镜像和配置，执行 `./deploy/compose run --rm --no-deps app orchmesh finalize-restore <恢复库名>`。参数用来核对已配置的数据库名，不会切换连接。命令复用运行目录锁，并检查未结算任务、未释放的沙盒和 DBOS 未结束的工作流。任一检查失败或连接无法解密时，不提交授权变更。先解决错误再重试。**普通重启和同库故障接管不运行此命令。** 启动服务不能自动识别旧备份，绕过这一步会带回备份时的权限。

- [离线处理](../../apps/server/src/orchmesh/cli.py)在一个事务中关闭主助手的 MCP 连接，清空个人版本授权并更换授权编号。使用原密钥重新加密每个连接，保留配置和凭据，更新连接修订并清空检测结果。备份前的待确认预览、旧授权和作者的旧绑定均不能继续使用。已发布版本、草稿和历史仍保留。
- 核对恢复出的账号与停用状态、下架记录、外部凭据、服务地址和免审配置，再开放访问。此步骤不会使已有登录令牌失效，也不会撤销外部服务的令牌。需按备份后的变更另行核实。个人在 MCP 页面复核后自行启用主助手连接。绑定 MCP 的智能体需作者重新检测、试运行并发布，使用者再授权新版。
- 分别检查用户、历史和文件，参考[双账号及工作区还原验收](../../scripts/acceptance/restore.py)。没有自动降级脚本。回退会丢失备份之后的数据库写入，无法撤销已发到外部的操作。若切换后已放开流量，先核对新增数据和效果回执。

### 跨版本升级

**区分 DBOS 库升级与工作流协议升级。** DBOS 3.3.0 → 3.9.0 的实验沿用相同工作流代码和应用版本，验证已保存步骤和等待可接管。V1 → V2 更换了 Agent 和业务工作流，必须离线排空。

本次执行版本为 [`orchmesh-v2.31`](../../apps/server/src/orchmesh/platform/dispatch.py)，继续使用 `orchmesh-tasks-v2` 队列。先用旧服务排空上述 V2 检查项和待投递回报，再停旧服务、备份、同步切换前后端。启动入口会执行 `alembic upgrade head`。不要改写存量工作流的版本号来强制重放。

- [v2.14 委派迁移](../../apps/server/migrations/platform_versions/t20261222_task_discovery.py)移除子任务工作键索引，保留根请求唯一性。原有发布版本默认关闭共享，需要作者显式开启并发布。
- [v2.15 人工介入迁移](../../apps/server/migrations/platform_versions/u20261222_human_actions.py)增加单次审批，将旧的已知悉标记迁到独立时间字段，保留真实回执。回退需恢复切换前备份。旧客户端的问答格式已移除，打开中的页面需刷新。
- [v2.16 操作迁移](../../apps/server/migrations/platform_versions/v20261222_effects.py)将原摘要保留为 `effect_ref`。过去未保存完整参数的文件和命令记录缺少 `request_ref`，只能查重，不能用于精确重放。旧操作不会自动绑定查证工具。回退需恢复备份。
- [v2.17 发布迁移](../../apps/server/migrations/platform_versions/w20261222_publication.py)将名称和描述统一到草稿，保留旧版本及历史任务。旧试跑只能查看，重新开窗验证。线上对话以最后一次主任务为基准，没有版本证据的旧窗口先提示确认。客户端与 API 应同时切换，旧发布参数、`creator` 和 `draft:` 路径已停用。
- [v2.18 创建流程迁移](../../apps/server/migrations/platform_versions/x20261222_trial_card.py)只增加可空的 `conversation.trial_card_id`，不追溯关联旧卡。新稿的 `tools` 默认空列表，已有显式配置和发布版本保持原样。v2.19 启动时加载内置 `agent-creator` v11，保留历史绑定，无新增数据库迁移。创建能力引导仅在默认助手有可信创建权限时加入，不覆盖管理员自定义提示词。

**从未固定 MCP 修订的早期版本升级时，涉及的旧发布会下架。** 旧版本没有固定获准的连接与工具目录，迁移保留草稿、历史和配置，不替作者确认当前服务。作者需测试连接，核对账号与可调用工具，重新试运行并发布。全量与按需两种模式均须检测成功且目录非空才可绑定。若凭据、地址或工具定义改变，先重新检测，再试跑和发布。默认助手仍支持未检测的个人全量连接。管理员已保存的提示词继续生效，请检查自定义的改稿和发布说明。

## v2.21 备份撤权与协作信息共享

[迁移](../../apps/server/migrations/platform_versions/z20261222_sharing_closed.py)只增加可空的 `task.sharing_closed_at`。切换前排空任务，切换后刷新浏览器。普通升级保留现有 MCP 授权。还原旧备份请先按[恢复流程](#离线还原后重置-mcp-授权)处理。

| 操作 | 客户端与服务端约定 |
| --- | --- |
| 选择文件 | `GET /api/conversations/{id}/inputs?delegable=true` 返回可选的上传和已获权的历史文件。缺省仍只列上传。选择只控制原文件的转交，主助手仍可读取本对话文件 |
| 发送消息 | `POST /api/conversations/{id}/runs` 可带 `delegable_file_ids`，最多 100 项，缺省不允许转交对话文件。按集合核对重发，沿用请求号但改变范围返回 409。出现不可用文件整次拒绝，不启动任务 |
| 交付与续聊 | 子任务收到的文件编号不可继续转交。本次新领取的成果按 `can_delegate` 判断。续聊或创建分支后，重新选择允许转交的文件。若借用的来源失效，旧分支和已受理任务也要复核原始领取关系 |
| 提交回答 | `POST /api/tasks/{id}/answers` 保留原 `pause_id` 和 `call_id`。只有带 `shared: true` 的问题卡才接受 `answer.share_answer: true`，缺省为私有。共享状态变化后，旧确认返回 409，请刷新后作答 |

回答内容仍交给 Harness 的 `ask_user_result` 校验，Pydantic AI 的 `DeferredToolRequests.build_results` 按调用号恢复。共享选择留在本地业务事务中。私有答复和带文字的审批拒绝会关闭对其他分支的交付。等待领取的协作者收到 `TASK_UNAVAILABLE`，原委派方仍可领取。关闭的任务无法再发起共享委派。平台无法撤回已发出的文字、下载或重新生成的副本。

### 验收方法

- [旧备份还原](../../scripts/acceptance/restore.py)用两个账号验证普通重启保留授权，备份后撤权再还原，旧确认与旧授权编号均不可用。重新检测、试跑、发布和授权后只派发一次。[回滚测试](../../apps/server/tests/test_restore_access.py)另覆盖备份前已撤权、只有预览未确认以及连接解密失败。
- [分支与文件](../../apps/server/tests/test_history_branches.py)覆盖跨对话混选、请求重发、续聊和历史分支。[共享结果](../../apps/server/tests/test_shared_tasks.py)验证撤权后旧分支不得再次转交借用件。[BoxLite 验收](../../scripts/acceptance/sandbox_delivery.py)把报价单和底价表放在同一对话，只转交报价单，分别核对子模型请求和虚拟机的 `/inputs`。
- [协作恢复](../../scripts/acceptance/collaboration.py)让两条分支等待同一份报告，分别验证允许共享和默认私有。重启服务后，原委派方仍可领取，其他分支遵循用户的选择。另测回答事务回滚、重复提交、迟到的领取、私有下级和审批拒绝理由。

### 2026-12-22 本地复验记录

- [真实模型自主协作对照](live-reuse-20261222.md)单独使用 `deepseek-flash` 完成两轮共 18 场测量。检验助手在决策前是否看到已有工作、实际复用与查询次数、独立复核和私有答复。复跑[协作对照脚本](../../scripts/acceptance/README.md#真实模型)会产生真实模型用量。
- `make check`、前端生产构建、后端 634 项测试和前端 502 项测试通过。补强模型可见文件标记断言后，48 项专项测试通过。三个改动的服务验收脚本另行通过 Pyright。
- 使用临时 PostgreSQL，分组跑完 `make test-platform-recovery` 中的两项升级检查和 18 份服务验收脚本。协作验收六个场景均通过。使用本机镜像和 KVM 跑完 `make test-sandbox` 的 18 个场景及 `make test-restore` 的双账号还原，旧授权无法继续派发。
- 使用构建后的前端、两个临时账号和脚本模型做浏览器验收。首轮只勾选报价单，保留默认私有回答，子任务收到一个文件且关闭共享。第二轮不选文件，明确允许共享回答，子任务收到零个文件且保留共享。两轮原委派方都成功领取。未调用付费模型，未对现有业务数据执行还原。

## v2.20 个人连接与委派边界

[数据库迁移](../../apps/server/migrations/platform_versions/y20261222_mcp_access.py)创建个人授权表。已有发布版本不自动给其他用户授权。启动时更新内置创建指引至 v12。先排空旧工作流，再按上面的切换流程升级。不要在同一队列混跑仍会借用作者账号的旧服务。

- 使用者在智能体广场或对话中点击「管理 MCP 授权」。若没有匹配项，先在 MCP 页面核对连接、传输与加载方式，使用自己的凭据测试工具。若作者的试跑连接失效，需由作者重新检测、试跑和发布。
- `GET /api/agents/{agent_id}/mcp-access` 返回工具摘要和确认值。用户确认后用 `PUT` 提交 `version_id` 和 `confirmation`。用 `DELETE` 加查询参数 `grant_id` 撤销。未经授权的任务返回 403。连接或确认过期时重新预览。
- [双账号测试](../../apps/server/tests/test_mcp_runtime.py)通过本地 MCP 端点核对实际请求头。[服务验收](../../scripts/acceptance/mcp_recovery.py)用临时 PostgreSQL、DBOS 和脚本模型验证未授权拒绝、确认、单次调用和撤销，另覆盖 worker 故障恢复。[共享任务测试](../../apps/server/tests/test_shared_tasks.py)验证撤销后拒绝已借用文件的再次挂载和向下转交。

### 个人授权实测（2026-12-22）

- **代码与服务**　`make check` 和前端生产构建通过。后端全量 621 项通过，另增加两项异常回放用例，包含新用例的定向复测 74 项通过。前端 497 项通过。数据库升级、协作、上下文、MCP 恢复和回执查证脚本通过，本机 BoxLite 验收通过 17 个场景。
- [真实模型验收](../../scripts/acceptance/live_access.py)用 `uv run --directory apps/server --locked python ../../scripts/acceptance/live_access.py --live` 单独运行。需要 Chat Completions 模型配置，会产生模型用量。使用临时数据库、两个测试账号和本机 MCP 服务。最后一轮 `deepseek-flash` 共 11 次请求，输入 27,285 tokens，其中 24,192 命中缓存，输出 667。作者试跑和使用者委派各查一次订单，服务按请求凭据确认实际账号。父请求中可见的偏好、私人文件名和主助手专用工具均未进入子请求，父任务收到了使用者的凭证。未授权和撤权后都返回 403，模型和工具调用均为零，重放旧确认返回 409。
- **浏览器验收**使用构建后的前端、脚本模型和本机 MCP。首次被拒保留草稿，在原对话授权后错误提示消失，草稿等用户手动提交。审批期间撤权后再批准，任务提示授权失效。重新授权、提交新任务并单次批准后取得回执。两次任务合计只派发一次。
- [人工介入验收](../../scripts/acceptance/human_interaction.py)覆盖已收到回执、仍在等答复时停用连接。恢复时没有向模型发送回执，也没有重复派发或交付结果。[运行时测试](../../apps/server/tests/test_runtime_policies.py)验证 DBOS 重放时保留错误类型和公开提示。

## v2.19 创建引导与失败后继续

[真实模型前后对照](live-authoring-20261222.md#v219-复测) · [平台边界](../architecture/agent-platform-v2.md#在默认对话里创建智能体)

发布范围固定为所有平台用户，任务复用是单独的选项。缺少当前候选的成功试跑时，请求发布核对卡会得到试运行卡。任务失败前已保存的草稿可在同对话下一次请求中定位。复验沿用下方服务脚本，另覆盖两种复用设置、无成功试跑、跨会话隔离和已归档草稿。

## v2.18 对话创建智能体验收

[架构和职责](../architecture/agent-platform-v2.md#在默认对话里创建智能体) · [原始调研](../research/agent-authoring-20261221.md) · [服务脚本](../../scripts/acceptance/agent_authoring.py) · [真实模型验收与发布范围误判](live-authoring-20261222.md)

在根目录运行 `uv run --directory apps/server --locked python ../../scripts/acceptance/agent_authoring.py`，也可随 `./scripts/acceptance/recovery.sh` 运行。使用临时 PostgreSQL、真实 HTTP 服务和 DBOS。本地脚本模型按预设顺序请求工具，可以验证权限、数据、重放和界面，无法衡量真实模型理解任意表述的准确率。

| 验收项 | 检查方法 |
| --- | --- |
| 创建和修改 | 从默认对话发起，自然语言触发按需加载。核对同一 ID 只有指令变化，样例没有写进定义。比较调试页与模型实收的短回执，确认草稿正文和建议样例只在卡片展开 |
| 私有试跑 | 用四个同号请求提交一次样例。检查新建一个对话和一个根任务。另一账号和过期修订均被拒绝。样例要求擅自改稿，实际调用被拦截。只有作者提交的内容进入这次试跑 |
| 中断恢复 | 在追问时停止临时 API，强制停止并重启临时 PostgreSQL，恢复卡片与原问题。重复提交返回原任务。回答后可看到原始结果，发送“确认发布”只生成核对卡 |
| 发布和副作用 | 选择成功样例，核对模型、工具使用和共享范围。失败和结果未知的调用单列。重试样例会开新对话，如有回执未知，先去目标系统核实。作者确认后核对线上版本与原候选一致 |

本轮 Chromium 验收从新建分区报价助手开始。在输入框写好“只把东区报价改成 12 元”，再点「对话修改」，检查目标和原文都保留。用修改过的样例试跑，刷新后回答追问。390 像素宽度下先取消再确认，只有确认发出发布请求。另一轮在试跑中切到分支，确认继承卡片只读。回到原对话停止试跑，再次提交成功。两轮均核对了数据库中的发布版本及所选 `accepted_trial_task_id`。

2026-12-22 本地复验通过 `make check`、`make test`（611 项后端、496 项前端）、`make test-platform-recovery`、`make test-sandbox` 和 `make test-restore`。调整调试投影和失败调用提示后另跑创建、发布两个服务脚本，均通过。上述脚本未迁移业务库或调用付费模型。

同日另用真实模型验证对话创建流程。两次发布都绑定了作者选定的成功试跑，但助手多次把关闭任务复用解释为仅作者能用。**发布后所有平台用户都可使用**，请以确认弹窗为准。模型对换货分单规则也出现了误判，见[试跑对照](live-authoring-20261222.md)。

## v2.17 发布和版本验收

[架构和职责](../architecture/agent-platform-v2.md#智能体怎样从草稿变成线上版本) · [原始调研](../research/agent-publication-20261221.md)

从仓库根目录运行 `./scripts/acceptance/recovery.sh`。若只复查发布流程，用 `uv run --directory apps/server --locked python ../../scripts/acceptance/agent_publication.py`。脚本启动临时 PostgreSQL、实际 API、DBOS 和本地模型替身，包含停止和重新启动临时数据库的故障演练。

| 场景 | 验收依据 |
| --- | --- |
| 存稿与入队回滚 | [平台测试](../../apps/server/tests/test_platform.py)验证入队失败不留下候选、试跑绑定或 Task。网页与[助手改稿](../../apps/server/tests/test_agent_authoring.py)互相识别过期修订 |
| 确认发布 | [两账号服务验收](../../scripts/acceptance/agent_publication.py)核对字面量双大括号、手动 Skill、两次示例共用一个版本、四个并发确认只有一条发布依据。不同示例、资料变化或原窗口过期均不能替换确认 |
| 继续对话 | 发布 V2 时 V1 正在追问。重启应用和数据库后用 V1 回答，重发原请求返回同一任务。旧窗口、历史分支和过期确认被拦截。比较同意沿用资料和另开空白对话的模型输入 |
| 撤权 | [MCP 服务验收](../../scripts/acceptance/mcp_recovery.py)轮换凭据并重新检测，原版受理失败，重新试跑发布后可用。[跨分支用例](../../apps/server/tests/test_shared_tasks.py)验证 Skill 停用、连接和参数目录变动后不能借旧共享关系领取结果 |
| 网页操作 | 临时实例使用两次成功示例，手动选择较早的一条，直接查询 PostgreSQL 核对 `accepted_trial_task_id`。在旧对话同意升级，确认同屏依次显示两版的回复 |

### 2026-12-22 本地复验

- `make check`、`make test` 通过，后端 603 项，前端 77 个文件共 482 项。旧试跑窗口的技能菜单调整后，另跑能力、发布和提示词测试 28 项通过。
- `make test-platform-recovery`、`make test-sandbox`、`make test-restore` 通过。覆盖迁移、DBOS 接管、发布、协作、两种 MCP 加载模式、BoxLite 虚机和离线还原。
- Chromium 中用两个试跑样例选择较早的一条发布，核对版本表和任务记录一致。另一轮从升级提示新建空白对话，数据库中记忆开关关闭，模型输入中没有旧对话、试跑样例和预置记忆。再次打开失效试跑，技能菜单返回空列表，原答复仍可查看。
- 使用隔离账号、本地脚本模型和临时数据库。没有调用付费模型，也没有迁移或部署现有服务。

## v2.16 工具执行验收

### 配置 MCP 回执查证

普通 MCP 服务无需改动。以下是 OrchMesh 与接收方的**可选约定**，没有相应能力时保留默认空配置。管理员需确认查询只读、按原账号隔离，且记录与实际业务提交一致。不要依据工具描述或工具自报的幂等性启用。

```dotenv
ORCHMESH_MCP_RECEIPT_TOOLS={"https://tools.example.org/mcp":{"create_ticket":"lookup_receipt"}}
```

1. 映射按完整 URL 和远端原始工具名匹配。平台把 `lookup_receipt` 从模型工具中移除，`create_ticket` 仍需正常授权。派发时通过 SDK 的 `metadata` 传递 `_meta["orchmesh.dev/operation"]`。接收方应将这个操作号与原请求、业务结果一起持久保存。
2. 如果工具报错、丢失响应，或重放遇到只有意图的记录，平台按原连接调用 `lookup_receipt(operation_id=原号)`。每次进入查证路径只读一次，限时 15 秒。中途再次崩溃时可能重新查询。没有定时轮询、自动补发或通过此接口发起新写入的功能。
3. 查询返回结构化对象，字段为 `state="committed"`、`operation_id`、`tool="create_ticket"`、`request_hash` 和非空值 `result`。平台对照操作号、工具名和完整参数摘要，并重新检查连接授权。匹配后从 `result` 还原原调用，回执标记 `via_lookup=true`。查不到、超时、身份不符或授权失效时转人工核实。

接收方可按以下方式计算 `request_hash`。使用原写工具实际收到的参数对象，保留 JSON 的类型，避免补默认值或改变数字表示。

```python
import hashlib
import json

def request_hash(args: dict) -> str:
    canonical = json.dumps([args], sort_keys=True, ensure_ascii=False,
                           separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
```

### 故障复验

| 验收入口 | 必须看到的结果 |
| --- | --- |
| [站内事务](../../scripts/acceptance/local_effects.py) | 强制在提交回执时失败。偏好、草稿、委派和 DBOS 子工作流一并回滚。解除故障后只运行一个子任务 |
| [跨输出工具的重复调用](../../scripts/acceptance/delivery_recovery.py) | 同一响应中两次写入复用编号，中间夹着交付工具。整批拒绝，登记和远端请求均为零 |
| [MCP 查询实验](../../scripts/acceptance/remote_receipts.py) | 接收方已写入、工作进程尚未记回执时强停。恢复后一次写入、一次只读查证。另测查无记录、错号、错工具、参数不符、查证失败及途中撤权 |
| [普通 MCP](../../scripts/acceptance/mcp_recovery.py) 和 [SDK 输入续交](../../apps/server/tests/test_mcp_continuation.py) | 先提交后报错、超大答复、含空字符的答复、要求续交输入均不能再次写入 |
| [真实 BoxLite](../../scripts/acceptance/sandbox_recovery.py) | 文件版本不符时拒写。命令先写文件再以 7 退出，核实只有一处修改。超时或进程中断后不自动重发 |

运行时的职责和保证范围见[工具如何避免重复执行](../architecture/agent-platform-v2.md#工具如何避免重复执行)。服务验收使用一次性 PostgreSQL、DBOS、本机 MCP 和脚本模型。接入供应商前应另行验证其查证协议。

**2026-12-22 故障记录**

- `make check` 与 `make test` 通过，后端 591 项，前端 77 个文件共 470 项。区分原操作未知与后续请求未执行后，另复跑 61 项相关测试及 HTTP、SSE 服务验收，均通过。未调用付费模型或外部业务系统。
- `make test-platform-recovery`、`make test-sandbox`、`make test-restore` 通过。模拟接收方先提交工单，再中断工作进程。恢复后按原号查回凭证，接收方总计收到一次写请求、一次查证请求。查证中途撤权的场景未公开原回执。
- [单独中断 PostgreSQL](../../scripts/acceptance/database_recovery.py)时，重连后提交的答复本次用时 59.39 秒才完成。若 DBOS 3.9 的监听连接错过即时通知，会在约 60 秒的周期中复查持久消息。它不保证所有恢复都能在 60 秒内结束。答复只结算一次，数据库离线时已收到的模型响应也没有导致第二次请求。
- 真实 BoxLite 下，命令退出码为 7，退出前的文件变更仍然存在。工作进程在命令中途退出时，原操作进入人工核实，未按新调用编号重复写入。

## v2.15 人工介入验收

**上线前检查 MCP 配置。** 默认执行外部 MCP 工具前需要任务所有者批准。允许访问某个网络来源不会免除审批。仅当指定服务的原始工具在所有账户和参数下都适合免审时才配置 `ORCHMESH_MCP_TRUSTED_TOOLS`。工具描述、自报只读和用户在聊天中说“同意”都无法跳过审批。批准页完整展示模型传入的参数，凭据请保存在连接配置中。

**客户端约定。** 从会话快照和事件的 `pending_actions` 按任务读取卡片，或读取任务详情的 `actions`。提交到 `POST /api/tasks/{task_id}/answers`，携带卡片原有的 `pause_id`、`call_id` 和 `answer`。由服务端恢复任务。遇到 409 后重读当前卡片，422 时核对答复类型和原题。独立的 `notices` 只供查看，不产生按钮。

| 答复用途 | `answer` 示例 |
| --- | --- |
| 回答问题 | `{"kind":"question","answers":[{"id":"city","selected":["East"]}]}` |
| 允许这一次 | `{"kind":"approval","approved":true}` |
| 拒绝，可说明原因 | `{"kind":"approval","approved":false,"reason":"只准备草稿"}` |
| 知悉结果未知 | `{"kind":"review","acknowledge":true}` |

[运行规则](../architecture/agent-platform-v2.md#人工介入和恢复)对应下列验证。服务用临时 PostgreSQL、DBOS、本机 MCP 和脚本模型，覆盖重放和真实 HTTP 交互。真实模型如何措辞和选择工具需另测。

| 入口 | 核对内容 |
| --- | --- |
| [审批边界](../../apps/server/tests/test_human_actions.py) | 越权、换参数和编号、不可展示参数、核对工具期间过期、派发前停止、重复派发 |
| [迟到回执](../../apps/server/tests/test_late_receipts.py) | 知悉、停止和过期后回执到达，原有答复及任务结局不变 |
| [服务验收](../../scripts/acceptance/human_interaction.py) | 混合提问和审批、并发答复、拒绝、撤权、过期、停止、批准后进程和数据库重启、丢失回执后的提醒。已纳入 `make test-platform-recovery` |
| [迁移](../../scripts/acceptance/migration.py) | 同一任务下已知悉、尚无回执、真实回执三种记录同时存在，升级后各自保持语义 |

**2026-12-22 本机结果**

- `make check`、`make test` 通过。后端 568 项，前端 470 项。另在审批过期检查调整后复跑审批、迟到回执及 MCP 相关测试，29 项通过。
- `make test-platform-recovery`、`make test-sandbox`、`make test-restore` 通过。最后单独重跑迁移、人工介入及 MCP 恢复脚本。批准后重启只派发一次，等同批回答和核对远端工具期间过期均未派发。停止等待中的工作流时 DBOS 偶尔记录 `DBOSAwaitedWorkflowCancelledError`，任务正常进入取消终态。
- Chromium 以 390 像素宽度连接临时服务。在同批审批和提问中先拒绝并填写原因，刷新后只剩原题。回答后任务完成，两次提交均返回 200，远端操作数为零。另用模拟 API 检查 320、390、1366 像素宽度下的卡片和提交内容。

## v2.14 多智能体协作验收

[运行规则](../architecture/agent-platform-v2.md#创建等待领取是三种关系)对应下列测试。服务验收使用临时 PostgreSQL、DBOS 和本地脚本模型。它能复现工具顺序和故障窗口，不能衡量真实模型选择复用的准确率。

| 入口 | 核对内容 |
| --- | --- |
| [共享授权与重放](../../apps/server/tests/test_shared_tasks.py) | 相同私有任务独立创建，跨根、自己和祖先不可加入。同标题不同原文可直接委派，重放保持原任务编号。换版本、下架和未知操作分别检查 |
| [等待组合](../../apps/server/tests/test_wait_graph.py) | 任一完成有出口时允许等待，全部完成产生闭环时拒绝。混合等待、父子收尾和取消确认分别检查 |
| [协作服务](../../scripts/acceptance/collaboration.py) | 单名额下发现、加入、自动等待，两次中断前后保持相同领取结果。双名额下并发同一共享请求，只执行一次。分别停止创建方和复用方 |
| [交付恢复](../../scripts/acceptance/delivery_recovery.py) | 同批状态等待、按路径领取和过大字段读取，重启后按原调用号分别返回。无效交付不授予文件，也不重发外部操作 |
| [分支停止界面](../../apps/web/src/features/observation/ConversationDetails.test.tsx) | 预览创建树、仍会执行的工作和可能缺少交付的调用方。提交任务号，失败可重试 |

[检查与验收脚本](../../scripts/acceptance/README.md)覆盖上述入口。其中 `./scripts/acceptance/sandbox.sh` 另验 gVisor 文件交付与还原。付费真实模型和浏览器操作单列验收。下文的旧版本数据保留原测试条件。

### 2026-12-22 本地复验

- **代码与接口**　`make check` 通过。后端全量运行通过 558 项，随后补充了相同共享任务失败后的重做限制，以及[跨任务回读时重新核对授权](../../apps/server/tests/test_evidence.py)两项测试，均通过定向复验。最终收集到 560 项。前端生产构建以及 77 个测试文件的 460 项用例通过。
- **服务与沙盒**　`make test-platform-recovery`、`make test-sandbox` 和 `make test-restore` 通过。补充的过大字段场景单独重跑交付恢复脚本，通过了同批等待和领取、重启后按原调用号请求缩小读取范围、外部调用只派发一次的检查。
- **浏览器**　使用本机 Chromium、临时管理员与独立数据库。两条分支共享同一项等待用户回答的工作。在创建方打开停止预览，列出该分支和共享子任务。退出预览，改为停止复用方。页面与服务查询均显示只有复用方已停止，根任务、创建方和共享子任务继续等待。另核对编辑页的共享说明，以及任务详情和时间线的等待标签。
- **后续补测**　本轮使用脚本模型。v2.21 另做了[真实模型的任务发现、复用和隐私检查](live-reuse-20261222.md)。

## 工具执行与故障恢复验收

v2.13 落实[工具副作用调研](../research/tool-effects-20261221.md)的通用防重部分，沿用现有操作表、核实待办与 DBOS 通知。普通 MCP 暂无可信的只读分类，派发后报错的查询也可能要求核实。知悉只允许任务继续，不能授权重发。请先在接收方核对实际记录。此版本没有接收方专用查单接口。

- [MCP 服务验收](../../scripts/acceptance/mcp_recovery.py)使用脚本模型、真实本地 MCP、临时 PostgreSQL 和 DBOS。服务先写入再报错，模型换调用号再次请求，修复前实际写入两次。修复后用户知悉、换号、同一对话发起新任务，合计只写入一次。超大回执测试也只派发一次，未保存超限正文。
- [协作图验收](../../apps/server/tests/test_mcp_observation.py)分别检查跨步骤复用模型调用号时的进行中、完成、失败和结果未知。投影为每次出现分配独立显示编号，保留原始会话和待办号。
- [协作边界](../../apps/server/tests/test_async_collaboration.py)覆盖同连接改名、不同连接与不同参数。[偏好写入](../../apps/server/tests/test_preferences.py)检查未决期间不写入新偏好，仍可取回旧回执。

## 上下文与长期记忆验收

### v2.11 结构化交付的业务约束

[规则与采购单示例](../architecture/agent-platform-v2.md#结构化数据怎样进入计算) · [真实模型对照与复现步骤](live-calculation-20261222.md)

- [声明测试](../../apps/server/tests/test_result_schema.py)检查字段、严格类型、数值上下限、十进制步长、重复行键、复用冲突和摘要。只允许结构化委派填写 `result_schema`。缺失或规则非法时，先纠正委派参数，尚未产生子任务。
- [结算测试](../../apps/server/tests/test_schema_settlement.py)覆盖 MCP、授权输入、`present`、迟到回执和延迟结算。收到失败状态须停止使用这份数据。核对错误路径、父任务声明和授权来源，不能靠放宽规则或补写缺省值继续计算。
- `make test-platform-recovery` 的[强停恢复](../../scripts/acceptance/delivery_recovery.py)核对冻结声明、原始回执、文件和规则摘要。第二份单据只在第 100 条出现类型错误，父助手只读第 48 条也不能拿到文件。该验收使用确定性模型替身。真实模型脚本另需本地 KVM、镜像、可用模型配置和付费授权。

### v2.10 委派时指定交付类型

[执行设计](../architecture/agent-platform-v2.md#子任务如何直接交付原件) · [真实模型对照](live-contracts-20261222.md)

- `make test-platform-recovery` 包含[强停恢复](../../scripts/acceptance/delivery_recovery.py)。结构化回执已经入库，子助手尚未完成时强停服务。重启后故意让模型先发错误文字，确认同一引用可继续交付，只有一次外部派发。
- `make test-sandbox` 包含[文件交付](../../scripts/acceptance/sandbox_delivery.py)。子任务通过 `present` 提交后选择原件，父任务领取前无权查看，领取后在自己的 VM 中只读使用。
- [交付约束测试](../../apps/server/tests/test_delivery_contract.py)覆盖无来源能力、暂停后的迟到回执、延迟结算、结构化格式、字段精度和只发布选中的原件。模型拒绝交付或结果不符合要求时，先检查子任务状态和错误，不能将失败当作空的成功报告。

### v2.9 子任务直接交付

[原件交付设计](../architecture/agent-platform-v2.md#子任务如何直接交付原件) · [真实模型复测](live-delivery-20261222.md)

- [接管验收](../../scripts/acceptance/delivery_recovery.py)在子任务已经获得结构化回执、尚未选择交付时强停服务。恢复后选择原引用，父任务按 JSON 路径领取，下载文件比对 SHA-256 与原始数据。该项已加入 `make test-platform-recovery`。
- [交付与领取测试](../../apps/server/tests/test_child_delivery.py)和[文件校验](../../apps/server/tests/test_delivery_files.py)覆盖事务回滚、伪造引用、授权变更、取消、二进制、路径、摘要、行号和 JSON 类型。使用 `get_task_result` 无需启动新虚拟机。
- 短台账两组最终对照中，父助手的领取次数从 5 降至 2。首次试验及没有原件的纯文本对照另列，不能将特定场景的 token 降幅外推到所有委派。

### v2.8 跨任务原件和主动召回

[真实模型复测](live-recall-20261222.md)使用重构前 v2.7 工作区和 v2.8，重新跑了两组 22 轮长对话。能核对来源的命中从 11/20 升至 20/20。其中五类跨轮追问从 1/10 升至 10/10。两组主流程总 token 增加 8.0%。跨轮追问本身减少 1.5%。用量包含父子任务，按供应商返回的 usage 计算。

- [窗口验收](../../scripts/acceptance/context_window.py)省略 12 条历史后，在第一次请求中自动找回早期要求，再用显式检索核实。另一对话的同名资料没有混入。偏好和历史依据使用独立的数据标记。等待重启和同轮关闭偏好后都不再附加。
- [来源与撤权](../../apps/server/tests/test_evidence.py)验证授权过期、错误分支、未领取结果、工具修订、输入和技能版本。后台只查业务记录与 Harness 分支，查询不连接第三方工具。
- [MCP 故障恢复](../../scripts/acceptance/mcp_recovery.py)用 14.8 万字符的本地回执测试中间位置取证、换任务自动定位及显式翻页，核对原操作次数。普通问候不需要旧回执。
- [52 轮短对话](../../scripts/acceptance/history_cost.py)中，104 条原始消息仍完整。DBOS 的 `read_turn` 序列化输出合计 315,284 字符，最大 8,680。单任务 `DBOS.getResult` 合计 172,636 字符，最大 3,324。祖先 ID 增加了输入快照体积。数据读取和模型 token 需分别评估。

### 历史基线 v2.6 到 v2.7

[第一次真实模型对照](live-context-20261222.md)中，v2.7 总 token 减少 31.4%，关键问题命中从 20/20 降到 11/20。下方记录该次改造当时的确定性测试，运行当前代码会得到当前版本的结果。

2026-12-22 · [独立双轴审查](runtime-review-20261222.md) · [设计与边界](../architecture/agent-platform-v2.md#每次实际发给模型什么)

对照使用提交 `e39b621` 和当时的 v2.7 工作区，锁定 Pydantic AI 2.83.0、Harness 0.83.0、DBOS 3.9.0。两次均启动独立 PostgreSQL、应用进程、DBOS 与 Harness，使用本地 OpenAI Chat Completions 协议的确定性模型替身。没有向外部模型发请求。以下命令在仓库根目录执行，导出目录只需包含被测版本的运行文件。

```sh
base=$(mktemp -d)
git archive e39b621 apps/server scripts/acceptance tools/skill-import deploy | tar -x -C "$base"
uv run --directory apps/server --locked python ../../scripts/acceptance/context_window.py --baseline "$base"
```

| 相同场景 | v2.6 | v2.7 |
| --- | --- | --- |
| 5 个连续任务各读取 200 行 Skill，再发送收尾问题 | 11 次请求，合计 337,458 字节 | 11 次请求，合计 81,504 字节，减少 75.8% |
| 长工具回执 | 每份发送 13,451 字符，收尾时仍有 2 份旧读取 | 每份只发送约 1,356 字符的预览与引用，原件仍有 13,451 字符，跨任务重复发送 0 份 |
| 旧报价约束 | 裁去 10 条历史，无回查工具 | 裁去 12 条历史后，查回本分支的 731 元，没有混入别的对话中同关键词的 992 元 |
| 用户偏好 | 进入系统提示。开关测试后原始会话中有 3 条带测试标记的记录 | 只在用户资料区出现。Harness 存档中测试标记为 0 条 |
| 等待重启、同轮调用工具间关闭开关 | 等待后生效。同轮仍带偏好 | 两种情况下下一次请求均未再附带偏好 |

**本地验证**　`make check`、`make test`、`make test-platform-recovery` 通过，包含生产构建、API 漂移、391 项后端测试、77 个前端测试文件的 452 项测试。6 个改动的验收脚本也单独通过 Pyright。`make test-sandbox test-restore` 使用本机 KVM、BoxLite 和临时镜像，验证工作区接管、命令超时、取消、交付与离线还原。上游遥测接口仍有弃用警告，构建仍提示部分分包超过 500 kB。页面使用 Vitest 和 jsdom 验证，未执行真实浏览器验收。

按每次 HTTP 的 `messages` 和 `tools` 紧凑 JSON 统计字节。实际节省随任务和工具变化。历史检索样例多用一次请求。测试脚本指定了工具调用，不代表真实模型会主动找回证据，也没有测量供应商计费或语义准确率。

- PostgreSQL 断线与应用进程接管后继续原有问题，数据库离线期间已收到的模型回答没有重复请求。额外用 FunctionModel 验证大回执与待答调用同批出现，保存会话再重建 Agent 后仍能读取原文中间证据，原工具仅执行一次。
- [上下文脚本](../../scripts/acceptance/context_window.py)与[并发写入脚本](../../scripts/acceptance/preference_writes.py)已加入 `make test-platform-recovery`。4 个独立任务写相同偏好，数据库只留 1 条用户条目和 4 份操作回执。并发手动创建和首次切换开关各测了 8 次。
- [协作验收](../../scripts/acceptance/collaboration.py)在等待和收到长结果预览时分别中断进程，接管后取回中间证据，领取只登记一次。完整报告仍在子任务。另测未获委派的任务无法翻页和文件独立分页。
- [MCP 验收](../../scripts/acceptance/mcp_recovery.py)使用真实本地 MCP 服务，14.8 万字符的回执从中部取证只派发一次，后续任务不再收到原件或读回工具。另测真实外部操作结果丢失、人工确认和禁止重复执行。
- `make benchmark-history` 使用 52 个连续短任务、104 条消息，最后一次模型输入保留全部问题。`read_turn` 的序列化输出合计 246,404 字符，最大 6,044。`DBOS.getResult` 合计 172,208，最大 3,320。标识和压缩率会影响每次结果。该测试不代表原始数据库或完整分支读取成本恒定。
- **运行限制**　只约束模型请求副本和继承快照。Harness 按原始分支保存和加载历史。大量大回执仍占数据库和读取内存。原文超过工具自身上限时不能靠分页恢复。发布前仍需在实际部署环境验证真实模型选择工具的效果。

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

- `make test-sandbox` 运行[真实虚拟机与进程接管](../../scripts/acceptance/sandbox_recovery.py)及[跨任务交付](../../scripts/acceptance/sandbox_delivery.py)。纯查阅 Skill 不开机。六个工具复用同一个非 root、默认离线环境，输入与技能只读。验证文本和二进制下载、分支隔离、等待释放 VM、回答后恢复文件、技能脚本修正。Worker 被杀后接回同一台可确认身份的 VM，文件只追加一次。命令中断且结果未知时进入核实。超时从 1 秒改为 8 秒后，原命令没有重发，也没有多开 VM。停止须确认退出。子任务只交付领取的文件，临时目录不可见。单名额下取消排队者后其他会话仍能使用该名额。旧虚拟机退出后，新 Task 可根据授权找回上一次的命令输出，回读不新建虚拟机。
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

当前证据覆盖单机重启、同一数据卷和备份还原，不覆盖多主机高可用、不可恢复的磁盘损坏或生产流量压力。记录过的结果可以重放，外部服务在收到请求后丢失回执仍有不确定性，无法保证远端恰好执行一次或模型只计费一次。

网页读取已单独连接公开页面。后续在临时环境完成了[百炼真实搜索与来源核查](production-acceptance-20261223.md#真实模型与网页)。部署时仍需单独核对搜索配置和返回的来源，聊天模型连通不代表已启用搜索。
