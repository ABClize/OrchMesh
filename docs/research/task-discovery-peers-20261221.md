# 两个助手怎样找到并共用同一项工作

2026-12-21 · [发现与复用方案](task-discovery-20261221.md) · [协作模型](collaboration-model-20261221.md) · [共享任务的停止范围](shared-work-ownership-20261221.md)

采购助手 A 已请库存助手查货，任务号是 C。核价助手 B 也要用这份库存表。**建议让 B 按 `task_id` 申请加入 C，去掉模型必填的 `work_key`。** 加入只让 B 获得单独领取成果的资格。C 仍由 A 负责收尾，B 无需猜 A 的原话。若两人同时查询，列表都可能为空，平台还得在创建时检查一次。

以下静态核对了 [Paperclip](https://docs.paperclip.ing/reference/api/issues/) 和 [Codex](https://developers.openai.com/codex/subagents/) 的文档、固定提交及测试源码，并补查 T3 Code 的 MCP 接口。未运行上游测试。下文的加入方式是 OrchMesh 设计建议。

## 看得见、能留言、能接手，各需要什么条件

| 项目 | B 怎样找到工作 | B 开始参与后会发生什么 |
| --- | --- | --- |
| Paperclip | 在公司内按[权限、状态、经办人][p-list]筛选工单。`view=index` [省略正文][p-index]。按参与者筛选还能找到该助手[创建、评论或留下活动记录的工单][p-part] | 符合[评论权限][p-comment]的助手可以补充信息。普通评论可能唤醒经办人，单独 [@ 提及][p-mention] 不会派工。助手只能[以自己身份接单][p-who]，另一助手已占用时 [checkout 返回 409][p-claim] |
| Codex 多智能体 V2 | `list_agents` 可列出[同一根线程树中已加载的同级和其他分支][c-list]，可选路径前缀。完成状态可能含[最后一条回复正文][c-text] | 按[线程号或路径][c-id]定位，发送时[检查双方已登记][c-known]。`send_message` 只排入消息，`followup_task` 能让空闲的非根助手[开始新一轮][c-message]。成功回报默认[发给父线程][c-report]。这里限定 V2，[V3 的发信行为有变化][c-v3] |
| T3 Code | `t3_thread_list` 可按项目和[标题片段][t-find]找线程。拿到线程号后可以[读消息][t-read] | 发信还要检查[运行模式和目标是否允许][t-send]。用 `task_status` 查委派时只认[原委派线程][t-owner]，同级拿着任务号也无法用此接口代领 |

**Paperclip 有个值得借鉴的细节。** 看板成员能看到某条依赖，却无权打开被依赖的私有工单时，接口[只给编号和锁定标志][p-locked]，直接访问返回 404。有[隐私管理权的用户][p-manage]可按工单号给某个助手授权，助手无法自行授予。上游测试还检查了[重复授权返回同一条记录][p-share]，以及[工单可读时所属私有项目依然可以隐藏][p-scope]。

## 两个助手同时新建，会得到同一个编号吗

- **Paperclip** 的 HTTP 创建接口先在公司内查幂等键。即使重试时改了标题并允许重复，命中后仍[返回原单][p-replay]。未命中时，[默认][p-default]对[显式填写的标题][p-title]做第二次检查。在同一公司、同一父任务下，过去 48 小时内创建、仍然开放且未隐藏的工单，忽略大小写和多余空白后同名就可能复用。服务在[事务内加锁][p-lock]后查找并[重新验权][p-match]。上游[并发测试][p-race]让一次请求带键、一次不带键，预期一条新建成功（201），另一条返回已有工单（200），两边编号相同。A、B 各自建子任务时父任务不同，单靠标题无法合并。反过来，同一父任务下都叫“查库存”，城市只写在正文里，规则又可能把上海和杭州合成一单。
- **Codex V2** 把任务名接在[创建者路径][c-path]后面。`/root/a/stock` 与 `/root/b/stock` 可以共存。同一路径已被占用时再创建会[报路径冲突][c-duplicate]。重启时可以[找回线程身份][c-restore]，这条恢复路径没有按工作内容返回旧委派回执的逻辑。
- **T3 Code** 用请求命名空间、操作和[请求键组成命令号][t-key]，委派时[查受理回执][t-receipt]。缺少 `clientRequestId` 时[生成新 UUID][t-uuid]。两段相似的描述不会因此得到同一命令号。

## 对 OrchMesh 的建议

目前 B 要[给出相同工作键][m-delegate]，还要通过[完整请求比对][m-exact]。建议把下面两种情况分开处理。

1. **已看到 C 时按号申请。** 在[现有同根列表][m-list]中补充允许共享的工作摘要和本人领取资格。平台核对同一用户、对话、根任务，确认 C 允许向 B 共享成果，并核验 [B 对 C 所需输入的权限][m-grants]。即使 C 没有输入文件，A 也可能在指令里写了私有信息，因此仍需检查成果的共享范围。通过后为 B 增加[委派记录][m-save]。B [自行领取][m-result]后才能[传递成功交付的文件][m-files]。
2. **都没看到 C 时由平台复查。** 原调用重放用[平台生成的操作号][m-op]找回原回执。不同调用在[根任务锁][m-lock]内复查，只有已允许共享、执行者和冻结版本一致、请求内容与输入一致、重做来源一致时才考虑自动复用。相似描述只提示候选。需要独立复核时明确另开一项，保留[未确认外部操作的重做限制][m-retry]。

[p-list]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/server/src/routes/issues.ts#L10054-L10075
[p-index]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/docs/api/issues.md#L30-L46
[p-part]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/server/src/services/issues.ts#L3261-L3283
[p-comment]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/server/src/routes/issues.ts#L6147-L6197
[p-mention]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/docs/api/issues.md#L345-L370
[p-who]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/server/src/routes/issues.ts#L19063-L19085
[p-claim]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/docs/api/issues.md#L265-L280
[c-list]: https://github.com/openai/codex/blob/fe973433d0067549b7a9ac483af722466478017d/codex-rs/core/src/agent/control.rs#L421-L489
[c-text]: https://github.com/openai/codex/blob/fe973433d0067549b7a9ac483af722466478017d/codex-rs/core/src/tools/handlers/multi_agents_tests.rs#L1557-L1603
[c-id]: https://github.com/openai/codex/blob/fe973433d0067549b7a9ac483af722466478017d/codex-rs/core/src/agent/control/api.rs#L46-L61
[c-known]: https://github.com/openai/codex/blob/fe973433d0067549b7a9ac483af722466478017d/codex-rs/core/src/agent/control/api.rs#L138-L166
[c-message]: https://github.com/openai/codex/blob/fe973433d0067549b7a9ac483af722466478017d/codex-rs/core/src/tools/handlers/multi_agents_spec.rs#L225-L281
[c-report]: https://github.com/openai/codex/blob/fe973433d0067549b7a9ac483af722466478017d/codex-rs/core/src/agent/control/completion.rs#L97-L135
[c-v3]: https://github.com/openai/codex/blob/fe973433d0067549b7a9ac483af722466478017d/codex-rs/core/src/tools/handlers/multi_agents_v2/send_message.rs#L37-L46
[t-find]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L4008-L4060
[t-read]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/toolkits/orchestrator/tools.ts#L245-L272
[t-send]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L4267-L4298
[t-owner]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L2163-L2214
[p-locked]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/server/src/__tests__/issue-access-grants-routes.test.ts#L591-L612
[p-manage]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/server/src/routes/issues.ts#L5846-L5901
[p-share]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/server/src/__tests__/issue-access-grants-routes.test.ts#L474-L490
[p-scope]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/server/src/__tests__/issue-access-grants-routes.test.ts#L512-L548
[p-replay]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/server/src/__tests__/issue-create-deduplication-routes.test.ts#L125-L150
[p-title]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/server/src/services/issues.ts#L12150-L12162
[p-default]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/packages/shared/src/validators/issue.ts#L983-L993
[p-lock]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/server/src/services/issues.ts#L12242-L12258
[p-match]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/server/src/services/issues.ts#L12279-L12339
[p-race]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/server/src/__tests__/issue-create-deduplication-routes.test.ts#L213-L247
[c-path]: https://github.com/openai/codex/blob/fe973433d0067549b7a9ac483af722466478017d/codex-rs/core/src/thread_spawn.rs#L187-L199
[c-duplicate]: https://github.com/openai/codex/blob/fe973433d0067549b7a9ac483af722466478017d/codex-rs/core/src/agent/registry.rs#L308-L326
[c-restore]: https://github.com/openai/codex/blob/fe973433d0067549b7a9ac483af722466478017d/codex-rs/core/src/agent/control/spawn.rs#L148-L206
[t-key]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L929-L945
[t-receipt]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L3381-L3396
[t-uuid]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L2156-L2157
[m-delegate]: ../../apps/server/src/orchmesh/platform/coordination.py#L157-L178
[m-exact]: ../../apps/server/src/orchmesh/platform/admission.py#L79-L84
[m-list]: ../../apps/server/src/orchmesh/platform/coordination.py#L242-L248
[m-grants]: ../../apps/server/src/orchmesh/platform/admission.py#L151-L168
[m-save]: ../../apps/server/src/orchmesh/platform/coordination.py#L226-L239
[m-result]: ../../apps/server/src/orchmesh/platform/coordination.py#L251-L289
[m-files]: ../../apps/server/src/orchmesh/platform/artifacts.py#L16-L33
[m-op]: ../../apps/server/src/orchmesh/platform/agent.py#L167-L188
[m-lock]: ../../apps/server/src/orchmesh/platform/coordination.py#L60-L88
[m-retry]: ../../apps/server/src/orchmesh/platform/coordination.py#L192-L215
