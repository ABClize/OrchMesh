# 发布库存助手，谁能用哪个账号查哪个仓

2026-12-21 · OrchMesh `b1f4b5f` · [资源授权设计](resource-grants-20261221.md) · [目录探针](../../.scratch/task-data-model/resource_mcp_tools.py) · [服务撤权实验](resource-grants-experiments-20261221.md) · [上一次跨账号实验](context-sharing-experiments-20261221.md#L7-L21)

**建议发布时只开放已核准的操作和数据范围。** 例如作者允许库存助手用专用只读账号查华东仓，采购助手可以请它查 SKU18，拿回获准交付的数量。采购助手没有因此得到该连接，不能把账号转交给别的助手，也不能把仓库参数改成全国。若远端只有作者的个人账号，首版不允许公开共享。

## 当前代码实际绑定了什么

| 时点 | 已有行为与边界 |
| --- | --- |
| 发布 | [版本只保存连接 ID 和名称](../../apps/server/src/orchmesh/platform/mcp.py#L130-L149)。[发布页](../../apps/web/src/features/platform/Library.tsx#L322-L328)提示所有使用者共用连接账号。[上次实验](context-sharing-experiments-20261221.md#L11-L21)中，使用者没有自己的连接，子助手仍能凭作者的合成凭据完成查询。凭据本身没有出现在模型请求里。 |
| 受理 | [Task 归对话使用者，指定助手取作者绑定，默认助手取使用者启用的连接](../../apps/server/src/orchmesh/platform/admission.py#L207-L231)。[任务固定配置密文的摘要](../../apps/server/src/orchmesh/platform/admission.py#L142-L148)。换账号或地址会使旧任务的检查失败，同一发布版本的新任务仍可取得新配置。 |
| 列出与调用 | [每轮准备时发现工具](../../apps/server/src/orchmesh/platform/durable.py#L39-L79)，[按参数结构筛选](../../apps/server/src/orchmesh/platform/remote_tools.py#L95-L112)。[执行时](../../apps/server/src/orchmesh/platform/remote_tools.py#L167-L188)复查任务、连接和名称，登记操作后直接调用。没有发布时批准的工具名单。[连接开关](../../apps/server/src/orchmesh/platform/remote_tools.py#L115-L144)只约束默认助手，关闭它仍允许已绑定的助手调用。 |

[MCP 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) 允许清单随时间及请求携带的授权变化。未受信服务自报的 `readOnlyHint` 不能证明操作只读。按 [HTTP 授权规范](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)，使用 OAuth 时，MCP 服务须校验访问令牌确实签发给自己。平台登录令牌不能直接转给 MCP，MCP 也不能把收到的令牌原样转发给其他服务。平台用户、连接管理者和远端账号应分开记录。

## 本机实验发现了两处容易漏掉的检查

采用[项目锁定版本](../../apps/server/pyproject.toml#L15-L24)。下列依赖源码与本机文件的 Git 对象摘要一致。用 Python MCP SDK 的 `Server.streamable_http_app` 和 `httpx2.ASGITransport` 在进程内模拟服务，协议为 2026-07-28。每个请求核对合成账号头。测试 OrchMesh 目录函数时只替换连接工厂。另将全量目录通过 [`agent.available`](../../apps/server/src/orchmesh/platform/agent.py#L194-L205) 注册到最小 Pydantic AI Agent，用 `FunctionModel` 记录收到的工具。未启动平台、数据库或真实模型。

| 操作 | 服务记录和断言 |
| --- | --- |
| 列出 `stock`、`adjust` 和标记 `_meta.ui.visibility=["app"]` 的 `ui_only` | Pydantic AI 的 `list_tools()` 返回三个，`get_tools(ctx)` 只留前两个，按名称 `filtered` 后只留 `stock`。OrchMesh 的 `remote_tools.list_tools` 在全量、按需两种模式都保留三个，仅延迟标记不同。全量模式下模拟模型收到了 `mcp__stockroom__ui_only`，未调用它。 |
| 经筛选后的工具集调用 `stock`，再用底层工具集的 `direct_call_tool` 调用 `adjust` | 模拟服务允许两者，两次都进入业务函数。`process_tool_call` 只记录了 `stock`。新建客户端直接调 `adjust`，服务先收到 `tools/call`，随后才收到 `tools/list`。 |
| 服务撤销 `stock` 并新增 `new`，不发送变更通知 | 旧客户端仍列出 `stock`，直调时服务端再次检查并拒绝，业务函数未执行，客户端收到 `ModelRetry`。新客户端列出 `new`，已无 `stock`。另一次列举后给同名 `adjust` 新增可选参数，旧客户端直接发送调用，未先刷新。 |

1. **目录要区分界面和模型。** [MCP Apps 扩展](https://github.com/modelcontextprotocol/ext-apps/blob/298e884ec3f02daba085acdb02042d73bd00b355/specification/2026-01-26/apps.mdx#L396-L403)要求在模型目录排除仅供界面使用的工具。[Pydantic AI 2.83.0](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/mcp.py#L1611-L1662) 的 `get_tools` 已处理可见性，原始列表没有这层判断。建议保留现有发现步骤，在丢弃元数据前排除这些工具，按需搜索也只读筛选后的目录。
2. **调用要单独检查。** [名称过滤](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/toolsets/filtered.py#L24-L33)作用于目录。[普通调用](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/mcp.py#L1846-L1863)可以执行钩子，[直调](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/mcp.py#L1743-L1760)直接进入客户端。[MCP SDK 2.4.0](https://github.com/modelcontextprotocol/python-sdk/blob/4e6c17e5f16069c97778cdffe673e6fe2fafcaf7/src/mcp/client/session.py#L1211-L1262)在成功后可能补查输出结构。实验由测试代码持有底层客户端，[模型只能请求平台注册的工具](../../apps/server/src/orchmesh/platform/agent.py#L167-L205)，实验没有证明模型能任意指定隐藏工具。

## 建议先改现有三个入口

1. **发布和受理。** 扩充现有版本绑定与 `ExecutionSpec.mcps`，记录连接 ID、授权修订号、远端原名、已审定的描述与输入输出结构摘要、允许的仓库和结果接收方。个人连接只供本人授权使用。专用共享连接还要指定哪些版本和使用者可用。子任务按自己的版本取权，继承祖先的外发限制。交付结果另查接收方和转交权。
2. **发现和执行。** 在连接外部服务前筛掉无权使用的连接。目录与 `invoke` 共用同一规则，取版本、任务及当前授权的交集。沿用 [FastMCP 4.2.5 分页](https://github.com/PrefectHQ/fastmcp/blob/64f43a2f9aae44e8a94f5a4faf94e3d46324a0bf/fastmcp_slim/fastmcp/client/mixins/tools.py#L91-L143)。新增工具默认不可用，换账号、换地址或同名定义变化需重审。共享操作在调用前用同一账号重新列举比对，另查具体仓库参数。相同结构也可能改变行为，远端账号本身就应限仓、只读。
3. **撤权和恢复。** 单独提供停止共享的操作，递增授权修订号，重新开放也不复活旧任务。[操作登记事务](../../apps/server/src/orchmesh/platform/remote_tools.py#L167-L188)在网络调用前结束。撤权后拒绝新派发，已在途的请求仍可能完成。保留[回执和未决核实](../../apps/server/src/orchmesh/platform/operations.py#L116-L181)，不自动重发，再次向模型或协作者披露结果前重新检查资格。停用本地绑定与远端令牌撤销分别处理，[OAuth 撤销也可能有传播延迟](https://www.rfc-editor.org/rfc/rfc7009.html#section-2.1)。

若库存服务由自己维护，可以直接用 [FastMCP 的 `AuthMiddleware`](https://github.com/PrefectHQ/fastmcp/blob/64f43a2f9aae44e8a94f5a4faf94e3d46324a0bf/fastmcp_slim/fastmcp/server/middleware/authorization.py#L210-L302)同时过滤列表和检查调用，再在业务函数校验具体仓库。[授权组件](https://gofastmcp.com/servers/authorization)在 STDIO 下跳过检查。这里仅核对服务端源码，OrchMesh 安装的是客户端依赖，不能替第三方服务开启这些检查。首版无需另建网关。
