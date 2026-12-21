# 用户点了“继续”，究竟同意了什么

2026-12-21 · OrchMesh `b1f4b5f` · [V2 任务与等待](../architecture/agent-platform-v2.md#L85-L138) · [发布确认](agent-publication-20261221.md) · [协作与停止](collaboration-model-20261221.md)

库存助手问“选哪个地区”，用户选了华东。后来助手准备把报价寄给客户。假如寄出后连接断了，系统只知道请求已发出。**这三次交互分别收集业务信息、取得一次操作的许可、让用户知晓结果仍然未知。** 第一项不能授权发信，第三项也不能授权重发。发信是用来区分语义的假设场景。

| 用户看到的操作 | 应当改变什么 | OrchMesh 当前边界 |
| --- | --- | --- |
| 回答“华东”或确认“按含税价算” | 补齐原任务所缺的信息 | [问答接口](../../apps/server/src/orchmesh/platform/pauses.py#L179-L240)按任务、暂停批次和调用号收答案 |
| 确认发布某一份助手 | 让作者选定的候选版本可供调用 | [已有独立发布入口](../../apps/server/src/orchmesh/platform/catalog.py#L299-L335)，检查确认标志和匹配的成功试跑，尚未要求提交具体试跑编号 |
| 允许这一次发送 | 只放行审阅过的接收人、内容和附件 | 属于设计建议。[当前适配层](../../apps/server/src/orchmesh/platform/agent.py#L288-L330)遇到 `output.approvals` 会报错 |
| 我已知悉结果未知 | 把“未知”返回给助手，阻止同一操作自动重发 | [已有核实入口](../../apps/web/src/features/observation/TaskQuestions.tsx#L103-L121)和[服务端处理](../../apps/server/src/orchmesh/platform/pauses.py#L212-L240) |
| 停止任务 | 撤销该任务及它创建的未结束子树的写权，再清理运行资源 | [按创建关系停止](../../apps/server/src/orchmesh/platform/lifecycle.py#L52-L106)，无法凭此撤回客户已经收到的邮件 |

下面选取三个不同层面的开源实现。Codex 展示客户端怎么分清操作，Temporal 展示服务端怎么处理答复和断线，LangGraph 用来验证一次恢复具体会重跑哪些代码。仅实际运行 LangGraph 探针和文末的 OrchMesh 用例。Codex 和 Temporal 核对官方文档、发布提交及测试源码，未启动服务。

## Codex 把“拒绝这条命令”和“中止本轮”分开

[Codex app-server 0.179.0](https://github.com/openai/codex/releases/tag/rust-v0.179.0) 的[官方协议](https://developers.openai.com/codex/app-server/#approvals)允许客户端针对不同操作显示不同控件。下列结论限于这版的提问、命令和文件改动路径。

- **一次问多题。** [实验性提问协议](https://github.com/openai/codex/blob/def35dcf1e9d26e96d542cbe87d9db15d088cb6b/codex-rs/app-server-protocol/src/protocol/v2/item.rs#L1992-L2062)带线程、轮次、条目、问题列表和 `isBlocking`。每题的 `id` 与可见标题分开，回答按题号索引。这个结构支持一张卡片多道题，不能据此推断允许每题单独提交。
- **一次批准具体放行什么。** [命令请求](https://github.com/openai/codex/blob/def35dcf1e9d26e96d542cbe87d9db15d088cb6b/codex-rs/app-server-protocol/src/protocol/v2/item.rs#L1700-L1760)可以带命令、工作目录、原因和可选决定。一次沙盒重试可沿用原 `itemId`，另带 `approvalId`。[命令和文件的决定](https://github.com/openai/codex/blob/def35dcf1e9d26e96d542cbe87d9db15d088cb6b/codex-rs/app-server-protocol/src/protocol/v2/item.rs#L71-L129)区分单次同意、会话内同意、拒绝并让助手继续、拒绝并中止本轮。网络策略和连接器另有各自规则。
- **恢复页面。** 重新加入已加载的线程时，服务端[取出待处理请求](https://github.com/openai/codex/blob/def35dcf1e9d26e96d542cbe87d9db15d088cb6b/codex-rs/app-server/src/request_processors/thread_lifecycle.rs#L1388-L1421)，从[回调表筛选并排序](https://github.com/openai/codex/blob/def35dcf1e9d26e96d542cbe87d9db15d088cb6b/codex-rs/app-server/src/outgoing_message.rs#L840-L854)，[发出前再次检查请求还在](https://github.com/openai/codex/blob/def35dcf1e9d26e96d542cbe87d9db15d088cb6b/codex-rs/app-server/src/outgoing_message.rs#L643-L703)。[对应测试](https://github.com/openai/codex/blob/def35dcf1e9d26e96d542cbe87d9db15d088cb6b/codex-rs/app-server/tests/suite/v2/thread_resume.rs#L6433-L6484)断言重发内容与原审批一致。这只能证明此路径能重发仍有效的请求，无法证明服务进程重启后能恢复未答审批。
- **卡片消失的原因。** [中止测试](https://github.com/openai/codex/blob/def35dcf1e9d26e96d542cbe87d9db15d088cb6b/codex-rs/app-server/tests/suite/v2/turn_interrupt.rs#L325-L391)先收到 `serverRequest/resolved`，接着收到 `interrupted`，重启后仍可读到中止记录。仅见卡片关闭，不能显示“操作已批准”。[事件处理](https://github.com/openai/codex/blob/def35dcf1e9d26e96d542cbe87d9db15d088cb6b/codex-rs/app-server/src/bespoke_event_handling.rs#L153-L167)还检查结束事件是否属于最新轮次，以免迟到的旧事件清掉新题。

**建议复用决定的含义。** 如果 OrchMesh 开放工具审批，优先提供“允许这一次”“拒绝，换个办法”和独立的“停止任务”。明确停止对象，避免把 Codex 的一轮直接映射成整棵协作树。用户修改收件人后，应当重新展示新请求。暂不引入会话级自动批准。[自主委派](../product/agent-platform-discovery.md#L53-L69)在已有授权内继续进行。

## Temporal 区分“收到请求”“答复已生效”和“后续工作已完成”

[Temporal Python SDK 1.38.0](https://github.com/temporalio/sdk-python/releases/tag/1.38.0) 提供[工作流消息接口](https://docs.temporal.io/develop/python/workflows/message-passing)。官方示例用 Signal 记录“允许发布”和批准者名字。业务方自己定义问题、谁有权答题和截止条件。

| 遇到的情况 | Temporal 的处理 | 对 OrchMesh 的启发 |
| --- | --- | --- |
| 手机想知道还有几道题 | Query 读取状态。Signal 能改变状态，服务端应答时处理器可能还没执行。Update 可校验并回传结果。[消息接口](https://docs.temporal.io/develop/python/workflows/message-passing) | 当前可答项从服务端快照读取。收到唤醒通知只表明应当再查一次 |
| 等上一条答案的回执 | [Worker](https://github.com/temporalio/sdk-python/blob/72264128c47a4193a82c3ae99e421430b3f12726/temporalio/worker/_workflow_instance.py#L779-L837)先按需执行只读校验，接受后运行处理器，再写完成结果或处理失败。[客户端](https://github.com/temporalio/sdk-python/blob/72264128c47a4193a82c3ae99e421430b3f12726/temporalio/client/_workflow.py#L909-L945)可等到接受或完成 | 保存答案后可以显示“已提交，仍在等库存”，等所有条件满足再显示任务继续 |
| 提交后网络超时 | RPC 超时或取消无法证明 Update 已取消。知道执行和 Update 编号时可[重新取句柄](https://github.com/temporalio/sdk-python/blob/72264128c47a4193a82c3ae99e421430b3f12726/temporalio/client/_workflow.py#L992-L1020)并[查询原结果](https://github.com/temporalio/sdk-python/blob/72264128c47a4193a82c3ae99e421430b3f12726/temporalio/client/_workflow.py#L1924-L1950) | 按原问题编号核对提交结果。不要创建新任务或借用下一轮同名问题 |
| 同一账号在两台设备同时答题 | 异步处理器可交错执行。官方给出[加锁示例](https://docs.temporal.io/develop/python/workflows/message-passing#control-handler-concurrency)。[等待条件](https://github.com/temporalio/sdk-python/blob/72264128c47a4193a82c3ae99e421430b3f12726/temporalio/workflow/_context.py#L1028-L1055)可设超时，工作流结束前可[等处理器退出](https://github.com/temporalio/sdk-python/blob/72264128c47a4193a82c3ae99e421430b3f12726/temporalio/workflow/_workflow_ops.py#L1085-L1095) | 用现有数据库事务串行裁决同一待办。相同答案重试成功，不同答案冲突 |
| 用户按下停止 | [取消请求](https://docs.temporal.io/develop/python/workflows/cancellation)允许工作流清理资源。Python [任务可以捕获取消](https://github.com/temporalio/sdk-python/blob/72264128c47a4193a82c3ae99e421430b3f12726/README.md#L896-L925)。发生重试时，外部写入仍需[幂等处理](https://docs.temporal.io/activity-definition) | 分开显示“正在停止”和“已停止”。已发出的请求要另查操作回执 |

OrchMesh 已有[事务内唤醒](../../apps/server/src/orchmesh/platform/dispatch.py#L43-L63)和 [DBOS 持久等待](../../apps/server/src/orchmesh/platform/durable.py#L234-L269)。保留这条执行路径。Temporal 的价值在于分清每一步可以向用户承诺什么，无需另设工作流服务。

## LangGraph 恢复一题时会重跑哪些代码

[LangGraph 1.3.5](https://github.com/langchain-ai/langgraph/releases/tag/1.3.5) 通过 [interrupt 和检查点](https://docs.langchain.com/oss/python/langgraph/interrupts)交出问题。调用方沿用同一 `thread_id`，用 `Command(resume=...)` 交回答案。[审批例子](https://docs.langchain.com/oss/python/langgraph/interrupts#approve-or-reject)中的拒绝会走作者写好的取消分支，分支具体做什么由应用定义。

- 同一节点多次提问，[按调用次序查找已答值](https://github.com/langchain-ai/langgraph/blob/452cf7cd7941c826eac700af27374650198dca13/libs/langgraph/langgraph/types.py#L989-L998)。在两次执行之间调整提问顺序有错配风险。传入原始 JSON Schema 字典仅用于描述表单，使用受支持的 Python 类型才会在此处[校验返回值](https://github.com/langchain-ai/langgraph/blob/452cf7cd7941c826eac700af27374650198dca13/libs/langgraph/langgraph/types.py#L1061-L1109)。
- 多个并行节点同时中断，[不能只给一个不带编号的标量](https://github.com/langchain-ai/langgraph/blob/452cf7cd7941c826eac700af27374650198dca13/libs/langgraph/langgraph/pregel/_loop.py#L1063-L1109)。恢复时[按中断编号分发](https://github.com/langchain-ai/langgraph/blob/452cf7cd7941c826eac700af27374650198dca13/libs/langgraph/langgraph/pregel/_algo.py#L1321-L1329)。能正确配对答案，仍然可能重跑暂停前的代码。

**实测。** “地区”和“含税”分别在两个并行节点。每个节点在 `interrupt` 前后各追加一行到本地文件。每次调用使用一个新 Python 进程，复用同组 SQLite 文件。不同组各用空目录。

| 提交方式 | 每次调用结束后的待答项 | 地区节点暂停前写入 | 含税节点暂停前写入 | 暂停后写入 |
| --- | --- | ---: | ---: | --- |
| 先答含税，再答地区 | 两项 → 仅地区 → 无 | 3 次 | 2 次 | 各 1 次 |
| 同时回答两题 | 两项 → 无 | 2 次 | 2 次 | 各 1 次 |

两组最终均得到 `region=east`、`tax=yes`。分批提交时，单答含税也让仍未获答的地区节点再执行一次。如果把“申请订单号”写在这里，同一报价就可能消耗多个订单号。即使把写入挪到批准之后，远端已成功但节点保存前崩溃仍有风险，见[官方副作用说明](https://docs.langchain.com/oss/python/langgraph/interrupts#side-effects-called-before-interrupt-must-be-idempotent)。本次只测正常退出后重开，未模拟写入途中断电。

## 回到 OrchMesh 的报价任务

1. **同一次提问里有多道题。** 沿用 Harness 对一次调用的[完整答案校验](../../apps/server/src/orchmesh/platform/pauses.py#L167-L201)。[当前投影](../../apps/server/src/orchmesh/platform/views.py#L28-L54)用题目标题作题号。若日后允许改标题或翻译，建议另存稳定题号，并保留向 Harness 原标题的映射。
2. **同一轮同时等答案和库存。** 各调用可分别结算。所有待办齐备后，[原任务才取得下一轮的执行权](../../apps/server/src/orchmesh/platform/lifecycle.py#L200-L241)。另一子任务有自己的暂停批次，仍能独立推进。普通问题[默认有效期一天，可配置](../../apps/server/src/orchmesh/config.py#L126)。核实项没有自己的期限，若同批仍有普通问题逾期，该批未结项会一起关闭。等待前[保存并释放工作区](../../apps/server/src/orchmesh/platform/durable.py#L196-L226)。这里的暂停发生在智能体交出待办后。[产品记录](../product/agent-platform-discovery.md#L189)仍把停止和恢复入口列为待设计事项，不能据此承诺手动冻结正在运行的命令。
3. **手机交答案后掉线。** 先刷新[当前有效待办](../../apps/server/src/orchmesh/platform/views.py#L10-L54)。题目消失也可能是过期、停止或另一端提交。若要确认刚才的回答，沿用原任务、暂停批次、调用号和原答案重试。已结算且答案相同可返回成功，即使下一轮已出现同名问题。不同的有效答案返回冲突。[跨轮用例](../../apps/server/tests/test_chat_questions.py#L43-L56) · [事务回滚用例](../../apps/server/tests/test_task_admission.py#L55-L71)
4. **需要批准发送时。** 建议由服务端固定接收人、内容及附件版本、对应工具与连接、批准人及有效期。审批通过后执行前重新核对权限和任务是否仍有效。内容变化、撤权或停止都不能按旧许可派发。继续使用[操作意图与回执](../../apps/server/src/orchmesh/platform/operations.py#L116-L196)。回执先到可直接结算，知悉未知先到则保留未知，迟到回执不能让助手再次发送。[三种先后次序](../../apps/server/tests/test_session_lifecycle.py#L56-L128)

最值得补的一组验收是两台设备分别显示同一份待发报价。在一端修改附件，另一端批准旧内容，核对外部发送计数为零。再批准新版，模拟远端已收但本地丢失回执，重连并知悉结果未知，核对计数仍为一。这是未来审批功能的验收建议。

## 复验

<details>
<summary>运行 LangGraph 对照实验，仅需 uv 和临时目录</summary>

把以下内容保存为 `probe.py`。脚本用真实中断编号提交答案，`region` 和 `tax` 只在探针里用来查找编号。

```python
# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["langgraph==1.3.5", "langgraph-checkpoint==4.4.1",
#                 "langgraph-checkpoint-sqlite==3.2.0"]
# ///
import sys
from typing import TypedDict
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import START, StateGraph
from langgraph.types import Command, interrupt

class Quote(TypedDict, total=False):
    region: str
    tax: str

def ask(key):
    def node(state):
        with open("calls.txt", "a") as f:
            print(key, "before", file=f)
        answer = interrupt(key)
        with open("calls.txt", "a") as f:
            print(key, "after", file=f)
        return {key: answer}
    return node

g = StateGraph(Quote)
for key in ("region", "tax"):
    g.add_node(key, ask(key))
    g.add_edge(START, key)
cfg = {"configurable": {"thread_id": "quote-1"}}
with SqliteSaver.from_conn_string("state.sqlite") as db:
    graph = g.compile(checkpointer=db)
    ids = {i.value: i.id for i in graph.get_state(cfg).interrupts}
    answers = dict(pair.split("=", 1) for pair in sys.argv[1:])
    arg = Command(resume={ids[k]: v for k, v in answers.items()}) if answers else {}
    out = graph.invoke(arg, cfg, version="v2")
    print(sorted(i.value for i in out.interrupts), out.value)
```

在同一目录运行以下命令。每组临时目录中会留下合成数据 `state.sqlite` 和 `calls.txt`，无模型调用。

```sh
set -e
export LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
script="$PWD/probe.py"
for mode in split together; do
  (
    cd "$(mktemp -d)"
    uv run --no-project --script "$script"
    if [ "$mode" = split ]; then
      uv run --no-project --script "$script" tax=yes
      uv run --no-project --script "$script" region=east
    else
      uv run --no-project --script "$script" tax=yes region=east
    fi
    sort calls.txt | uniq -c
  )
done
```

</details>

<details>
<summary>运行 OrchMesh 现有问答、停止和操作回执测试</summary>

本次 9 项通过，另有一条 FastAPI 引用 OpenTelemetry 旧接口的弃用警告。[测试夹具](../../apps/server/tests/conftest.py#L12-L37)使用临时数据目录。仅覆盖确定性 HTTP 和业务事务，未运行 PostgreSQL 服务重启、真实模型或浏览器验收。

```sh
cd apps/server
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q -p no:cacheprovider \
  tests/test_chat_questions.py \
  tests/test_task_coordination.py::test_multiple_waits_freeze_different_snapshots_and_atomic_answer \
  tests/test_task_admission.py::test_answer_and_wakeup_rollback_allow_a_different_retry \
  tests/test_task_admission.py::test_failed_stop_does_not_revoke_writers_until_commit \
  tests/test_session_lifecycle.py::test_review_and_receipt_race_preserves_one_resolution_and_blocks_resend
```

</details>
