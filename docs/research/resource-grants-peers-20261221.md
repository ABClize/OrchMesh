# 共享助手后，谁能读文件、用账号、把资料再交给别人

2026-12-21 · OrchMesh `b1f4b5f` · [资源授权设计](resource-grants-20261221.md) · [委派上下文](context-sharing-20261221.md) · [本地实测记录](resource-grants-experiments-20261221.md)

**建议把“允许使用助手”“允许读原件”“允许转交”分别判断。** 作者发布报价助手，采购员用它查库存。公开的商品手册可以随版本提供，实时库存要按实际账号查询，采购员上传的底价表留在本次任务里。即使三个来源都出现在同一条回答中，它们也有不同的授权人和撤销方式。

默认以普通登录用户为例，另列管理员、定时任务和 API 密钥的规则。源码固定在 [Open WebUI `8f8ff29`](https://github.com/open-webui/open-webui/commit/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4) 和 [LibreChat `f445c04`](https://github.com/LibreChat-AI/LibreChat/commit/f445c04b73675af84b80c66b4fa9c62a919620a8)，文档为查阅时的在线版本。未启动上游服务，也未做跨账号运行验收。

## Open WebUI 的知识库和单文件有两套规则

[自定义模型](https://docs.openwebui.com/features/models/)可以绑定知识、Skill 和工具。假设甲分享模型给乙，乙能查询的内容取决于甲如何附上它。

| 甲的操作 | 乙能拿到什么 |
| --- | --- |
| 绑定整个知识库 | 内置 `query_knowledge_files` 取乙的身份和用户组，逐库检查所有权或读取授权。乙只有模型权限时，私有库不会进入检索。未附加资料且未指定库时，会搜索乙自己可读的库，该分支最多取 50 个库。[官方说明](https://docs.openwebui.com/features/workspace/knowledge/) · [附加范围检查](https://github.com/open-webui/open-webui/blob/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4/backend/open_webui/tools/builtin.py#L3710-L3757) · [无范围分支](https://github.com/open-webui/open-webui/blob/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4/backend/open_webui/tools/builtin.py#L3787-L3803) |
| 把自己拥有的文件直接挂到模型 | 模型授权可以成为读取原件的依据。新增文件时查编辑者能否读取，运行时还看文件与模型是否同一所有者。若甲只是借阅了别人的文件，乙需要另有读取依据。[新增检查](https://github.com/open-webui/open-webui/blob/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4/backend/open_webui/routers/models.py#L235-L262) · [运行时筛选](https://github.com/open-webui/open-webui/blob/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4/backend/open_webui/utils/tools.py#L773-L786) · [原件接口](https://github.com/open-webui/open-webui/blob/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4/backend/open_webui/routers/files.py#L950-L969) · [按模型授予访问](https://github.com/open-webui/open-webui/blob/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4/backend/open_webui/utils/access_control/files.py#L162-L179) |
| 绑定 MCP 或 Skill | MCP 先查乙能否用该连接。静态 Bearer 取连接配置的密钥，OAuth 2.1 按乙和服务器查令牌。数据库 Skill 也按乙查询，启用内置技能工具时会列出乙可访问的活跃技能，范围可能超过模型的预选项。[连接检查](https://github.com/open-webui/open-webui/blob/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4/backend/open_webui/utils/tools.py#L240-L275) · [身份来源](https://github.com/open-webui/open-webui/blob/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4/backend/open_webui/utils/tools.py#L164-L193) · [技能筛选](https://github.com/open-webui/open-webui/blob/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4/backend/open_webui/utils/middleware.py#L2905-L2939) |

**撤掉一条授权，另一条可能还有效。** 比如乙被移出知识库，但甲仍通过共享模型直接提供同一份自有文件。文件读取还可能来自[知识库、频道和共享对话](https://github.com/open-webui/open-webui/blob/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4/backend/open_webui/utils/access_control/files.py#L82-L143)。撤权验收要分别查搜索、原件、预览和下载。检索结果为空不足以证明权限已全部收回。

**委派时选文件的做法值得保留。** 父助手提交文件编号，服务端在本次附件和当前用户聊天图片中核对，缺一项就报错。子请求沿用当前用户，还会带上父级工具、Skill 和机器标识。[选择文件](https://github.com/open-webui/open-webui/blob/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4/backend/open_webui/utils/subagents.py#L789-L844) · [构造子请求](https://github.com/open-webui/open-webui/blob/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4/backend/open_webui/utils/subagents.py#L963-L988)

OrchMesh 的专业助手有自己的发布版本，只借鉴文件筛选，工具按接单助手和本次工作限制重新确定。

## LibreChat 区分直接共享和安装副本

[官方市场文档](https://www.librechat.ai/docs/features/marketplace)明确区分默认的直接共享和可选的 Marketplace v2。前者给原助手加访问者，后者允许安装经审核的版本。下列行为不能混用。

**直接共享。** [角色说明](https://www.librechat.ai/docs/features/agents)说 Viewer 可以聊天，无法在编辑器查看配置和附件。但 File Search 可以经助手的 `VIEW` 权使用绑定资料。一般文件预览和下载也接受“对至少一个绑定该文件的助手有 `VIEW`”作为授权依据，另有租户和文件存在性检查。不能从编辑器隐藏附件推断原件保密。这里未验证 Viewer 能否从具体页面获得文件编号。[检索入口](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/api/app/clients/tools/util/fileSearch.js#L38-L61) · [助手附件检查](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/api/server/services/Files/permissions.js#L87-L143) · [预览](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/api/server/routes/files/files.js#L461-L475) · [下载](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/api/server/routes/files/files.js#L617-L631) · [权限中间件](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/api/server/middleware/accessResources/fileAccess.js#L37-L74) · [多助手授权](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/files/access.ts#L43-L101)

**市场安装。** 发布前可以预览要交给别人的内容。助手发布包按字段组装，包含指令和依赖引用，附件列表为空。不得把作者的整套私人 Skill 当依赖发布。[依赖检查](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/marketplace/kinds/agent.ts#L321-L353) · [发布字段](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/marketplace/kinds/agent.ts#L395-L421) · [拒绝全部技能范围](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/marketplace/kinds/agent.ts#L594-L605)

- 单独安装 **Skill** 会生成安装者自己的副本，默认关闭。作为助手依赖安装时，助手副本建好后有单独的启用步骤。某些技能还能通过 `allowed-tools` 为当轮增加文件搜索或执行工具，仍受部署能力限制。OrchMesh 宜把这些声明作为需求提示，由平台决定是否授权。[副本归属](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/marketplace/install/skill.ts#L252-L263) · [初始状态](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/marketplace/install/skill.ts#L425-L450) · [依赖启用](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/marketplace/install/agent.ts#L478-L503) · [运行工具集合](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/agents/initialize.ts#L1851-L1867)
- **MCP** 的安装者获准访问市场管理的服务器，需要认证时由安装者提供自己的凭据。发布流程拒绝作者持有的 API 密钥、自定义敏感请求头和 OAuth 客户端密钥等配置。审核批准的工具为空时显式禁止全部工具，避免空列表被解释成全部允许。调用时再查配置和当前连接两个过滤器。[发布校验](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/marketplace/kinds/mcpServer.ts#L157-L210) · [工具名单](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/marketplace/mcp.ts#L242-L263) · [运行检查](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/mcp/MCPManager.ts#L1968-L1989)
- **撤销授权要区分不同操作。** 仅隐藏市场条目时，已安装副本可继续工作。管理员强制下架时可另外禁用已安装副本。MCP 卸载会撤回用户授权、清工具缓存并关闭连接，改变凭据发送目标时会重置凭据。已导出或已经发给模型的文字无法靠这些操作收回。[副本处理](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/marketplace/install/takedown.ts#L12-L40) · [撤回权限](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/marketplace/mcp.ts#L946-L967) · [断开连接](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/marketplace/mcp.ts#L496-L517) · [变更目标](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/marketplace/mcp.ts#L755-L770)

## 两个可以单独借鉴的实现

**给委派文件记下来源和接收人。** LibreChat 的[子助手](https://www.librechat.ai/docs/features/subagents)在[按需启动时核对配置标识和访问权](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/agents/chat/subagents.ts#L601-L622)。部署配置和根助手都允许共享文件时，系统按用户、租户、会话和本次运行建立清单，校验执行实例与父级关系。超时或取消会关闭清单。[建立与过期](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/agents/files/session.ts#L207-L249) · [校验父级](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/agents/files/session.ts#L286-L321) · [关闭](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/agents/files/session.ts#L560-L580)

进入清单的初始文件对登记的执行实例可见。交付件由产生它的实例和对应祖先读取，额外接收者受共享开关和指定助手编号限制。重试同一份交付不能更换接收人。[清单与读取规则](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/agents/files/manifest.ts#L160-L246) · [发布重试](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/agents/files/manifest.ts#L371-L400)

OrchMesh 同一助手可能同时做两笔采购，同一个助手编号无法区分两份订单。建议以具体接收 Task 和委派关系为准，保留逐次选择文件和直接领取，避免把全部输入发给整条协作链。

**在实际调用前复核授权。** LibreChat 的运行授权用于定时任务和个人 Agent API 密钥。逐项授权时，调用前取当前工具定义并核对授权身份、有效期、撤销状态、服务器绑定和工具名单，已有定义摘要发生变化会拒绝。选择授权整个助手时，规则允许后续增加的工具，定义也不固定。公开助手宜采用逐项模式。这套逻辑的适用范围限于上述运行授权，不能推论普通聊天也有相同保障。[适用范围](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/agents/authority/README.md#L1-L17) · [取当前工具](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/agents/authority/execution.ts#L713-L741) · [授权与例外](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/packages/api/src/agents/authority/service.ts#L1038-L1138)

## 在 OrchMesh 现有入口落实

以下是建议，尚未修改运行代码。优先复用本地的版本、任务、委派关系和文件记录。LibreChat 的授权代码依赖其运行身份和存储接口，适合参考判断条件和测试场景。[LibreChat 许可](https://github.com/LibreChat-AI/LibreChat/blob/f445c04b73675af84b80c66b4fa9c62a919620a8/LICENSE)为 MIT，[Open WebUI 许可](https://github.com/open-webui/open-webui/blob/8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4/LICENSE#L20-L37)含品牌条款和历史版本说明。这里没有复制上游实现。

| 本地入口 | 建议和验收场景 |
| --- | --- |
| [知识快照](../../apps/server/src/orchmesh/platform/catalog.py#L87-L103) · [列表](../../apps/server/src/orchmesh/platform/catalog.py#L178-L206) · [删除](../../apps/server/src/orchmesh/platform/catalog.py#L484-L506) | 当前会复制标题和正文，广场返回完整定义。改用摘要字段，发布前展示将共享的资料。作者删掉原文后，旧版本仍有副本。需要收回时单独停用相关版本的读取权。需持续按用户授权的库只绑定引用，查无授权时返回空，禁止自动改查使用者的其他资料。[当前检索分支](../../apps/server/src/orchmesh/platform/knowledge.py#L21-L38) |
| [版本和连接选择](../../apps/server/src/orchmesh/platform/admission.py#L215-L252) · [工具发现](../../apps/server/src/orchmesh/platform/remote_tools.py#L95-L144) · [调用](../../apps/server/src/orchmesh/platform/remote_tools.py#L167-L180) | 当前发布助手会按作者选连接。改为使用者自己授权，或专门获准共享的只读服务账号。发布后远端新增写工具，旧版本不应看到或调用。换账号、换目标或撤授权，排队、重试和恢复任务下一次外发都必须重新检查，不能沿用缓存目录。 |
| [技能调用](../../apps/server/src/orchmesh/platform/capabilities.py#L179-L208) · [子任务受理](../../apps/server/src/orchmesh/platform/admission.py#L232-L252) | 保留版本固定和手动触发限制。区分取消个人安装和平台禁用某个修订。前者只改变个人选择，后者应阻止旧助手重新挂载该修订。 |
| [文件选择](../../apps/server/src/orchmesh/platform/admission.py#L151-L192) · [领取](../../apps/server/src/orchmesh/platform/coordination.py#L251-L289) · [已交付查询](../../apps/server/src/orchmesh/platform/artifacts.py#L16-L33) | 给甲的委派只许读底价表，甲再委派给乙时应拒绝转交。撤权后新挂载、新领取和恢复都应重查。已装进运行环境的文件另需停止访问、检查保存点和历史，不能承诺收回已读内容。 |
