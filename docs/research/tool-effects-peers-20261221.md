# 库存已扣，助手没收到回执，还能再试吗

2026-12-21 · OrchMesh `b1f4b5f` · [执行与恢复](../architecture/agent-platform-v2.md#L113-L139) · [审批与核实](human-interaction-20261221.md) · [连接授权](resource-grants-mcp-20261221.md)

假设报价助手请库存服务为订单 A 预留一件货，库存已经写入，回复却丢了。**先用原操作号查预留记录。若服务无法查证，也不保证同号重发只扣一次，就保留“结果未知”，停止自动重发。** 查总库存少了一件不能证明是订单 A，查不到记录也可能只是结果还没同步。这里的库存写入是合成实验。

| 想解决的问题 | 可借鉴的做法 | 仍要由 OrchMesh 决定 |
| --- | --- | --- |
| 进程重启后从哪一步继续 | LangGraph 重用已保存的节点输出，Temporal 重用已完成的 Activity 结果 | 没保存的外部结果如何核实。继续用现有 DBOS 和 Pydantic AI |
| 同一操作又来了一次 | Restate 区分接回进行中的调用和取回已完成的结果，AWS Powertools 可另验入参 | 同一操作号是否仍对应同一份授权、同一账号和同一请求 |
| 远端正在处理，多久能知道结果 | MCP Tasks 扩展允许拿着服务返回的任务号查进度和终值 | 首次响应丢失、任务号过期或工具报错时，拿什么证明是否已经写入 |

实际运行了 LangGraph 跨进程实验、MCP Python SDK 丢包实验和 Pydantic AI 依赖检查。Temporal、Restate 和 AWS Powertools 只核对发布版本源码及文档。未连接生产服务、真实模型或第三方库存系统。

## 同一个节点又执行了，会重复扣库存吗

[LangGraph 1.3.5](https://github.com/langchain-ai/langgraph/releases/tag/1.3.5) 的[重试说明](https://docs.langchain.com/oss/python/langgraph/fault-tolerance#protect-side-effects-with-an-idempotency-key)建议在产生副作用前就能重建操作号。同步单节点路径先[运行节点，再提交输出](https://github.com/langchain-ai/langgraph/blob/452cf7cd7941c826eac700af27374650198dca13/libs/langgraph/langgraph/pregel/_runner.py#L211-L231)。[成功时写入检查点](https://github.com/langchain-ai/langgraph/blob/452cf7cd7941c826eac700af27374650198dca13/libs/langgraph/langgraph/pregel/_runner.py#L618-L628)，[普通恢复时复用已完成节点的输出](https://github.com/langchain-ai/langgraph/blob/452cf7cd7941c826eac700af27374650198dca13/libs/langgraph/langgraph/pregel/_loop.py#L870-L888)。单次调用内[重试前清除图内待写内容](https://github.com/langchain-ai/langgraph/blob/452cf7cd7941c826eac700af27374650198dca13/libs/langgraph/langgraph/pregel/_retry.py#L610-L626)，不会清除另一个数据库已提交的预留记录。

**实测。** 先生成操作号，再预留库存，最后收尾。图和库存各用一个 SQLite 文件，图设置 `durability="sync"`。首次进程在指定位置直接退出，新进程拿相同 `thread_id` 和空输入 `None` 恢复。未配置节点自动重试。每一组使用空目录。

| 退出时点 | 操作号 | 库存服务行为 | 预留函数执行次数 | 实际预留件数 | 最终回执号 |
| --- | --- | --- | ---: | ---: | ---: |
| 已进入收尾节点 | 上一节点生成 | 忽略操作号 | 1 | 1 | 1 |
| 已扣库存，预留节点尚未返回 | 上一节点生成 | 忽略操作号 | 2 | 2 | 2 |
| 同上 | 每次在预留函数中新生成 | 同号复用原回执 | 2 | 2 | 2 |
| 同上 | 上一节点生成 | 同号复用原回执 | 2 | 1 | 1 |

后三组各自两次执行的 `task_id` 相同，`node_attempt` 都是 `1`。用“当前是第一次尝试”判断能否放心写入，会在这里误判。最后两组只变了操作号的生成位置。最后一组函数仍然执行两次，库存服务第二次找到了原回执。这个实验测的是进程退出后的串行恢复，不能证明并发抢占或机器断电时的行为。

## 哪一层能认出原来的操作

### Temporal 把操作号和尝试次数分开

[Temporal Python SDK 1.38.0](https://github.com/temporalio/sdk-python/releases/tag/1.38.0) 的 Worker [分别填入 `workflow_run_id`、`activity_id`、`attempt`](https://github.com/temporalio/sdk-python/blob/72264128c47a4193a82c3ae99e421430b3f12726/temporalio/worker/_activity.py#L670-L705)。它会先[执行函数并编码结果](https://github.com/temporalio/sdk-python/blob/72264128c47a4193a82c3ae99e421430b3f12726/temporalio/worker/_activity.py#L407-L424)，再[报告完成](https://github.com/temporalio/sdk-python/blob/72264128c47a4193a82c3ae99e421430b3f12726/temporalio/worker/_activity.py#L547-L562)。正好在中间崩溃，服务仍可能按[重试策略](https://docs.temporal.io/encyclopedia/retry-policies)重派。已记录完成的 Activity 在工作流重放时会跳过。

[官方建议](https://docs.temporal.io/activity-definition#idempotency)对工作流发起的 Activity 用运行号和 Activity 号组合，交给下游服务去重。这个组合覆盖一次 Activity 的重试。若助手换一个调用号重新发起“为订单 A 预留”，框架无从判断是补发原请求还是再预留一件。建议由平台在批准或受理具体写操作时固定身份，尝试次数只用于限额和诊断。即使只准派发一次，丢回执后仍要核实。

### Restate 可以拿事先约定的号查结果

[Restate Python SDK 1.6.0](https://github.com/restatedev/sdk-python/releases/tag/v1.6.0) 把调用方提供的键写进 [`Idempotency-Key`](https://github.com/restatedev/sdk-python/blob/d7464169b2405b7e4c363a81034c80bf62c8361c/python/restate/client.py#L195-L201)。[服务端 1.8.2](https://github.com/restatedev/restate/releases/tag/v1.8.2) 对普通带键请求按[作用域、服务、可选对象键、处理函数和幂等键确定调用身份](https://github.com/restatedev/restate/blob/9599f7b2e9efbdefb444ab40ff8bb73415f5af11/crates/types/src/identifiers.rs#L398-L448)。参数正文没有参与这一步。工作流主入口另按工作流和对象键定位。

- **还在执行。** [服务端测试](https://github.com/restatedev/restate/blob/9599f7b2e9efbdefb444ab40ff8bb73415f5af11/crates/worker/src/partition/state_machine/tests/idempotency.rs#L173-L223)中，第二个请求接到原执行上，暂未得到终值。也可以[按原调用号或幂等键查询](https://github.com/restatedev/restate/blob/9599f7b2e9efbdefb444ab40ff8bb73415f5af11/crates/ingress-http/src/handler/invocation.rs#L63-L112)，区分[尚未完成、未找到、不支持、已有结果](https://github.com/restatedev/restate/blob/9599f7b2e9efbdefb444ab40ff8bb73415f5af11/crates/ingress-http/src/handler/invocation.rs#L236-L252)。
- **执行已结束。** [重复调用返回原输出](https://github.com/restatedev/restate/blob/9599f7b2e9efbdefb444ab40ff8bb73415f5af11/crates/worker/src/partition/state_machine/tests/idempotency.rs#L110-L169)受[配置的保留期](https://docs.restate.dev/services/invocation/clients/python-sdk#invoke-a-handler-idempotently)约束。过期后不能再依赖原号防重。
- **处理函数里又调用第三方。** [`ctx.run` 可按策略重试](https://docs.restate.dev/develop/python/durable-steps)。Python SDK 先[调用业务代码，之后才报告成功或按异常类型处理](https://github.com/restatedev/sdk-python/blob/d7464169b2405b7e4c363a81034c80bf62c8361c/python/restate/server_context.py#L908-L963)。入口只收到一份委托，里面的第三方写入依然需要自己的保障。

最值得复用的是“发起前已知、断线后能查”的操作号。接入受控库存服务时，优先要求它能按这个号找回记录，并明确保留时间、查询延迟和同号改参的处理。普通 MCP 服务没有这项约定时，不能靠平台单方面加一个请求头取得同样效果。

### 通用幂等装饰器能否取代操作记录

[AWS Powertools for Python 3.42.1](https://github.com/aws-powertools/powertools-lambda-python/releases/tag/v3.42.1) 的[普通调用路径](https://github.com/aws-powertools/powertools-lambda-python/blob/0f72cf8cc6a9224e54859331652b589377bb07fa/aws_lambda_powertools/utilities/idempotency/base.py#L154-L181)先尝试登记进行中，遇到重复记录就[拒绝并发或返回原结果](https://github.com/aws-powertools/powertools-lambda-python/blob/0f72cf8cc6a9224e54859331652b589377bb07fa/aws_lambda_powertools/utilities/idempotency/base.py#L252-L280)。还可[单独校验参数摘要](https://github.com/aws-powertools/powertools-lambda-python/blob/0f72cf8cc6a9224e54859331652b589377bb07fa/aws_lambda_powertools/utilities/idempotency/persistence/base.py#L260-L267)。这是区分“同号修改数量”和“同一份请求重试”的好办法。

但[函数抛异常或输出序列化失败时会请求删除登记](https://github.com/aws-powertools/powertools-lambda-python/blob/0f72cf8cc6a9224e54859331652b589377bb07fa/aws_lambda_powertools/utilities/idempotency/base.py#L282-L318)。假如库存已扣，随后回复解析失败，删除成功会让下次调用再次进入函数。OrchMesh 应保留未核实的外部写入，沿用[已有的工具名和入参核验](../../apps/server/src/orchmesh/platform/operations.py#L33-L50)，无需引入这个装饰器。

## MCP 能替调用方做哪些保证

### 核心协议、扩展和提案分别看

| 机制 | 能确认的事实 | 无法据此确认的事 |
| --- | --- | --- |
| [MCP 2026-07-28 工具规范](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) | [JSON-RPC `id`](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/4f01812225e7f3862d9ebf19de6b8e173e253102/schema/2026-07-28/schema.ts#L256-L271)标识请求。[工具名和参数](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/4f01812225e7f3862d9ebf19de6b8e173e253102/schema/2026-07-28/schema.ts#L1867-L1876)可带[多轮输入和请求状态](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/4f01812225e7f3862d9ebf19de6b8e173e253102/schema/2026-07-28/schema.ts#L601-L610) | 标准没有要求 `tools/call` 按请求号、业务键或相同参数去重。自定义 `_meta` 或工具参数须双方另有约定 |
| [工具声明](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/4f01812225e7f3862d9ebf19de6b8e173e253102/schema/2026-07-28/schema.ts#L1904-L1947) | `readOnlyHint` 描述是否只读。`idempotentHint` 描述相同参数反复调用是否不再增加影响。两者默认均为假。`destructiveHint=false` 仍可追加新数据 | 声明不执行去重，也不保证重试返回同一份回执。未受信服务自报只读或幂等，不能直接放行 |
| [工具结果](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/4f01812225e7f3862d9ebf19de6b8e173e253102/schema/2026-07-28/schema.ts#L1813-L1841) | `isError` 表达工具报告了错误。工具报错和协议报错分开。Python SDK [收到成功值后还可能获取并校验输出结构](https://github.com/modelcontextprotocol/python-sdk/blob/4e6c17e5f16069c97778cdffe673e6fe2fafcaf7/src/mcp/client/session.py#L1211-L1265) | 仅凭异常、错误码或输出校验失败，不能推断库存事务已经回滚 |
| [Tasks 可选扩展](https://modelcontextprotocol.io/extensions/tasks/overview) | [2026-07-28 稳定版协议结构](https://github.com/modelcontextprotocol/ext-tasks/blob/09781e83a0ff0367b7df591ceb21ad9562d0e229/README.md#L16-L24)要求双方声明支持，服务端[决定是否创建任务并生成 `taskId`](https://github.com/modelcontextprotocol/ext-tasks/blob/09781e83a0ff0367b7df591ceb21ad9562d0e229/specification/2026-07-28/tasks.md#L10-L25)。[任务可查询后才能返回编号](https://github.com/modelcontextprotocol/ext-tasks/blob/09781e83a0ff0367b7df591ceb21ad9562d0e229/specification/2026-07-28/tasks.md#L298-L310)，客户端宜保存编号，按建议间隔调 `tasks/get` | 首次响应丢失可能连编号都没拿到。[有效期可以变化](https://github.com/modelcontextprotocol/ext-tasks/blob/09781e83a0ff0367b7df591ceb21ad9562d0e229/specification/2026-07-28/tasks.md#L326-L340)。[`completed` 可包含 `isError=true`](https://github.com/modelcontextprotocol/ext-tasks/blob/09781e83a0ff0367b7df591ceb21ad9562d0e229/specification/2026-07-28/tasks.md#L151-L159)。[取消已受理也可能最终完成](https://github.com/modelcontextprotocol/ext-tasks/blob/09781e83a0ff0367b7df591ceb21ad9562d0e229/specification/2026-07-28/tasks.md#L383-L410) |
| [SEP-3182 请求幂等提案](https://github.com/modelcontextprotocol/modelcontextprotocol/pull/3182) | 提过 `tools.idempotency` 能力和 `idempotencyKey` 参数。GitHub PR 于 2026-08-23 关闭，未合并 | 不能把该字段写成 MCP 已支持的可移植契约 |

### 让声明、工具参数和请求号都相同，只换服务端行为

用 [OrchMesh 锁定的依赖](../../apps/server/pyproject.toml#L15-L24)在进程内接通 MCP Python SDK 2.4.0 的客户端和服务端，协议为 2026-07-28。模拟库存服务声明 `idempotentHint=true` 并接收 `ref`，第一组故意忽略它。客户端每次新建会话、发现服务、列举工具，再调用工具。传输层第一次看到 HTTP 200 和 `receipt-1` 后，向客户端抛出读取超时。开启 [`keep_open_on_network_error`](https://github.com/modelcontextprotocol/python-sdk/blob/4e6c17e5f16069c97778cdffe673e6fe2fafcaf7/src/mcp/client/streamable_http.py#L864-L867) 使调用方看到 `ConnectionClosedError`。

| 实测顺序 | 只声明幂等 | 按 `ref` 保存数量和回执 |
| --- | --- | --- |
| 预留 A 一件、首次回复丢失 | 服务收到一次，已扣一件 | 服务收到一次，已扣一件 |
| 自定义只读工具 `lookup(A)` | 未知，库存没有再变 | 查回 `receipt-1`，库存没有再变 |
| 测试代码显式重发 A 一件 | 返回 `receipt-2`，累计扣两件 | 返回 `receipt-1`，累计扣一件 |
| 同号 A 改为两件 | 未测 | `isError=true`，累计仍扣一件 |
| 新号 B 预留一件 | 未测 | 返回 `receipt-2`，A、B 各一件 |

每次独立会话的 `tools/call` 请求号恰好都是 `3`，包括查询和新订单 B。把它当全局业务号既可能漏掉重复，也可能把新订单当成旧订单。第一次丢包后 SDK 没有自行重发，第三行是为了对照特意发出的写请求。实际查到可信回执就应结束核实。实验以进程内列表模拟库存，未验证服务端持久化和并发。

### 项目现在能否接回远端任务

[当前连接配置](../../apps/server/src/orchmesh/platform/remote_tools.py#L46-L72)设 `prefer_tasks=False`，执行时[只向远端工具传原名和参数](../../apps/server/src/orchmesh/platform/remote_tools.py#L167-L198)。本地操作号没有随请求注入，平台也没有在等待终值前保存远端任务号。

在相同 ASGI 环境强制 `MCPToolset.direct_call_tool(..., use_task=True)`，本机抛出缺少 `fastmcp-tasks` 的 `ImportError`，服务端收到零次 `tools/call`。[Pydantic AI 2.83.0 的显式路径](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/mcp.py#L1684-L1708)还要求 FastMCP 4 使用现代协议，拿到任务后直接等待终值。[普通调用也可能由扩展处理](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/mcp.py#L1710-L1744)。单改偏好开关、安装扩展，都不能解决中途重启后平台从哪里读取任务号的问题。没有实测安装扩展后的轮询。

## 回到 OrchMesh，建议先保留一张操作表

[现有调用号](../../apps/server/src/orchmesh/platform/agent.py#L171-L188)按轮次、模型步骤和工具调用号生成。[操作表](../../apps/server/src/orchmesh/storage.py#L440-L454)用任务和操作号定位，保存工具、输入摘要、写入代次与回执。[登记逻辑](../../apps/server/src/orchmesh/platform/operations.py#L116-L163)能复用同号结果，拦住还未核实的部分重复请求。这些检查不能识别所有自然语言意义相同的请求，也不能替代下游去重。

1. **派发前固定操作。** 同一次授权下的重试沿用原操作号，平台绑定连接、远端账号、工具和已批准参数，重试前再查授权。新操作即使参数相同也应有独立的发起依据。不要让模型自选幂等键、用尝试次数拼键或把参数相同永久判为同一次操作。
2. **按工具实际能力处理丢包。** 受控只读查询可限次重试。写入有可查凭据时先核实原单，进行中就继续等，证实完成就保存结果。服务端承诺原键在有效期内去重、原参数不变且仍获授权，才考虑有限次同键重送。查询无结果、已无权查看或记录过期时，保留未知。只有远端能证明原写入未发生且不会稍后生效，才可认定未执行。
3. **分清回执与知悉。** [当前“知悉未知”写入回执栏](../../apps/server/src/orchmesh/platform/pauses.py#L212-L240)，[迟到回执遇已有结果会返回旧值](../../apps/server/src/orchmesh/platform/operations.py#L173-L196)。建议分开记用户决定和远端证据。即使用户已经知悉、任务已停止，迟到的可信证据仍可用于核实，但不能重新授权写入或自动发起补偿。
4. **删掉重复职责。** 对接第一个支持核实的工具时，给原操作记录补充可选业务号、远端任务号、可安全重试的期限和核实证据。继续用现有 DBOS 等待和唤醒，查询与提交分别调用。先不加第二套工作流、独立重发队列、通用幂等装饰器或全量 MCP Tasks 代理。

建议下一次验收让合成库存服务在写入后直接丢掉首个答复。分别延迟查询可见时间、缩短去重保留期、在等待中撤权，再用第二个模型调用号尝试重复提交。核对库存实际变化、原回执归属和用户看到的结论。只断言任务最后变成成功会漏掉上面的重复扣减。

## 复验

在项目根目录运行下方命令，自动提取并运行文末两段 Python 脚本。需要已按锁文件安装的服务端虚拟环境和 uv。脚本无模型调用，uv 缓存缺失时需要下载依赖。两段脚本均使用合成数据，图实验会在临时目录中留下 SQLite 文件。

```sh
(
set -eu
work=$(mktemp -d)
echo "$work"
server="$PWD/apps/server/.venv/bin/python"
note=docs/research/tool-effects-peers-20261221.md
"$server" -B - "$note" "$work" <<'PY'
from pathlib import Path
import re
import sys
text = Path(sys.argv[1]).read_text()
blocks = re.findall(r"^```python\n(.*?)^```$", text, re.M | re.S)
for name, source in zip(("graph_probe.py", "mcp_probe.py"), blocks, strict=True):
    (Path(sys.argv[2]) / name).write_text(source)
PY
cd "$work"
"$server" -B mcp_probe.py
export LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
script="$PWD/graph_probe.py"
for mode in saved ignore new stable; do
  (
    cd "$(mktemp -d "$work/XXXXXX")"
    probe_exit=0
    uv run --no-project --script "$script" "$mode" first || probe_exit=$?
    test "$probe_exit" = 71
    uv run --no-project --script "$script" "$mode" resume
  )
done
)
```

<details>
<summary>LangGraph 进程退出与恢复</summary>

```python
# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["langgraph==1.3.5", "langgraph-checkpoint==4.4.1",
#                 "langgraph-checkpoint-sqlite==3.2.0"]
# ///
import os
import sqlite3
import sys
import uuid
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import START, StateGraph
from langgraph.runtime import Runtime

mode, phase = sys.argv[1:]


class Quote(TypedDict, total=False):
    key: str
    receipt: int


def prepare(state):
    return {"key": uuid.uuid4().hex}


def reserve(state, runtime: Runtime):
    key = uuid.uuid4().hex if mode == "new" else state["key"]
    with sqlite3.connect("stock.db") as s:
        s.execute("CREATE TABLE IF NOT EXISTS ledger(k TEXT)")
        s.execute("CREATE TABLE IF NOT EXISTS tries(k TEXT, task TEXT, n INT)")
        info = runtime.execution_info
        s.execute(
            "INSERT INTO tries VALUES(?,?,?)", (key, info.task_id, info.node_attempt)
        )
        old = s.execute("SELECT rowid FROM ledger WHERE k=?", (key,)).fetchone()
        if old and mode not in ("saved", "ignore"):
            receipt = old[0]
        else:
            receipt = s.execute("INSERT INTO ledger VALUES(?)", (key,)).lastrowid
    if phase == "first" and mode != "saved":
        os._exit(71)
    return {"receipt": receipt}


def finish(state):
    if phase == "first":
        os._exit(71)
    return {}


g = StateGraph(Quote).add_sequence([prepare, reserve, finish])
g.add_edge(START, "prepare")
cfg = {"configurable": {"thread_id": "quote-1"}}
with SqliteSaver.from_conn_string("checkpoints.db") as cp:
    graph = g.compile(checkpointer=cp)
    out = graph.invoke({} if phase == "first" else None, cfg, durability="sync")
with sqlite3.connect("stock.db") as s:
    tries = s.execute(
        "SELECT count(*), count(DISTINCT k), count(DISTINCT task), "
        "group_concat(n) FROM tries"
    ).fetchone()
    rows = s.execute("SELECT count(*) FROM ledger").fetchone()[0]
    print(mode, tries, rows, out["receipt"])
    assert tries == (
        1 if mode == "saved" else 2,
        2 if mode == "new" else 1,
        1,
        "1" if mode == "saved" else "1,1",
    )
    assert rows == out["receipt"] == (2 if mode in ("ignore", "new") else 1)
```

</details>

<details>
<summary>MCP 工具重试与异步任务依赖检查</summary>

```python
import asyncio
import json

import httpx2
from mcp import ClientSession
from mcp import types as t
from mcp.client.streamable_http import streamable_http_client
from mcp.server import Server
from mcp.shared.exceptions import ConnectionClosedError
from pydantic_ai.mcp import MCPToolset

schema = {
    "type": "object",
    "properties": {"ref": {"type": "string"}, "qty": {"type": "integer"}},
}
ledger, seen, requests = [], {}, []


async def catalog(ctx, p):
    return t.ListToolsResult(
        tools=[
            t.Tool(
                name="reserve",
                input_schema=schema,
                annotations=t.ToolAnnotations(idempotentHint=True),
            ),
            t.Tool(
                name="lookup",
                input_schema=schema,
                annotations=t.ToolAnnotations(readOnlyHint=True),
            ),
        ]
    )


async def handle(ctx, p):
    assert ctx.protocol_version == "2026-07-28"
    ref, qty = p.arguments["ref"], p.arguments.get("qty")
    if p.name == "lookup":
        message = f"receipt-{seen[ref][0]}" if ref in seen else "unknown"
    elif dedup and ref in seen:
        idx, original = seen[ref]
        message = f"receipt-{idx}" if qty == original else "conflict"
    else:
        ledger.append(qty)
        if dedup:
            seen[ref] = (len(ledger), qty)
        message = f"receipt-{len(ledger)}"
    return t.CallToolResult(
        content=[t.TextContent(type="text", text=message)],
        is_error=message == "conflict",
    )


app = Server("fixture", on_list_tools=catalog, on_call_tool=handle).streamable_http_app(
    stateless_http=True, json_response=True
)


class DropOnce(httpx2.ASGITransport):
    async def handle_async_request(self, request):
        response = await super().handle_async_request(request)
        data = json.loads(request.content or b"{}")
        if data.get("method") == "tools/call":
            requests.append((data["params"]["name"], data["id"]))
            if len(requests) == 1:
                body = json.loads(await response.aread())
                assert body["result"]["content"][0]["text"] == "receipt-1"
                assert len(ledger) == 1 and response.status_code == 200
                raise httpx2.ReadTimeout("lost", request=request)
        return response


async def call(name, **args):
    async with (
        httpx2.AsyncClient(transport=DropOnce(app), trust_env=False) as h,
        streamable_http_client(
            "http://localhost:8042/mcp", http_client=h, keep_open_on_network_error=True
        ) as streams,
        ClientSession(*streams, read_timeout_seconds=2) as client,
    ):
        await client.discover()
        assert (await client.list_tools()).tools[0].annotations.idempotent_hint
        try:
            result = await client.call_tool(name, args)
        except ConnectionClosedError:
            return "lost"
        assert result.is_error == (result.content[0].text == "conflict")
        return result.content[0].text


async def main():
    global dedup
    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(transport=DropOnce(app), trust_env=False) as h:
            async with MCPToolset(
                "http://localhost:8042/mcp", http_client=h, prefer_tasks=False
            ) as tset:
                try:
                    await tset.direct_call_tool("lookup", {"ref": "A"}, use_task=True)
                except ImportError as error:
                    assert "fastmcp-tasks" in str(error) and not requests
                    print("tasks package missing")
                else:
                    raise AssertionError("check environment")
        for dedup in (False, True):
            ledger.clear()
            requests.clear()
            seen.clear()
            assert await call("reserve", ref="A", qty=1) == "lost"
            assert len(requests) == 1 and ledger == [1]
            assert await call("lookup", ref="A") == (
                "receipt-1" if dedup else "unknown"
            )
            assert await call("reserve", ref="A", qty=1) == (
                "receipt-1" if dedup else "receipt-2"
            )
            print("after retry", dedup, requests, ledger)
            if dedup:
                assert await call("reserve", ref="A", qty=2) == "conflict"
                assert ledger == [1]
                assert await call("reserve", ref="B", qty=1) == "receipt-2"
            assert ledger == [1, 1]
            print(dedup, requests, ledger, seen)


asyncio.run(main())
```

</details>
