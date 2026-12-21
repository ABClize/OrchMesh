# 运行时怎样删掉手写工具目录和分派

2026-12-21 · OrchMesh `b1f4b5f` · [复现脚本](../../.scratch/task-data-model/runtime_tools.py) · [按需加载能力](assistant-capabilities-20261221.md) · [草稿与审批](agent-authoring-pydantic-20261221.md) · [工具副作用](tool-effects-pydantic-20261221.md)

**实施进度**　`orchmesh-v2.5` 已完成[正式改造](../architecture/agent-platform-v2.md#工具怎样注册和执行)和[服务验收](../development/task-runtime-v2.md#2026-12-21-工具体系验收)。下文实验与复现脚本对应重构前的基线。

**本地工具直接写成带类型的函数，按本轮授权放进 `FunctionToolset`。保留 Agent 启动时登记的 `DynamicToolset`，让 DBOS 继续记录工具调用。** 用原版的查 Skill 和等待子任务做对照，前者仍用 5 个步骤，后者仍用 3 个步骤就交出等待请求。可以去掉自定义参数格式和两层按名字分派。迁移前要解决两件事，等待参数从哪里拿，错误内容给谁看。

## 一次等待，少经过哪些地方

现在先[手写参数字典](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/tools.py#L108-L134)，再[转换 JSON Schema 并按工具名筛选](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L50-L100)。[注册函数](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L167-L205)把工具全部变成 `**args`，自己校验、挑来源。[本地分派](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/tools.py#L431-L466)再挑一次名字，核对协作权限和数量，抛出 `CallDeferred`。最后[从原始消息里重读参数](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L288-L323)。

把模型能填的字段写在函数上。工作身份从 `ctx.deps` 取得，模型不能指定任务的写入代次。以下摘取[实验函数](../../.scratch/task-data-model/runtime_tools.py#L70-L124)和[装配](../../.scratch/task-data-model/runtime_tools.py#L179-L236)的主要逻辑，省略计数和拒绝访问的错误映射。

```python
Targets = Annotated[list[str], Field(min_length=1, max_length=128)]

async def wait_for_tasks(
    ctx: RunContext[Access], task_ids: Targets, mode: Literal["any", "all"] = "all"
) -> None:
    """Wait for any or all specified tasks. Return statuses only."""
    async with runtime.current().db.sessions.begin() as session:
        await authorized(session, ctx.deps.token, collaboration=True)
    raise CallDeferred(metadata={"wait": {"task_ids": task_ids, "mode": mode}})

def available(ctx: RunContext[Access]) -> FunctionToolset[Access]:
    group = FunctionToolset[Access](sequential=True)
    if ctx.deps.author:
        group.add_function(find_skill)
    if ctx.deps.collaboration:
        group.add_function(wait_for_tasks)
    return group

# 构造 Agent 时传给 toolsets，在 DBOS.launch() 前完成
DynamicToolset(available, id="catalog", per_run_step=False)
```

这里把两项工具放在一起是为了单独比较注册方式。按[前一轮能力分组](assistant-capabilities-pydantic-20261221.md)，实际产品可把两者分别交给创建和协作的 `DynamicCapability`。一项工具只注册一次。[框架从函数签名生成参数声明][signature]，[绑定校验器和处理函数][functions]，普通多参数签名没有 `**kwargs` 时[默认拒绝多余字段][envelope]。无需自己实现 [`AbstractToolset.get_tools` 和 `call_tool`][custom]。有自定义发现协议且要自己控制调用过程时才值得用它。

[DBOS 的引擎配置][dbos]和[工具集包装代码][dispatch]只自动包装动态工具集和 MCP 工具集。直接注册静态 `@agent.tool` 或 `FunctionToolset` 的普通函数，执行时少了这层步骤记录。上轮[进程中断实验](tool-effects-pydantic-20261221.md)已复现静态函数重新执行。[本轮输入](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/durable.py#L39-L81)只需给本地工具保留授权事实、身份和必要修订。工厂按这些数据装配，避免查询数据库和远端。[实际执行时](../../apps/server/src/orchmesh/platform/coordination.py#L91-L101)继续核对账号、任务归属、代次和权限。对照[官方 DBOS 文档](https://pydantic.dev/docs/ai/harness/dbos/)。

## 哪些检查能移交给框架

用 `FunctionModel` 主动提交同样的参数。原版通过真实 `agent.prepare` 取出两项声明，走 `agent.tool → tools.invoke`。类型版跳过这两层，查 Skill 仍进入 [`skill_tools.manage`](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/skill_tools.py#L132-L180)，沿用作者判断和实际 SQL。等待直接使用 `authorized` 与 `CallDeferred`。[实验输入与断言](../../.scratch/task-data-model/runtime_tools.py#L341-L405)。

| 输入或检查 | 原版 | 直接写类型签名 |
| --- | --- | --- |
| 查「 地图 」，每页 1 项 | 去除首尾空格，查出测试 Skill | 返回内容完全一致。两组均为列工具、请求模型、调用工具、列工具、请求模型 |
| 看模型收到的声明 | 分页上下限写在说明里，等待数量上限在函数里 | Schema 含 `limit` 的 1 至 50、`offset` 下限 0、查询最长 200 字符、任务数 1 至 128 |
| 12 组非法输入，包括布尔值、字符串页长、整数越界、未知字段和范围、空列表、129 项、非法模式 | 全部被拒，工具返回带 `error` 的字典，框架记录 `success` | 全部在进入类型函数前被拒，框架记录 `retried`，原因 `validation_error` |
| `limit=3.0` | 接受，查询时转为整数 3 | `Field(strict=True)` 拒绝浮点数。迁移会收紧这类输入 |
| 省略等待模式 | 生成 `mode="all"` 的待办 | 同样生成待办，函数已经取得该默认值 |

**三个容易混淆的开关。** [对照实验](../../.scratch/task-data-model/runtime_tools.py#L407-L443)把字符串 `"3"` 交给三种函数。普通 `int` 加 `Tool(strict=True)` 仍转成整数 3。这个参数约束[支持严格生成的模型服务](https://pydantic.dev/docs/ai/tools-toolsets/tools-advanced/#strict-mode)，本地拒绝类型转换要用 `Field(strict=True)` 或严格的参数模型。[`Tool.from_schema`][schema]原样把字符串交给了回显函数。给它加 `args_validator`，显式使用 `Draft202012Validator`，才拦住同一输入。

对有类型的函数再加业务 `args_validator`，合规查询多一个 `validate_args`，共 6 步。拒绝时只有校验步骤，没有 `call_tool`。[源码][validate]显示类型校验还会在真正调用时运行。普通读工具无需为每个字段再配一个校验器。审批前必须确认参数时，参考[动态审批实验](agent-authoring-pydantic-20261221.md)。

## 为什么等待不能再读一遍模型参数

[单参数模型的官方说明](https://pydantic.dev/docs/ai/tools-toolsets/tools/)展示了平铺的声明。例如 `wait_for_tasks(ctx, request: Wait)` 对外展示顶层 `task_ids` 和 `mode`。但为了支持序列化后再次校验，[2.83.0 也接受只有一个参数名的外层对象][envelope]。

[实际传入](../../.scratch/task-data-model/runtime_tools.py#L421-L435) `{"request":{"task_ids":["child"]}}`，三组的 JSON Schema 都判不合规。原版和直接多参数签名均拦截。单模型参数即使设 `strict=True, extra="forbid"`，仍进入函数并暂停。此时 `calls` 和 `validated_args` 都保留外层 `request`，现有 `agent.actions` 抛 `KeyError("task_ids")`。这是迁移时才会引入的问题。

另一个差别是[通用字段说明][deferred]提到 `validated_args` 包含默认值，但 [DBOS 动态工具在工作流侧只解析参数][parse]。本次省略 `mode` 时，工具得到 `all`，返回的 `validated_args` 却只有 `task_ids`。选择多参数签名可以挡住外层对象。把函数实际用过的等待参数写进 [`CallDeferred.metadata`][metadata]，还能省掉第二次取默认值。平台只在识别到受信等待工具后按调用号取这份数据，仍由 [`pause`](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/pauses.py#L83-L135) 检查目标属于本次协作、去重和检测循环。

[授权和恢复断言](../../.scratch/task-data-model/runtime_tools.py#L445-L495)覆盖了三个边界。

- 故意猜被隐藏的两个名字，均未进入函数，也没有 `call_tool` 记录。给无权测试任务错误地显示工具，函数进入后仍被实际作者或协作检查拒绝，模型收到 `failed`。
- 从成功查询的最后一个模型步骤调用 `DBOS.fork_workflow_async`。只重新请求了一次脚本模型，复用了之前的结果，查询函数未重进。
- 等待一个已完成的子任务，`mode="any"`。用[项目会话序列化](../../apps/server/src/orchmesh/platform/history.py#L69-L75)往返，按元数据构造 `Action`，真实写入暂停，再由 [`lifecycle.advance`](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/lifecycle.py#L200-L241) 取回结果。写入代次加一，按同一个调用号传回 `DeferredToolResults`，模型收到子任务已成功，等待函数没有再次执行。

## 迁移前先处理错误展示

类型工具默认生成的重试结果含错误的输入值。[当前投影](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/transcript.py#L70-L102)对上述 12 个 `retried` 全部给出 `isError=false`。改注册方式前先让投影读取 `ToolReturnPart.outcome`，兼顾 `failed`、`retried` 和尚未迁移的错误字典。另行保留业务操作状态。

用测试标记作为未知字段值，[两个错误钩子](../../.scratch/task-data-model/runtime_tools.py#L152-L165)分别捕获了不同阶段的异常。没有显式 `args_validator` 时，类型错误在 `call_tool` 内发生，触发 `on_tool_execute_error`。有校验器时，错误提前触发 `on_tool_validate_error`。两者改抛固定文案的 `ModelRetry` 后，[重试结果不再回显标记](../../.scratch/task-data-model/runtime_tools.py#L407-L412)。但 [DBOS 步骤输出已保留输入值][capture]，原始工具调用也仍含参数。还要单独处理[调用参数展示](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/transcript.py#L38-L66)和持久记录的访问范围。按[现有脱敏规则](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/tool_errors.py#L17-L43)只公开获准字段及错误类别。

实验钩子只用于这两个无外部写入的工具。[执行错误钩子][hooks]也可能收到业务函数执行后的异常。写操作只在确认未执行且允许纠正时提示重试，结果不明时走核实流程。不要把所有 `ValidationError` 统一转成重试。

## 迁移清单

| 位置 | 可以删或合并 | 继续由平台负责 |
| --- | --- | --- |
| [`tools.py`](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/tools.py#L13-L303) 和 [`agent.py`](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/agent.py#L167-L205) | 13 个本地工具逐个换成函数。收掉 `definitions`、`object_schema`、按名字过滤的 `COLLABORATION` 和通用 `tools.invoke`。将局部指引放到函数说明或能力内 | 共用授权上下文和[操作号、回执](../../apps/server/src/orchmesh/platform/operations.py#L21-L63)。保留[站内写入事务](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/tools.py#L490-L502)及代理任务自己的委派事务 |
| [Skill 查询](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/skill_tools.py#L19-L28)、[工作区](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/workspace_tools.py#L28-L118)、[网页](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/web_tools.py#L196-L212) | 查询参数约束与 `SkillSearch` 共用，拆出各自入口，去掉 `manage` 内按工具名选功能的分支。复用已有工作区参数模型，省去导出成字典后再组装的步骤 | 只有查询实测过。保留作者权限、绑定版本、[路径、交付与写入保护](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/workspace_tools.py#L243-L305)及网络目标检查 |
| [外部 MCP](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/remote_tools.py#L81-L112) | 将 `from_schema` 和 JSON Schema 校验收进外部工具适配器。官方 [MCPToolset 的参数校验器][mcp]只要求[字符串键字典][dict]，不能代替逐项约束 | 远端 schema 限制、[连接复核、意图登记、回执和未知结果](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/remote_tools.py#L167-L198) |
| [现有声明测试](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/tests/test_skills.py#L328-L339) | 改为核对模型实际收到的声明和工具能否进入，覆盖无权猜名、错误和恢复 | 此次未修改生产代码。改变步骤序列或消息形状时遵循[执行版本切换规则](../development/task-runtime-v2.md#L85) |

## 复现范围

```sh
PYDANTIC_AI_NO_BANNER=1 PYTHONPATH=apps/server/tests:apps/server/src \
  apps/server/.venv/bin/python -B .scratch/task-data-model/runtime_tools.py
```

Pydantic AI Slim 2.83.0、Pydantic 2.14.1、DBOS 3.9.0。通过 GitHub 的 [v2.83.0 对应提交](https://github.com/pydantic/pydantic-ai/tree/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai)逐个比对本地 590 个 Python 文件，Git 对象摘要一致。46 次显式工作流加 1 次分叉，断言、Ruff 格式与检查、Pyright 均通过。脚本模型禁用真实模型请求，临时 SQLite 记录 DBOS 步骤，内存 SQLite 存合成任务和 Skill。未运行完整服务、PostgreSQL、外部 MCP、虚拟机或浏览器。未模拟进程崩溃、未完成子任务的跨进程唤醒及真实模型选择工具。

[signature]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_function_schema.py#L396-L480
[functions]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/toolsets/function.py#L933-L965
[envelope]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_function_schema.py#L1199-L1270
[custom]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/toolsets/abstract.py#L274-L290
[dbos]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_spec.py#L9-L26
[dispatch]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_base.py#L2396-L2420
[schema]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/tools.py#L612-L666
[validate]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_toolset.py#L417-L471
[deferred]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_deferred.py#L48-L85
[parse]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_toolset.py#L1388-L1426
[metadata]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/exceptions.py#L190-L210
[capture]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_toolset.py#L682-L714
[hooks]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/tool_manager.py#L1026-L1046
[mcp]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/mcp.py#L1637-L1682
[dict]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/mcp.py#L682-L686
