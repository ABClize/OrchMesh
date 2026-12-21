# 一个问题没答完，换设备或重启后会怎样

2026-12-21 · [设计取舍](human-interaction-20261221.md) · [运行脚本](../../.scratch/task-data-model/human_run.sh) · [服务实验](../../.scratch/task-data-model/human_service.py)

在 OrchMesh `b1f4b5f` 的临时副本启动真实 FastAPI、DBOS 3.9.0、PostgreSQL 16.10、Pydantic AI 2.83.0 和 Harness 0.83.0。两个 HTTP 客户端可以分别登录或对同一待办并发提交。每组使用独立数据库、新建账号和临时数据目录。模型为[本机脚本服务](../../scripts/acceptance/harness.py#L18-L107)，MCP 使用[本机 SDK 服务](../../scripts/acceptance/mcp_recovery.py#L14-L65)。模拟工具每次收到请求就在服务端列表追加一条记录，随后按测试指令返回或阻塞。

**判断一次操作发生了几次，数的是 MCP 服务端收到的调用。** 真实的模型选择、第三方写入和浏览器行为没有在这六组里验证。这里说“换设备”代表另一个客户端重新取得服务端快照，不包含手机页面实测。

## 六组结果

| 运行参数 | 副本 | 可重复观察到的结果 |
| --- | --- | --- |
| `base` | 原代码 | 两个提问调用，第一项收到两份相同回答都返回 200。杀掉 API 进程并强制停止、再启动同一 PostgreSQL 容器，重新登录只剩第二项。同一项相反回答并发返回 200、409 各一次。模型总共收到两次请求，分别是初次和答齐后的继续 |
| `boundary` | 原代码 | MCP 收到请求后杀掉 API。恢复进入核实，用户知悉后模型换调用号重提原参数，工具仍只收到一次。同一对话新建另一根任务再请求相同参数后，计数变成两次 |
| `mixed` | 原代码 | 同一批有普通问题和结果未知的操作。4 秒后问题超时，任务变 `expired`，任务列表没有待办和等待原因，聊天快照无待办，错误为“提问已超时。”。操作表仍有空回执，旧核实卡提交返回 409 |
| `notice` | [只读提醒副本](../../.scratch/task-data-model/human-notice.diff) | 重做 `mixed`。操作仍在等待时额外提醒数为 0。超时后查询同一对话额外提醒数为 1，另一对话为 0 |
| `cancel` | 同一只读提醒副本 | 问题及核实都未解决时用户停止。任务结束为 `cancelled`，没有任务错误，可操作项已关，空回执仍在。该对话提醒数为 1，另一对话为 0 |
| `variant` | 只读提醒和[审批补丁](../../.scratch/task-data-model/human-approval.diff)组合 | 一次按需发现的 MCP 调用和一个问题同时挂起。允许、拒绝、并发提交、已批准时重启、停止、撤权、远端执行后中断这几条路径均通过。详见下表 |

`base` 还断言另一账号提交返回 404，旧批次返回 409，错题和用“知悉”代答返回 422。答过的一项在整批完成或停止后按原值重试仍返回 200。用户停止前答过一题，未答那题在停止后返回 409。单独设置 3 秒问题时限，剩余题过期后任务结束，模型没有再次收到请求。以上都使用[真实回答入口](../../apps/server/src/orchmesh/main.py#L561-L572)。

[重复调用实验](../../.scratch/task-data-model/human_service.py#L191-L223)特意让脚本模型在新增用户请求后重提同一工具。第二次发生在另一根任务，**没有观察到 DBOS 同一工作流重放导致重发**。当前[拦截查询](../../apps/server/src/orchmesh/platform/operations.py#L66-L136)在原任务和同一协作树内起作用。常规查阅可以重复，对确有外部影响的写入则要提示原来那次可能已经执行。

[提醒副本](../../.scratch/task-data-model/human-notice.diff)只在会话快照中增加 `unknown_operations`，统计当前账号、当前对话下已结束任务中缺少回执或仅确认知悉的操作。它不改变工作流，也不开放已结束的答复入口。超时和取消覆盖了空回执，组合实验也验证了用户确认知悉后，即使任务成功交付，仍保留一条未知提醒。产品实现应给出用户能核对的目标、时间和来源，避免每次事件流刷新都重算全部历史。这里只验证可从现有记录投影，未实现卡片或性能优化。

## 事前审批如何接进在用的运行路径

[审批原型](../../.scratch/task-data-model/human-approval.diff)只改临时副本的建表约束和五个 Python 文件。用 `Tool.requires_approval` 标记合成工具，给 `PendingAction` 增加 `approval`。接收端只允许严格布尔决定。恢复时分开 `calls` 与 `approvals`，交给原会话的 `deferred_tool_requests.build_results`。现有 DBOS 工作流、会话存储、MCP 发现、操作登记和回执代码保持原样。没有增加审批表、调度器或模型调用。

| 场景 | 观察 |
| --- | --- |
| 假冒决定 | 用问卷、知悉、数字 1 或附加改参字段提交审批，或用批准回答问卷，都返回 422 |
| 拒绝 | 答齐后模型收到 `DENIED_BY_OWNER`，MCP 服务端计数 0 |
| 双击批准，再重启 | 两个相同批准都成功，改成拒绝返回 409。另一问题没答前没有调用，重启 API 和 PostgreSQL 后仍没调用。回答最后一题，服务端只执行一次，模型同时收到问题答案和服务端随机生成的凭证 |
| 批准后停止 | 另一题未答时停止，任务取消，旧卡片返回 409，计数不变 |
| 远端已收到，API 未收到回执 | 杀掉 API 并重启。原工具调用号再次出现，换了新的 `pause_id`，类型变成核实。原批准按旧编号重提仍返回 200。用新编号提交“批准”返回 422，提交“已知悉”后模型收到 `unknown`，服务端没有再收到请求 |
| 批准后撤权 | 答完最后一题前禁用默认助手使用的 MCP 连接。`read_turn → profiles` 拒绝读取，任务以失败结束，未增加调用。这里没有验证发布助手使用作者连接的所有撤权时序 |

**这个原型不能直接上线。** 特定工具名、订单号只用于测试。应用需要按可信工具定义判断风险和生成预览，不能让模型自行声明安全。副本复用了提问超时，没有独立授权有效期、实际目标和版本摘要比对、跨任务核实、单次许可消费约束或前端契约。也没有解决外部系统已接受操作后平台无法撤回的问题。

## 既有用例复验

| 运行范围 | 结果 |
| --- | --- |
| 后端九个相关测试文件 | 72 项通过，一条 FastAPI 引用 OpenTelemetry 的弃用提醒 |
| 前端 `ChatQuestions`、`QuestionCard`、`Chat`、`TaskQuestions` | 4 个文件 19 项通过 |
| [协作](../../scripts/acceptance/collaboration.py) | 4 个任务共用 1 个模型名额，复用者取消，恢复后答题完成 |
| [故障与截止](../../scripts/acceptance/task_failures.py) | 并发受理、提交回滚、运行时限和进程恢复等断言通过 |
| [MCP 恢复](../../scripts/acceptance/mcp_recovery.py) | 按需加载、SSE、丢回执恢复、同根跨助手重复拦截通过 |
| [Skill 审核](../../scripts/acceptance/skill_review.py) | 8 路并发提交产生一份待审快照，8 路并发审批只发布一次，另含审核回滚和撤回竞争 |

既有回归使用当前基线。两个实验补丁只做针对性的服务验证。框架层另有 [DBOS 进程实验](human-interaction-dbos-20261221.md)、[Harness 与 Pydantic AI 反例](human-interaction-pydantic-20261221.md)和 [LangGraph 三进程实验](human-interaction-peers-20261221.md)。各组相互独立，未累加成“全部测试数”。

## 复现

在仓库根目录使用已安装锁定依赖的环境、可用 Docker 和 PostgreSQL 16.10 镜像。服务脚本用 `git archive` 导出固定提交，运行结束清理临时目录和实验容器。复现时需要脚本同目录下的 [context_service.py](../../.scratch/task-data-model/context_service.py) 辅助文件。请勿把实验补丁应用到开发库。

```sh
bash .scratch/task-data-model/human_run.sh
bash .scratch/task-data-model/human_run.sh regression
(
  cd apps/web
  node_modules/.bin/vitest run src/features/chat/{ChatQuestions,QuestionCard,Chat}.test.tsx src/features/observation/TaskQuestions.test.tsx
)
for test in skill_review collaboration task_failures mcp_recovery
do
  PYTHONPATH="$PWD/apps/server/src" apps/server/.venv/bin/python -B "scripts/acceptance/$test.py"
done
```

如只复现混合超时和审批，可运行 `bash .scratch/task-data-model/human_run.sh mixed variant`。刻意撤权会出现一次 `PlatformToolError`，对应“未授权，未执行”的断言。故障场景主动终止测试进程，不能借此推断任意停机时长、版本升级、真实浏览器及外部供应商都已通过验收。
