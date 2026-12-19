# OrchMesh 升级 DeepSeek Harness 后，下一步做什么

2026-12-17，基线 `9fe025b`。本地从 `0.2.1-rc.3` 升到 [DSH 0.3.0-rc.3](https://github.com/deepseek-ai/deepseek-harness/releases/tag/dsh-v0.3.0-rc.3)，它是 12 月 16 日发布的候选版。OrchMesh 直接组合官方插件，沿用 DBOS 调度、DSH 执行和 JSONL 存储。没有引入官方桌面应用的电脑操作、实验性自动续跑插件或额外队列。

## 这轮实施的三项改进

### 1. 跨版本恢复验收

在仓库根目录执行 `make test-dsh-upgrade`。需要本地已有当前运行时依赖、仓库提交 `9fe025b` 和 Linux 的 `timeout`、`cmp`。浅克隆缺少基线时先补齐历史。CI 的 [dsh-upgrade 作业](../../.github/workflows/check.yml)单独运行这项检查。

[验收脚本](https://github.com/ABClize/OrchMesh/blob/475e08f/scripts/acceptance/dsh-upgrade.sh)从指定提交取出旧版运行时、锁文件和写入脚本，在临时目录独立安装。旧进程写入，新进程恢复。脚本会拒绝两个版本相同的测试。下次调整兼容基线时，将脚本中的 `baseline` 更新为待验证的旧发布提交，并核对该版本的会话格式和测试入口。具体场景见下文验证边界。

### 2. MCP 工具按需加载

在 MCP 页面编辑 Streamable HTTP 连接，选择「按需加载」并保存。主助手和已绑定此连接的智能体在下次启动 Worker 时使用新设置。启用和授权范围沿用原有规则。工具少的服务可保留「全部加载」。旧配置和 SSE 均默认全部加载，SSE 不支持按需模式。

[连接配置](../../apps/server/src/orchmesh/platform/mcp.py)将 `tool_loading` 保存在已有加密配置中。按需模式下，模型先获得目录和 `mcp__<连接名>__load_tools`，选择工具后才收到相应参数定义。新 Worker 重新加载所需工具。「测试连接」始终查询完整清单。如果远端也提供名为 `load_tools` 的工具，页面会在测试后提示改用全部加载。

### 3. 任务时间线与状态面板

借鉴 DSH 的[任务时间线](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/experimental/timeline/README.zh.md)和[会话状态](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/client/ui-session-status/README.zh.md)，在「详情 → 执行过程」加入[折叠面板](../../apps/web/src/features/observation/TaskTimeline.tsx)。进度按本次请求及其子任务的实际完成数统计，失败和停止单独显示。优先提示等待回答、等待消息和失败的其他任务。

展开可切换协作任务并查看当前任务的模型回复、工具调用和异常。默认显示已加载记录中的最近六项，按原始事件顺序排列。点选会定位到对应会话中的具体记录。分页未读完时有提示，沿用原有的「加载更多」。面板复用已有任务图和会话记录，不额外轮询。

沙盒的重构与选型单独安排。

## PostgreSQL 与 DBOS 故障接管

运行 `make test-platform-recovery`。需要 Docker、当前任务镜像、已锁定的依赖和包含基线提交的 Git 历史。CI 在 `dsh-upgrade` 作业内构建镜像后运行。脚本使用随机端口、临时目录、临时管理员和独立的 PostgreSQL 16.10 容器。数据库容器在两次故障间保留原卷，脚本退出时清除。未对开发数据库执行停止或重启。

[平台验收脚本](../../scripts/acceptance/platform_recovery.py) 使用旧提交的服务端源码与 DSH 运行时写入，用当前版本恢复。两端共用相同的 Python 依赖锁、DBOS 3.3.0 和当前任务镜像，DSH helper 随各自的运行时挂载。模型由本地测试服务按步骤回应，API、DBOS、A2A、DSH、MCP、PostgreSQL 和容器均实际运行。

| 故障注入时机 | 恢复后核对的证据 |
| --- | --- |
| 旧版主助手通过 A2A 委派并等待，子任务已经调用 MCP 写入文件，正在等用户回答。此时子任务还没有完成第一个 DBOS 步骤。强制结束 API 进程并强制停止 PostgreSQL。 | 原卷重启后，新版 API 重新领取两条工作流。任务 ID、会话 ID、事件起点、子任务 A2A ID 和待答问题一致。原委派请求再提交仍返回同一个主任务。 |
| 新版子任务已保存 `run_session`、`publish` 和等待计时用的 `DBOS.sleep`。再次强制结束 API 和 PostgreSQL。 | 第二次接管后继续等待同一问题，依赖关系仍在。重复提交相同回答，数据库仅一条回答。原检查点的 ID、内容和完成时间保持一致。 |
| 完成与清理 | 父子工作流各领取三次，均为 `SUCCESS`。只创建一个子任务。父任务调用 `get_task_result` 取得子任务结果，并用 DSH `read` 读回故障前写入工作目录的随机值。MCP 外部文件只追加一行，依赖清空，任务容器回收。 |

**首次演练暴露的兼容性问题。** 子任务已经完成，主助手仍会因 SSH 协议不匹配失败。旧容器挂载的 helper 只接受协议 2，新 Worker 使用协议 3。无技能的对照任务可以正常恢复。[任务容器复用逻辑](https://github.com/ABClize/OrchMesh/blob/475e08f/apps/server/src/orchmesh/platform/sandbox.py)现在先核对任务标签、工作目录标识和可写挂载，再核对 helper 摘要。摘要不同或旧容器缺少摘要时，按容器 ID 替换已确认归属的临时容器。工作目录和会话仍保存在宿主机，容器内临时文件和临时安装的软件不会保留。选型及隔离策略不变。

**覆盖范围。** 这验证了同机、原数据卷和会话目录保留时的冷重启接管。没有模拟主从切换、数据卷丢失或跨主机迁移。MCP 写入在提问前已有结果记录，不能据此推断外部服务完成写入但 Worker 尚未记录结果时也能保证只写一次。

## 真实模型对照

用本机配置的 `deepseek-flash` 和默认推理设置运行[对照脚本](https://github.com/ABClize/OrchMesh/blob/475e08f/scripts/acceptance/mcp_benchmark.py)。`make benchmark-mcp` 会产生模型用量，未加入 CI。每次使用全新 Worker 和会话，连接[本机临时 MCP 目录](https://github.com/ABClize/OrchMesh/blob/475e08f/scripts/acceptance/mcp-catalog.mjs)。模型收到同一个运单查询任务，必须调用正确的查询工具一次，并准确返回随机生成的回执码。没有发送用户会话或真实业务数据。

每组 6 对，按轮次交替先后顺序。共 24 个正式任务、60 次模型调用，均成功。另有 2 个预跑任务用于确认接线和用量字段，未计入统计。下表各列独立取中位数，逐次数据见 [CSV](mcp-benchmark-20261217.csv)。

| 工具数 | 模式 | 调用次数 | 首次输入 token | 全程 token | 缓存读取 | 非缓存输入 | 输出 | 首次业务调用 | 完成耗时 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 全部 | 2 | 1,056 | 2,244.5 | 1,792 | 392.5 | 60.5 | 1.22 秒 | 1.75 秒 |
| 1 | 按需 | 3 | 1,008 | 3,789 | 3,072 | 608 | 109.5 | 1.70 秒 | 2.63 秒 |
| 30 | 全部 | 2 | 7,320 | 14,772 | 14,336 | 376 | 60 | 1.28 秒 | 1.87 秒 |
| 30 | 按需 | 3 | 1,977 | 6,698 | 6,016 | 571.5 | 110.5 | 1.85 秒 | 2.40 秒 |

从 Worker 启动前开始计时，首次业务调用以本地 MCP 服务收到正确查询为准，完成以 Worker 返回结果为准。用量取 DSH 的模型响应记录，含缓存读取。全程 token 对每个任务的全部模型请求求和，同一段历史可能被计算多次。正式样本共 165,015 token，缓存读取占 149,632。前缀高度重复，包含预跑后的缓存影响。

**选择建议。** 30 个工具且只用其中一个时，按需加载把首次输入减少 73.0%，全程 token 减少 54.7%，但多一次模型调用，完成慢约 0.53 秒。非缓存输入和输出均增加，实际费用取决于服务商的缓存计价，不能按总 token 降幅估算。只有一个工具时，全程 token 增加 68.8%，完成慢约 0.88 秒。保留默认全部加载，把按需加载优先用于工具定义较大、上下文紧张的连接。多工具串行调用、不同查询和冷缓存场景仍需单独测量。

## 模拟模型下的请求体大小

在本机使用真实 Worker、官方 MCP Streamable HTTP 实现和模拟模型。给[测试服务器](https://github.com/ABClize/OrchMesh/blob/475e08f/apps/server/tests/fixtures/mcp_server.mjs)的标记工具加上 29 个合成查询工具，每个有两行描述及关键词、条数、游标、语言四个参数。模型固定调用一次标记工具并结束。按需组先选择 `get_marker`，再实际调用。两组各执行一次，工具服务各收到一次业务调用，流式结果都到达 Python 适配器。

| 加载方式 | 首次请求中的 MCP 工具定义数 | 各次模型请求大小（字节） | 合计（字节） |
| --- | ---: | ---: | ---: |
| 默认全部加载 | 30 | 17,015 / 17,242 | 34,257 |
| 按需加载 | 1 个加载器 | 5,263 / 5,801 / 6,028 | 17,092 |

对收到的请求 JSON 用 UTF-8 紧凑重编码，计入系统目录、工具声明和历史消息，不含 HTTP 头和响应。这个例子首包缩小 69%，总量缩小约 50%，模型调用从 2 次增到 3 次。不能据此推断真实费用或延迟。生产配置仍用默认模式。参考[官方 MCP 客户端说明](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/mcp/mcp-client/README.zh.md#on-demand-tool-loading)。

## 升级时改了什么

- **依赖。** 核对 [npm 注册表](https://registry.npmjs.org/@deepseek-ai%2fdsh-agent) 时，`dsh-agent` 的 `latest` 指向 `0.1.0-rc.6`，`next` 才是本次目标。按发布号精确锁定 51 个直接 DSH 包，连同间接依赖共 107 个 DSH 包版本一致。Cordis 4.2.1，loader 和 group 1.2.1。按[官方 Node 要求](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/docs/upgrade-guide/v0.2.3-alpha.1/node-24-22-3/guide.zh.md)，项目、CI 和沙盒选用 Node 24.24.0。
- **会话与工具。** [公共装配](https://github.com/ABClize/OrchMesh/blob/475e08f/apps/runtime/runtime-core.mjs)加载持久化数据服务、Session Store、投影及原生工具注册表。插件记录由 Store 写入，待答问题从会话状态读取。移除旧循环配置和 `tools.schemas()`。参见[会话拆分](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/docs/upgrade-guide/v0.2.3-alpha.3/session-store-package/guide.zh.md)和[工具注册表](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/docs/upgrade-guide/v0.2.3-alpha.2/tool-registry-roots/guide.zh.md)。
- **提示词。** [新版系统指令按章节增量更新](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/docs/upgrade-guide/v0.2.2-rc.5/system-prompt-integrations/guide.zh.md)。模拟 OpenAI 兼容路由上，旧目录留在 system，新目录进入 user 提醒。现由 [TaskPrompt](https://github.com/ABClize/OrchMesh/blob/475e08f/apps/runtime/task-prompt.mjs) 在章节变化或消失时返回 DSH 原生替换操作。DSH 向日志追加事件，保留先前任务的历史。未变化的追问不重复写入。压缩后的重建仍由 DSH 处理。
- **执行权限。** 挂载工作目录上下文插件，显式关闭新版随 edit 启用的 [apply_patch](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/docs/upgrade-guide/v0.2.3-alpha.2/apply-patch-default-on/guide.zh.md)，保持原有工具集合。构建上下文允许读取沙盒 SSH 配置。镜像名与新版本对齐，实际 helper 从锁定的运行时依赖只读挂载。

## 验证边界

- `make check`、`make test-dsh-upgrade`、`make test-platform-recovery` 均通过。本轮后端全量 305 项通过，上轮前端全量 435 项通过。前端生产构建成功，Vite 仍提示部分分块压缩后大于 500 kB。
- 从旧提交提取运行时和 [native_session_probe.mjs](https://github.com/ABClize/OrchMesh/blob/475e08f/apps/server/tests/fixtures/native_session_probe.mjs)，按旧锁文件独立安装。只让测试子进程使用旧运行时写入，在指定位置终止测试子进程，父进程用新版本重开临时目录。覆盖受理后、入队后、领取后、消费后、完成后、前序任务遗留输入、待答问题超时。已完成的任务没有再请求模型，当前指令只接纳一次。
- 旧版生成包含工具调用和结果的两轮会话，升级后续聊并导出。事件数从 26 增至 37，原文件前缀逐字节一致。没有读写用户历史。
- 通过新镜像和实际 SSH helper 做临时任务。仅文件权限下可读，无 Bash、写入、编辑与搜索。开启执行后通过 Bash 写入标记，由平台文件接口读回一致，验证结束后移除容器。
- 浏览器使用合成数据，在 340 和 530 像素宽的详情面板中检查长工具名、任务切换和记录定位，并验证了 MCP 加载方式与传输协议的联动。
- 平台接管验收使用临时管理员和模拟模型，MCP 对照单独使用真实模型。未验证旧版读取新版写入的日志。回退前应先保留升级后的数据，按同一时间点恢复旧代码、依赖、数据库、会话和任务文件。
