# OrchMesh 的协作与恢复实验

2026-12-19 · [回到整体路线](orchmesh-technical-roadmap-20261219.md) · [站内协作的早期原型](internal-collaboration-and-sandbox-20261218.md) · [会话存储的早期对照](pydantic-conversation-store-20261218.md)

**结论**　平台能找回已经受理的子任务，也能保住已提交的会话。但工具在外部写完、平台还没保存结果时，恢复可能让它再写一次。测试中 MCP 和命令都复现了这一点。是否继续写，应由平台根据操作记录和实际回执判断。

## 实验范围

四组都在独立依赖环境复跑，观察结果一致。模型为脚本控制的 `FunctionModel`，任务、文件与账号全为合成数据。真实执行了 PostgreSQL 的写入、DBOS 的恢复、MCP 的本机 HTTP 请求和 KVM 虚机内的命令。每组独立运行，未串成一条生产链路。

| 场景 | 故障怎样发生 | 观察到的结果 |
| --- | --- | --- |
| 站内协作 | 价格已交付、库存等回答时，各中断一次 Worker，随后强停再启动同一数据库容器 | 价格交付一次，库存仍用旧版，问题可答。单独入队的任务需显式取消 |
| 会话提交 | 提交事务后、外层步骤保存前退出 Worker | 同一发布记录只写一次。未真正开启事务的反例会留下孤立历史 |
| 外部工具 | 四组 MCP 请求都拿到响应，在写 DBOS 步骤结果前退出 Worker，再重启数据库 | 直接重试写了两次。服务端去重、查回执、暂缓并核实三组都只写一次 |
| 执行命令 | 观察到文件首行落盘、命令仍在运行时强杀 Worker，数据库持续运行 | 模型只选了一次工具，文件里有两行。工作流最终成功 |

使用 Python 3.12、[Pydantic AI Slim 2.83.0 与 Harness 0.83.0](https://github.com/pydantic/pydantic-ai/releases/tag/v2.83.0)、[DBOS 3.9.0](https://github.com/dbos-inc/dbos-transact-py/releases/tag/3.9.0) 和 PostgreSQL 16.10。[临时数据库](../../scripts/acceptance/platform_recovery.py#L34-L77)通过 Docker 启动，Agent 的命令在独立 KVM 虚机中运行。未变更仓库依赖。每组以相同应用版本和执行器身份重启，未模拟多机同时接管、数据库主从切换、数据盘损坏、版本升级或网络分区。

## 1. 已交付的价格和未回答的库存问题

[协作脚本](../../.scratch/cube-sdk-execution/probes/pa_catalog.py)使用真实发布目录、账户查询、业务受理和事务入队，把工作流目标定向到原型。`--internal` 禁止导入 A2A SDK，调用[站内协作函数](../../.scratch/cube-sdk-execution/probes/pa_internal.py)。`--pg-crash` 在前两次进程中断后分别[重启临时 PostgreSQL 并对照审计行](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L797-L812)。

1. 价格助手提交结果，委派步骤尚未返回。进程直接退出。恢复时通过稳定的工作键找回价格任务，无第二笔价格交付。
2. 对同一项库存工作发起两次委派，只产生一个对应子任务。另一项调用从 30 个 MCP 工具中找到所需工具并取回随机值。主任务先等任一完成，再等全部完成。库存助手提出问题，发布新版助手后强杀执行进程。
3. 重新连接后，等待中的提问编号与原发布版本仍在，答复后主任务收齐两份结果，等待关系被清理。另测过期答案拒绝、只停一个子任务和停止整组。[业务任务表只存了提问编号](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L348-L363)，恢复后从延迟的工具请求继续。没有验证从任务查询接口重新展示完整题目。

[取消对照](../../.scratch/cube-sdk-execution/probes/pa_catalog.py#L574-L629)发现，单独通过事务受理的业务子任务没有自动进入 DBOS 的子工作流取消范围。需要由平台查找获准停止的任务，逐个或批量按 ID 取消，并核实完成。回答和停止在原型中通过数据库及 DBOS 接口验证，尚需再走正式 HTTP 接口与前端。

## 2. 对话和交付结果能否一起保存

[会话脚本](../../.scratch/cube-sdk-execution/probes/pa_conversation_store.py)分别验证了版本冲突、所有者范围、分支历史和故障恢复。两个写入者基于同一旧版本并发保存，一次成功、一次冲突。原历史六条、分支四条，共用前两条。待处理请求只出现在当前末尾。

- [反例与正例](../../.scratch/cube-sdk-execution/probes/pa_conversation_store.py#L137-L169)共用 SQLAlchemy 会话。直接取出 asyncpg 连接时，驱动事务可能尚未开始。此时保存的历史在外层回滚后仍然存在。先在会话上执行 SQL 并核对双方的事务 ID，再用同一连接执行 `PostgresConversationStore.save` 与发布记录写入，两者一起回滚。
- 正例在成功提交后立即退出。重启前工作流仍为 `PENDING`，步骤 20 尚无外层结果，已有数据源事务记录。重启后发布标记只出现一次。两次模型调用都在中断前，普通查询在恢复后多执行了一次，受保护的写入没有重复。见[恢复断言](../../.scratch/cube-sdk-execution/probes/pa_conversation_store.py#L289-L344)。

该实验的发布记录是临时业务表。正式实现还要把任务结果、会话版本和已保存的文件清单关联起来。远端文件传输无法加入 PostgreSQL 事务，先生成不可变文件版本，再在事务里更新引用，失败时清理未引用的版本。

## 3. MCP 已写入，却没等到平台保存结果

[回环 HTTP 服务与调用拦截](../../.scratch/cube-sdk-execution/probes/pa_mcp_receipts.py#L46-L99)使用 FastMCP 4.2.5、MCPToolset 与真实 DBOS 步骤。每个工作流只有一个追加操作。服务把每次效果和随机回执放到独立测试进程的内存，测试期间该服务一直存活。四个请求都收到响应后强制退出 Worker，确认四个工作流都处于 `PENDING`，重启临时数据库，再恢复 Worker。

| 方案 | 恢复时实际采取的动作 | 服务请求数 | 写入次数 |
| --- | --- | ---: | ---: |
| `plain` | 再调用一次 | 2 | 2 |
| `dedup` | 原操作号重发，模拟服务返回第一次的回执 | 2 | 1 |
| `review` | 发现已登记但无回执，暂停调用，测试驱动提供独立证据 | 1 | 1 |
| `recorded` | 已有平台回执，直接返回它 | 1 | 1 |

核对[调用包装的位置](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_mcp_toolset.py#L22-L66)后，将检查放在每次真实派发前的 `process_tool_call` 内。如果只在一个早已完成的前置步骤中查过，恢复时该步骤可能直接复用旧决定。[暂停与恢复](../../.scratch/cube-sdk-execution/probes/pa_mcp_receipts.py#L113-L144)使用 `CallDeferred`、`DBOS.recv_async` 和 `DeferredToolResults`。核实结果来自测试服务的独立记录，不能把用户随口确认或模型猜测当成外部回执。

未覆盖服务自身丢失回执、去重过期、发送前宕机及多个执行者争抢。登记之后、实际发送之前中断也可能进入待核实状态。首版接受这类停顿，优先避免重复写。正式实现还要防止用新工具调用 ID 绕过未决操作。

## 4. 一次模型决策，两次文件追加

[命令脚本](../../.scratch/cube-sdk-execution/probes/pa_command_replay.py#L54-L130)启用官方 Shell 的 `run_command`、顺序模式的 DBOSDurability 和 BoxLite 0.10.8。用本机 KVM 启动 Alpine 3.22，非 root 用户，临时工作目录可写，合成 Skill 目录只读。命令检查权限、追加 `issued`、等待五秒再返回。测试驱动看到第一次写入后立即[杀掉 Worker 并重启](../../.scratch/cube-sdk-execution/probes/pa_command_replay.py#L133-L213)。

```text
model decisions ['start'] writes ['issued', 'issued']
cleanup no boxes left
```

即使模型没有再次选择工具，[官方 Shell 的命令调用](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/shell/_toolset.py#L549-L595)也会在本组故障时序下重放。顺序执行只能约束并发。用 BoxLite 的目的是在真实虚机复现这段时序，未验证 E2B Cloud 的执行、断网或重连行为。

下一项实验应让所有会改文件的调用在每次派发前检查操作记录。官方工具若无法在重放时介入，就由平台注册同名工具，内部仍调用官方 Workspace。缺乏完成证据时停止写入，保留副本供核实。确认旧执行者已失去发布权后，可从最近一次确认版本恢复。

## 5. 现有 CI 仍有一个独立问题

[research 分支的 Actions 日志](https://github.com/ABClize/OrchMesh/actions/runs/50276596798/job/155072001539)对应 `79919a2`。常规检查及 `make test-dsh-upgrade` 成功，后续 `make test-platform-recovery` 在旧版本的首次故障注入之前失败。等待提问和依赖关系时观察到 `('failed', 'PENDING', ['READY'])`。现有日志不足以判定 DBOS 恢复能力。应先记录脱敏的任务错误、执行阶段、Worker 退出原因和容器准备结果，再用相同输入复现。以上原型的结果不能替代这条验收。

## 复现命令

在仓库根目录运行。依赖已有 Python 3.12 的 `apps/server/.venv`、已安装依赖的 `apps/runtime`、Node、uv 和可启动临时容器的 Docker。探针复用项目模块和部分已安装依赖，以下命令固定本轮关键包版本。它们仅重启自身创建的临时数据库，退出时清理容器与临时文件。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYDANTIC_AI_NO_BANNER=1 PYDANTIC_AI_NO_VERSION_CHECK=1
uv run --no-project --isolated --python apps/server/.venv/bin/python --no-build \
  --with 'pydantic-ai-slim[dbos,mcp]==2.83.0' --with 'pydantic-ai-harness==0.83.0' \
  --with 'fastmcp-slim[server]==4.2.5' --with 'mcp==2.4.0' --with 'dbos==3.9.0' \
  --with 'asyncpg==0.32.0' --with 'sqlalchemy[asyncio]==2.1.10' --with 'psycopg[binary]' \
  --with pydantic-settings --with httpx \
  bash -e -c '
    cd .scratch/cube-sdk-execution/probes
    python pa_catalog.py --internal --pg-crash
    python pa_conversation_store.py
    python pa_mcp_receipts.py
  '
```

虚机组需要 Linux x86_64、非 root 用户、可读写的 `/dev/kvm` 和可获取的 Alpine 镜像。此脚本刻意断言发生重复追加，用于复现问题。后续添加保护时，应另设只写一次的正向断言。

```sh
PYTHONDONTWRITEBYTECODE=1 PYDANTIC_AI_NO_BANNER=1 PYDANTIC_AI_NO_VERSION_CHECK=1 \
uv run --no-project --isolated --python apps/server/.venv/bin/python --no-build \
  --with 'pydantic-ai-slim[dbos]==2.83.0' --with 'pydantic-ai-harness[boxlite]==0.83.0' \
  --with 'boxlite==0.10.8' --with 'dbos==3.9.0' --with 'psycopg[binary]' \
  --with pydantic-settings --with httpx python .scratch/cube-sdk-execution/probes/pa_command_replay.py
```
