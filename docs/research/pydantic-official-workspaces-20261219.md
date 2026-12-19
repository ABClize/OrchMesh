# OrchMesh 选哪个官方 Workspace 托管后端

2026-12-19 · 对照 Pydantic AI 2.82.0、Harness 0.82.0 与 2.83.0、0.83.0，E2B Python SDK 2.68.0。官方源码与离线试验，未使用云账号。版本号是调研基线，[项目依赖](../../apps/server/pyproject.toml#L6-L21)尚未切换。

> 范围已变更。为控制成本，OrchMesh 只接受自托管沙盒。以下保留历史调研，当前选择见[技术路线](orchmesh-technical-roadmap-20261219.md)与[协作模型](../architecture/multi-agent-collaboration.md)。

**若允许托管，曾建议先验证 E2B Cloud 和官方 `E2BSandbox`。** 它能直接传入出站白名单、关闭匿名预览、暂停后按原 ID 接续。最费开发的缺口是创建回执丢失和跨任务保存。前者可用 E2B 原生 SDK 先建实例，再交官方 Workspace 使用，后者仍由 OrchMesh 管。无需新写后端。若任务大部分时间都在等待模型，或跨 Task 需要搬运大目录，值得用同一批任务对比 Modal。

## 按接入和维护工作量排序

三者都需要第三方账号，命令和文件在供应商环境中处理。OrchMesh 无需给 Agent 提供 Docker 或宿主机 Shell。三者的 Harness 默认都允许出网，部署时必须显式收紧。私有预览只表示访问要授权，仍需评估数据地域、保留及服务商访问权限。

| 顺序 | 入口和出站 | 实例、文件与要补的工作 |
| --- | --- | --- |
| 1 · [E2B][e2b] | [Firecracker 微虚机][fire]。显式关闭匿名访问。官方后端可透传按域名或 IP 放行的规则。 | [超时暂停并保留内存和文件][pause]。可按 ID 唤醒。自动创建缺少请求去重键，处理见下文。 |
| 2 · [Modal][modal] | [默认无入站端口][modal-net]，可整机禁网。全禁后不能原地放宽。平台支持[细分出站规则][policy]及[指定 VM 或 gVisor][runtime]。 | [后端按名称找回已创建实例][modal-create]，但未传运行时、细分策略或卷。需这些时先用 Modal SDK 创建再接入。[普通实例到期终止][life]，需提前[存卷或做快照][persist]。 |
| 3 · [Daytona][daytona] | [私有预览需要令牌][preview]。[Tier 1、2 即使全禁仍能连 GitHub、包源和部分 AI 服务][tier]。严格断网和自定白名单要 Tier 3、4。 | [后端按名称找回，只传整机断网开关][day-create]。需另核私有属性、[容器或 VM 规格][day-types]和细分规则。[按预留资源计费，停止或暂停仍计磁盘][day-bill]。 |

Modal 另有一项优势。它的原生 SDK 可以[只给 `/workspace` 做快照并挂到下一台][msnap]，默认保留 30 天。若能验证停写、恢复后独立写入和过期清理，可省去每次把大目录传回平台的成本。[持久实例][persist]仍处于私有 Alpha 阶段，首版不依赖它。

**成本示例**　按美元估计运行 10 分钟，未扣赠金，未计存储、流量、模型与固定月费。不同厂商算力并未实测等价。

- [E2B][price] 按配置秒数收费。2 vCPU、2 GiB 算得 `600 × (2 × 0.000014 + 2 × 0.0000045) = 0.0222` 美元。Hobby 无月费，连续 1 小时、并发 10。Pro 每月 150 美元另加用量，连续 24 小时、起始并发 100。等待期间保持运行也花钱。
- [Modal Sandbox][m-price] 按 CPU、内存各自取请求量和实际用量较高者。全程用 1 物理核、2 GiB，`600 × (0.00003942 + 2 × 0.00000667) ≈ 0.0317` 美元。若始终处于最低 0.125 核、128 MiB，仅约 0.00346 美元。应按[实际平均占用][m-res]估算账单。

## 首次验证 E2B 时怎样接入

1. **聊天和读 Skill 不申请实例。** 用 [`Skills(workspace=LocalWorkspaceBackend(...))`][skills] 单独读取已授权的冻结版本，目录由平台保证只读，不向模型开放本地命令工具。纯聊天、只读 Skill 和独立远端 MCP 路径不挂沙盒，也不沿用旧实例引用。[持久化运行启动时会先取得工作区][ensure]，即使模型没选工具也可能开机。如何等到第一次获准调用执行工具再分配，仍需结合业务验证。[当前启动逻辑](https://github.com/ABClize/OrchMesh/blob/2c05332/apps/server/src/orchmesh/platform/engine.py#L688-L719)有 Skill 即可能分配。
2. **执行时只开六项。** [FileSystem][files] 选 `read_file`、`write_file`、`edit_file`、`find_files`、`grep`，[Shell][shell] 只选 `run_command`。准备含可写 `/workspace`、`rg`、`/bin/bash`、`/bin/sh`、`setsid` 的模板。[文件服务以 root 运行][limits]，把 Skill 复制进去改权限不能保证只读。服务密钥留在平台侧。
3. **从创建时就断网。** 设 `allow_internet_access=False` 与 `network_options={"allow_public_traffic": False}`。后者使匿名预览返回 403，和 [SDK 控制通道鉴权][envd] 分开。模板运行时 envd ≥ 0.12.0 时再加 `expose_localhost_ports=False`。[项目默认值可能随创建时间不同][private]，[接入旧实例不会改写原规则][config]。
4. **需要特定来源时单独授权。** 同一网络配置显式带 `deny_out=["0.0.0.0/0"]` 和 `allow_out=[批准的域名]`。[服务端校验][deny]要求配置域名时显式拒绝其余出站流量。[域名过滤][out]限 HTTP 80 和 TLS 443，无法限定 URL 路径。加域名后默认额外放通到 8.8.8.8 的全部流量。可设 `dns_servers=[]` 并在可信模板预配解析，或配置专用解析器并验证。验收看实际请求能否读到响应。
5. **申请实例前先记请求号。** [官方后端自动创建][create]未传 `idempotency_key`、`metadata`、`volume_mounts`。建议先登记账号、凭据引用、项目、所有者、Task、代次和随机请求号，再用 [`client.AsyncSandbox.create`][sdk] 传该号、非敏感索引、同一网络策略（参数名 `network`）和 `lifecycle={"on_timeout":"pause"}`。返回后写入实例 ID。核权后给 `Agent.run` 传 `workspace=WorkspaceRef(provider="e2b", id=...)`。创建响应丢失时只在[首次请求起 24 小时内][key]用原号原参数重试。过期先查证。命令另记回执，[恢复可能重放调用][retry]，结果未知时暂停写入。
6. **同一任务可唤醒原机，下一任务只继承文件。** [后端自动创建默认一小时后暂停][config]。可试 `idle_timeout=600`，SDK 预建时相应传 `timeout=600`，单次长命令要留足余量。暂停也保留旧进程，默认可无限期保留。接管前先查状态，确认旧执行者已失去写权、没有未决操作再连接。[连接会唤醒实例][wake]，已丢失时禁止静默换空机。下一 Task 从[已提交的会话文件版本](../architecture/task-recovery-and-sandbox-state.md#L81-L107)复制到新实例。停写、校验、授权导出由平台负责。[卷][vol]仍是私测，[仅文件系统快照][snap]也包含工作目录外的磁盘内容。
7. **结束后核实删除。** [`destroy(ref)`][kill] 可不唤醒直接删除。用错账号同样可能[静默返回][wrong]。按创建账号和项目核对[实例清单][list]及[生命周期事件][events]，留证后再销账。云端失联或超时时保留待核状态。

## 验证到哪一步

**本次离线实测**　两组版本各用 `FunctionModel`、临时合成 Skill、禁用 socket 连接并拦截 HTTPX 请求统一返回 404。单独加载 Skill 正文零网络请求、无工作区引用。绑定 E2B 的普通运行只注册指定六工具，传入已有引用只发连接请求。自动创建请求含断网、私有、暂停和 600 秒超时，白名单字段原样传出，未见 `Idempotency-Key`。原生 SDK 显式传入后有去重头和索引。删除只发 DELETE，404 静默返回。未外发真实文件，未实测云端执行、隔离、DBOS 接管或账单。

**首轮云验收建议**　用合成文件测匿名访问被拒、默认断网、仅批准源可用、六工具真执行、创建回执丢失后只留一台、暂停接管、跨 Task 只见已提交文件、删除可查。记录从实际部署地域发起的冷启动与恢复 P95、文件往返耗时、并发限额和每完成一项任务的账单。服务不可用时保留任务状态，禁止转到宿主机执行。

## 其余官方后端如何取舍

[2.82 官方清单][all]里本地和 Windows 没有隔离，SSH 直接获得远端用户权限，Bubblewrap 只尽力限制，普通 Docker 或 Podman 共享内核。自建 Kubernetes、OpenSandbox 要自己管理节点和隔离策略。[Render][render] 提供断网开关，[boxd][boxd] 自带公开地址，[AgentCore][aws] 默认能访问 S3，会话到期文件消失。含 Sprites 在内，这些托管后端本轮未确认仅靠现成配置就能兼顾严格断网、按源例外和恢复。[2.83 新增 Agent37][release]，[持久化运行仍提前取得工作区][ensure83]，[E2B 创建参数仍有前述缺口][create83]。

若以后要求自建，先看 [BoxLite][box]。Linux 需可读写 `/dev/kvm`，无需 Docker 或云账号，默认断网，[支持主机目录挂载和按主机放行][mount]。同一 `BOXLITE_HOME` 同时只允许一个进程，需自行安排节点、磁盘回收和故障接管。[Smol][smol] 也默认断网，但开启后不限制目的地，意外退出前未同步的文件可能丢失。[E2B Embed][embed] 提供 Linux/KVM 单机部署，但要负责控制面、主机网络和 [HTTP 接口防护][embedlim]。自建均需额外运维。

[e2b]: https://pydantic.dev/docs/ai/harness/e2b-sandbox/
[fire]: https://github.com/e2b-dev/runtime#readme
[pause]: https://docs.e2b.dev/sandbox/persistence
[modal]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/modal_sandbox/README.md#L240-L251
[modal-net]: https://modal.com/docs/guide/sandbox-networking
[policy]: https://modal.com/docs/guide/outbound-policies
[runtime]: https://modal.com/docs/guide/runtime-and-platform
[modal-create]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/modal_sandbox/_backend.py#L505-L576
[life]: https://modal.com/docs/guide/sandbox-lifecycle
[persist]: https://modal.com/docs/guide/sandbox-persistence
[msnap]: https://modal.com/docs/guide/sandbox-snapshots#directory-snapshots
[daytona]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/daytona_sandbox/README.md#L230-L243
[preview]: https://www.daytona.io/docs/preview
[tier]: https://www.daytona.io/docs/network-limits/
[day-create]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/daytona_sandbox/_backend.py#L596-L630
[day-types]: https://www.daytona.io/docs/sandboxes
[day-bill]: https://www.daytona.io/docs/billing/
[price]: https://e2b.dev/pricing
[m-price]: https://modal.com/pricing
[m-res]: https://modal.com/docs/guide/sandbox-resources
[skills]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/skills/_capability.py#L257-L270
[ensure]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/pydantic_ai_slim/pydantic_ai/durable_exec/_workspace.py#L479-L493
[files]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/file_system/README.md#L72-L93
[shell]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/shell/_capability.py#L168-L178
[limits]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/e2b_sandbox/README.md#L298-L312
[envd]: https://docs.e2b.dev/sandbox/secured-access
[private]: https://docs.e2b.dev/network/restrict-public-access
[config]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/e2b_sandbox/README.md#L281-L294
[deny]: https://github.com/e2b-dev/runtime/blob/2e9f80bc991681fd472ca207616f5acc813afd67/packages/api/internal/handlers/sandbox_create.go#L1162-L1214
[out]: https://docs.e2b.dev/network/internet-access
[create]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/e2b_sandbox/_backend.py#L606-L652
[sdk]: https://github.com/e2b-dev/E2B/blob/67221bb43a8e1acb4c2eeeafa48ecc04cae3a670/packages/python-sdk/e2b/sandbox_async/main.py#L171-L214
[key]: https://docs.e2b.dev/sandbox/idempotency
[retry]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/docs/workspace.md#L473-L504
[wake]: https://docs.e2b.dev/sandbox/auto-resume
[vol]: https://docs.e2b.dev/volumes
[snap]: https://docs.e2b.dev/sandbox/snapshots
[kill]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/e2b_sandbox/_backend.py#L873-L883
[wrong]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/e2b_sandbox/README.md#L226-L230
[list]: https://docs.e2b.dev/sandbox/list
[events]: https://docs.e2b.dev/sandbox/lifecycle-events-api
[all]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/docs/workspace.md#L115-L137
[release]: https://github.com/pydantic/pydantic-ai/releases/tag/v2.83.0
[ensure83]: https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/durable_exec/_workspace.py#L485-L498
[create83]: https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/e2b_sandbox/_backend.py#L614-L634
[box]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/boxlite_sandbox/README.md#L49-L76
[mount]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/boxlite_sandbox/README.md#L205-L252
[smol]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/smol_sandbox/README.md#L71-L97
[render]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/render_sandbox/README.md#L199-L207
[boxd]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/boxd_sandbox/README.md#L62-L65
[aws]: https://github.com/pydantic/pydantic-ai/blob/v2.82.0/src/pydantic_ai_harness/pydantic_ai_harness/bedrock_agentcore_sandbox/README.md#L42-L46
[embed]: https://github.com/e2b-dev/runtime/blob/main/self-host.md
[embedlim]: https://github.com/e2b-dev/runtime/blob/main/embed/README.md#limitations
