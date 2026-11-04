# 聊天指定技能与 MCP

技能与 MCP 采用各自的 DSH 交互语义：用户用 `/技能名` 显式调用技能；已启用的 MCP 连接自动注册工具，由模型按需调用。MCP 没有草稿、审核、发布或聊天选择步骤。

## 指定技能

`GET /api/capabilities?conversation_id=...` 返回当前用户可选择的已发布技能、本人私有草稿及当前智能体已绑定的版本。只返回官方解析结果中允许用户调用的技能；私有草稿不会出现在其他用户的选择器中。

输入框使用 assistant-ui 的 TriggerPopover 处理 `/` 菜单、搜索、鼠标和键盘选择，插入原生 `/技能名`。不再提供单独的技能按钮。选择对应的 ID、种类和 revision 随本轮输入传给服务端；在浏览器恢复草稿时也保留选择，并按账号和对话隔离。删除调用文本后，不发送已删除的选择。

```json
{
  "text": "/report-proof 整理报告",
  "request_id": "client-request-id",
  "skills": [{"id": "catalog-or-draft-id", "revision": "bundle-digest", "kind": "published"}]
}
```

FastAPI 在任务受理事务里检查所有权、调用权限和版本，冻结实际文件包引用。相同 request_id 不能替换为另一项技能选择。手输 `/技能名` 同样有效：优先保持当前智能体绑定版本，其次解析公开目录；仅本人存在的私有技能可以被解析，同名私有草稿需要从菜单明确选择。智能体或试用对话已固定的同名版本不能被临时选择替换。

任务仍由官方 DSH `dsh-tool-skill` 在直接用户输入边界加载技能。平台不拼接技能正文冒充模型消息，不解析助手或工具回复来触发技能。

## MCP 地址管理

侧栏 MCP 页管理本人连接，表单直接展示名称、传输方式、服务地址、访问令牌和自定义请求头，不折叠字段。传输方式可选 Streamable HTTP（默认）或 SSE（旧版 HTTP+SSE）；名称和鉴权可选。默认启用，支持编辑、测试连接、启停和删除。鉴权信息保存后不回传，留空保持已有凭据，清除鉴权需要明确选择。

| API | 操作 |
| --- | --- |
| `GET /api/mcp` | 列出本人连接，返回地址、启用状态和最近连接检测结果 |
| `POST /api/mcp` | 添加地址；transport 为 streamable-http 或 sse；可选 name、token、headers |
| `PUT /api/mcp/{id}` | 直接更新连接设置 |
| `PUT /api/mcp/{id}/state` | 设置 enabled |
| `POST /api/mcp/{id}/probe` | 连接并读取工具列表，不调用业务工具 |
| `DELETE /api/mcp/{id}` | 删除本人连接 |

每个任务启动时读取该用户当前启用的连接。Streamable HTTP 由锁定版本的官方 `@deepseek-ai/dsh-mcp-client` 连接；该 DSH 版本没有旧 SSE 入口，因此 SSE 由 `mcp-sse.mjs` 使用官方 `@modelcontextprotocol/sdk@1.32.2` 的客户端及 SSE 传输，并复用 DSH 的公开 `createMcpToolDefinition` 进行工具注册、结果校验和内容投影。SSE 的工具发现支持分页和列表变更通知，鉴权请求头同时覆盖初始 GET 和后续 POST，启动有超时，任务结束后关闭连接并注销工具。两者均不自动重放业务调用，没有额外的模型循环或调度队列，也不需要用户在每轮聊天中选择 MCP。编辑和启停影响后续启动的任务；正在执行的任务使用已打开的连接。

连接配置直接保存在用户所属的 McpServer 记录，传输方式随加密配置保存；未提供 transport 的旧记录按 Streamable HTTP 读取，局部编辑时保持既有传输方式。鉴权信息加密存储，API 列表和 Task 定义不包含凭据。没有 MCP 草稿或版本目录。不接受本地命令、宿主路径或 stdio 参数。OAuth 登录和本地 stdio 接入尚未实现。

## 验证

- 确定性测试：`test_capabilities.py` 检查私有隔离、地址直改、自动加载范围、技能所有权、显式调用限制、冻结技能版本和重复受理。
- 协议集成测试：`test_mcp_runtime.py` 使用官方 MCP Server SDK 分别提供 Streamable HTTP 与旧 SSE 临时服务，通过 DSH 工具桥发现并执行工具，检查调用只发生一次、连接被释放，并验证两种传输的鉴权检测及 SSE GET/POST 请求头。未调用真实模型。
- 浏览器与真实模型验收分别记录在本机 `.data/acceptance/capability-picker-20261104/`，保留明确标注的验收对话和测试连接。
