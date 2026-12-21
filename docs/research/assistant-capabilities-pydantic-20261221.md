# 默认助手按需加载一组工具，DBOS 能否继续接管

2026-12-21 · OrchMesh `b1f4b5f` · [探针与断言](../../.scratch/task-data-model/capability_dbos_probe.py) · [创建和修改草稿](agent-authoring-20261221.md) · [存稿校验与审批](agent-authoring-pydantic-20261221.md)

**可以。建议在默认助手创建时注册一个 `DynamicCapability`，每轮根据平台已授予的权限决定是否提供「创建助手」这一组。** 有权限时，模型先看见一句介绍。它调用 `load_capability` 后，下一次模型请求同时拿到创建指引、查稿和存稿工具。没有权限就返回 `None`，新会话连这一组的介绍也没有。独立的 MCP 工具仍用已有 `ToolSearch` 搜索。

这是一项接入建议。下文实测用真实 DBOS、脚本模型和合成工具，未切换业务运行代码。

## 接入现有助手

[现有装配](../../apps/server/src/orchmesh/platform/agent.py#L244-L285)保留 DBOS、AskUser、ToolSearch、请求检查和 `DynamicToolset(id="catalog")`。从常驻目录取出归属这一组的本地工具，避免加载时名字冲突。用同一份[受理后生成的目录](../../apps/server/src/orchmesh/platform/agent.py#L74-L115)和受信 Skill 修订生成能力。下例对应[小实验的 simple 分支](../../.scratch/task-data-model/capability_dbos_probe.py#L208-L223)，函数及字段为示意。

```python
def creator(ctx):
    if not ctx.deps.can_author:
        return None
    return Capability(
        id="agent-creator",
        description="用户要创建或修改可复用的助手时加载。",
        instructions=ctx.deps.creator_instructions,
        tools=creation_tools(ctx),
        defer_loading=True,
    )

# 与 DBOSDurability、AskUser、ToolSearch 一同传给 Agent(capabilities=...)。
DynamicCapability(creator, id="authoring")
```

- 外层 `authoring` 标记供 DBOS 注册的步骤。内层 `agent-creator` 是模型加载和历史匹配的能力 ID。[官方 DynamicCapability][dynamic]自带稳定的动态工具集。把 `defer_loading=True` 设置在返回的能力上，设在外层包装器会报错。构造时绑定，在 DBOS 启动前完成。
- [官方 Capability][cap]负责把说明、指令和函数归在一起。[DynamicToolset][toolset]决定哪一轮或哪一步重建工具集。默认情况下，`DynamicCapability` 的工厂每次运行解析一次，`DynamicToolset` 工厂默认每步解析。需要按轮固定时，显式设 `per_run_step=False`。这仍允许多次列出工具。
- 把权限、选中的快捷入口、指引正文或可重放的数据放入 [read_turn](../../apps/server/src/orchmesh/platform/durable.py#L39-L81) 产生的不可变输入。工厂、钩子和本地搜索都从这份输入取值，避免在重放时查询外部系统。写入时沿用[任务身份](../../apps/server/src/orchmesh/platform/authoring.py#L6-L26)、[实际存稿检查](../../apps/server/src/orchmesh/platform/tools.py#L306-L340)及[操作回执](../../apps/server/src/orchmesh/platform/tools.py#L490-L502)。避免从用户文本、工具返回或第三方 Skill 自行授予创建权限。
- 用户显式选择 `/agent-creator` 且通过权限检查时，用常驻能力的 [before_run](../../.scratch/task-data-model/capability_dbos_probe.py#L233-L246) 调用 `ctx.load_capability("agent-creator")`。首个模型请求就能存稿。避免同一份创建 Skill 同时作为文件目录项和能力反复提示。

## 两个入口能否共存

[实测场景](../../.scratch/task-data-model/capability_dbos_probe.py#L346-L405)用项目 [search_catalog](../../apps/server/src/orchmesh/platform/remote_tools.py#L24-L42) 做匹配。用按 MCP 命名规则注册的本地发票函数模拟远端工具，初次搜索同时填入「发票」和 `save_agent_draft`。下表列出 FunctionModel 默认配置收到的声明，省略始终存在的提问和基础工具。

| 第几次请求 | 这次能看见什么 | 脚本模型做什么 |
| --- | --- | --- |
| 1 | 创建能力简介、`load_capability`、`search_tools` | 同时搜索两类工具。结果里只有发票工具 |
| 2 | 新增 `mcp__erp__invoice`，创建指引正文仍未出现 | 调用发票工具 |
| 3 | 同上 | 加载 `agent-creator` |
| 4 | 新增完整指引、`list_agent_drafts` 和 `save_agent_draft`，发票工具保留 | 保存草稿 |
| 5 | 同上，已收到存稿结果 | 返回文本 |

1. **猜中名字也无法提前调用。** 未加载就存稿，或未搜索就调发票，两者均为 `retried`，对应函数进入次数为零。同一响应里先加载再保存，即使配置顺序执行，仍是加载成功、保存被拦下。[工具管理器][manager]在当前步核对可用性。没有待搜索 MCP 时，只出现加载入口。
2. **快捷入口可以少一次模型请求。** 单独存稿的脚本走「加载、保存、回答」共 3 次，预加载走「保存、回答」共 2 次。普通 Agent 的函数里可以调用 `ctx.load_capability`。DBOS 的动态工具步骤里调用抛 `UserError`，探针捕获了错误。改在常驻能力的 `after_tool_execute` 处理受信结果，下一次请求成功存稿。[官方加载时机][load]和[实测断言](../../.scratch/task-data-model/capability_dbos_probe.py#L413-L422)。
3. **按需展示不一定能省网络请求。** [当前 read_turn](../../apps/server/src/orchmesh/platform/durable.py#L54-L80) 在运行前已发现 MCP 工具，`ToolSearch` 处理的是已取得的候选。不同提供商可能通过原生接口携带延迟声明。[官方工具搜索](https://pydantic.dev/docs/ai/capabilities/tool-search/)及[可搜索范围][search]说明了这种差异。这里的请求数不能推算真实费用或缓存命中率。

## 同一次实验，四种装配

[构造代码](../../.scratch/task-data-model/capability_dbos_probe.py#L174-L290)保留相同的基础工具、AskUser、MCP 搜索及输出类型。以下数字来自 `DBOS.list_workflow_steps_async`，每组混合任务都实调发票和存稿各一次。普通 Agent 另用固定能力做对照。

| 方案 | 有权限但未加载时 | 新会话无创建权限时 | 混合任务 DBOS 步骤 |
| --- | --- | --- | ---: |
| fixed，固定延迟能力包住动态工具集 | 不运行创建工具工厂 | 工具集可以为空，仍显示简介，也能加载正文 | 17 |
| simple，动态能力返回带函数的延迟能力 | 构建已授权函数，未向模型展示 | 返回 `None`，简介和工具都消失 | 17 |
| factory，动态能力返回带动态工具集的延迟能力 | 只解析分组，首次加载时才构建函数 | 同上 | 17 |
| single，在原有目录给工具标记能力 ID，另传纯指引能力 | 构建整份授权目录 | 同时省去指引和工具 | 13 |

有权限的空闲任务均只有基础目录的 `get_tools` 和一次 `model.request`。混合任务的 17 步拆为 5 次模型请求、2 次实际工具调用、6 次基础目录及 4 次创建目录的 `get_tools`。单目录省下 4 次列举。**只有几个本地函数时优先用 simple，构建工具开销较大时再考虑 factory。** 两者都让指引与工具一起出现或消失。实际耗时、Token 和数据库写入量需另测。

单目录的[实测替代方案](../../.scratch/task-data-model/capability_dbos_probe.py#L190-L202)通过 `Tool.prepare` 返回 `replace(definition, capability_id=GROUP, defer_loading=True)`，同时在本轮传入只提供说明的 `Guide`。故意漏注册 `Guide` 后，搜索结果包含查稿和存稿，随后调用存稿仍被拒绝。[官方判定][owned]只在对应的延迟能力确实存在时，才把该工具排除在搜索范围外。工具自身的 `defer_loading=True` 已足以进入搜索候选，MCP 选择器无法排除它。采用这一路线要从同一授权结果生成两边的注册，并测试缺项。

## 跨轮、撤权和恢复

以下均由[探针](../../.scratch/task-data-model/capability_dbos_probe.py#L545-L617)执行。每个新运行都用项目的 [history.pack / unpack](../../apps/server/src/orchmesh/platform/history.py#L69-L75) 传递会话。

| 变化 | 观察结果 |
| --- | --- |
| 保留完整会话和原权限 | 新一轮首个请求已看见两个创建工具和发票工具，无需重新加载或搜索 |
| 降为只读，同时撤掉 MCP | 仅保留查稿。直调保存或已发现的发票都被拦下 |
| 完全撤权后再授权 | 撤权时工具消失，旧正文仍在输入中。恢复同一能力 ID 和同名工具后，首次请求又可直接存稿 |
| 用 `history.window` 去掉整个旧前缀 | 旧正文和加载记录一同消失。直调存稿被拒，需要重新加载。没有模拟所有局部截断位置 |
| 代码主动 `unload_capability(..., reloadable=False)` | 存稿和下一轮模型主动重载均被拒。旧指令仍在历史中，后续请求还能看到旧工具声明。不能以声明是否出现推断能否执行 |
| 已加载时用 AskUser 暂停，再提交回答 | 复用平台 `actions` 与 `validate_answer`。同一份待答会话分别恢复，保留写权时存稿一次，撤权时零次 |
| 从混合任务最后一个模型步骤分叉 | 四组均用 `DBOS.fork_workflow_async` 复用此前步骤，只有最后一次模型调用重跑。工厂重新解析，两个工具函数都未重复进入 |

[官方加载记录](https://pydantic.dev/docs/ai/capabilities/on-demand/)说明模型加载靠调用和返回配对，代码加载靠能力变更记录。历史复用不替代本轮授权。换不兼容的规则时，显式改变能力标识或重新加载，并核对旧指引是否仍可进入当前输入。需要隔离私有材料时单独开受控上下文。分叉实验只覆盖已完成步骤的复用，未模拟写入中断或进程崩溃。

## 为什么不在每次 run 时临时拼装

[运行时对照](../../.scratch/task-data-model/capability_dbos_probe.py#L460-L519)全部位于真实 DBOS 工作流内。普通函数运行与动态工具的持久化行为不同。

| 传入方式 | 2.83.0 实测 |
| --- | --- |
| `run(capabilities=[Capability(..., tools=[save])])` | 模型调用前抛 `UserError` |
| 同上，只传指令、工具列表为空 | 仍被拒。[Capability 保留空 FunctionToolset][empty]，而[全部工具显式退出持久化的判定][optout]要求非空 |
| 仅实现 `get_description` 和 `get_instructions` 的 `AbstractCapability` 子类 | 可按轮传入，能够按需加载正文 |
| `run(toolsets=[DynamicToolset(...)])` | 即便指定 ID 也被拒，需在构造 Agent 时注册 |
| `run(toolsets=[FunctionToolset(...)])` | 调用成功，步骤表中没有对应 `call_tool`。不可据此假设一次写入会自动被 DBOS 记录 |

参见 [DBOS 官方说明](https://pydantic.dev/docs/ai/harness/dbos/)、[能力运行时检查][runtime]和[DBOS 工具集配置][dbos]。注册在 Agent 上的 `DynamicCapability` 可以每轮返回不同工具，因为 DBOS 已经提前注册了外层动态工具集的步骤。

## 复现范围

```sh
PYDANTIC_AI_NO_BANNER=1 apps/server/.venv/bin/python -B .scratch/task-data-model/capability_dbos_probe.py
```

锁定 Pydantic AI Slim 2.83.0、Harness 0.83.0、DBOS 3.9.0。对照 [Pydantic AI 上游树](https://github.com/pydantic/pydantic-ai/tree/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai)的 590 个 Python 文件与本地安装包，Git 对象摘要全部一致。探针断言、Ruff 与 Pyright 通过。使用临时 SQLite，禁用真实模型请求。未启动生产应用、PostgreSQL、外部 MCP、BoxLite 或浏览器，未测试真实模型选择分组的准确率。

[dynamic]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/capabilities/_dynamic.py#L44-L107
[cap]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/capabilities/capability.py#L68-L146
[toolset]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/toolsets/_dynamic.py#L16-L88
[manager]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/tool_manager.py#L1070-L1141
[load]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_run_context.py#L1871-L1965
[search]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/toolsets/_tool_search.py#L379-L446
[owned]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/toolsets/_capability_owned.py#L348-L362
[empty]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/capabilities/capability.py#L165-L209
[optout]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_runtime_toolsets.py#L86-L103
[runtime]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/_base.py#L1483-L1563
[dbos]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/durable_exec/dbos/_spec.py#L9-L24
