# 去掉 work_key 后，助手怎样发现和复用已有任务

2026-12-21 · [共享任务归属](shared-work-ownership-20261221.md) · [Paperclip、Codex、T3 Code 源码](task-discovery-peers-20261221.md) · [实验和复现](task-discovery-experiments-20261221.md)

**建议从模型工具中删除必填的 `work_key`。已有任务直接用平台发的 `task_id` 申请复用。还没有任务号时，平台在受理新任务的事务里检查是否有人抢先提交。** 智能体判断一份成果够不够用，平台负责权限、并发受理和恢复。

这能省掉猜键和复述原话两个步骤。仍有一个无法绕过的产品问题。两个助手说“查一下库存”，可能要共用一份数据，也可能要互不干扰地独立核查。不能靠文本相似度替用户做这个决定。

以下是设计建议。当前服务仍使用工作键，两版新方案只在临时副本运行。

## 一个助手怎样找到另一位助手的工作

主助手 R 要一份报价。采购 A 已经请库存助手 C 查华东仓，核价 B 需要相同的数据。

1. B 用 `list_agent_tasks()` 查看本次分工。列表能告诉它正在查什么、谁负责、进度如何、自己是否已经申请过。无需先查看所有助手的聊天记录。
2. B 看见“今天华东仓 SKU18 可售库存，按件汇总”。如果符合要求，调用 `reuse_agent_task(task_id="C")`。平台通过检查后给 B 记一条委派。C 继续原来的执行，提问和沙盒都不复制。
3. C 已成功，B 就直接领取。C 还在运行，B 可以先做别的事，等需要结果时再等候、领取。C 只查了华东，B 还需要华西，可以复用华东部分，再单独委派华西。
4. 若主助手一开始就知道两边都需要这份库存，先创建 C，把编号直接交给 A、B。两边可以跳过查列表，仍需各自获准加入。这样停掉 A 不影响 C。若 R 拿到的是复用回执，仍需核对原创建方。临时加入 A 创建的 C 则保留[原有停止范围](shared-work-ownership-20261221.md)。

列表的一行可以长这样，编号为示意，实际协议还携带助手、版本和名称。

```json
{
  "task_id": "C",
  "parent_id": "A",
  "share_as": "今天华东仓 SKU18 可售库存，按件汇总",
  "status": "waiting",
  "can_reuse": true,
  "assigned": false,
  "collected": false
}
```

`share_as` 是可选的共享说明。**只有发起者写一次。可以重名，后来者无需复述，平台也不拿标题判断两项工作相同。** 只有符合共享政策的工作才允许填写。未填的工作独立执行。标题应交代对象、范围、有效时间和交付物，使用绝对日期比“今天”更适合跨日任务。标题、文件名和工具返回都作为数据处理。

## 现在到底缺了什么

[已确认的产品需求](../product/agent-platform-discovery.md#L53-L69)允许助手自主协作、查看上级和同级的已有分工、复用进行中和已完成的工作，也允许同一个智能体同时做不同的事。范围限定于同一用户的同一次根任务。

| 环节 | 当前代码 | 建议取舍 |
| --- | --- | --- |
| 找人 | [准备一轮执行](../../apps/server/src/orchmesh/platform/agent.py#L77-L140)时已有已发布助手目录，还能用 `discover_agents` 刷新 | 保留。目录回答谁有能力做，不能说明谁正在做 |
| 找工作 | [状态与同根列表](../../apps/server/src/orchmesh/platform/coordination.py#L121-L131)给出助手名、编号、父级、版本、状态与工作键，没有任务内容 | 沿用列表，补授权说明、自身标记、是否可加入、已委派、已领取。列表只保留 `task_id` 一个任务编号 |
| 复用 | [现有受理](../../apps/server/src/orchmesh/platform/coordination.py#L157-L181)用同根工作键找目标，[核对完整原请求](../../apps/server/src/orchmesh/platform/admission.py#L79-L84) | 增加只接收 `task_id` 的 `reuse_agent_task`。有权限才能建立关系。旧接口要求重发原文，但列表有意隐藏原文，这个矛盾会消失 |
| 等待和领取 | 等待只给状态，[领取](../../apps/server/src/orchmesh/platform/coordination.py#L251-L289)要求自己的委派，成功领取后才可用文件 | 保留。加入既不阻塞也不自动取文件。可与[单项等待并领取原型](collaboration-model-20261221.md#等待和领取可以合并哪一步)独立采用 |
| 补充要求 | 已受理的输入和助手版本冻结 | 先复用能用的部分，为缺口另开任务。给运行中的助手追加指令会影响每位使用者，首版暂不引入这条写入路径 |

为什么多一个工具？`start_agent_task` 需要助手和任务内容，`reuse_agent_task` 只需要一个编号。分开后可以让工具参数校验直接拒绝“加入 C 并改写 C 的指令”。两个入口共用一个受理事务。合并进 `get_task_result` 还会把申请使用和读取文件绑在一起，无法先登记多项委派再去做别的工作。

默认继续按需查询。已知编号直接申请，第一次准备派工、需求发生变化、遇到冲突时再查。正在等待的工作沿用原有通知。别把整组不断变化的进度塞进每次模型请求。每根默认 32 项、配置上限 128 项，先用[现有容量](../../apps/server/src/orchmesh/config.py#L124)和数据库查询。在结果过长时优先按助手、状态筛选。无需共享聊天历史、向量库、额外消息总线或单独的任务发现服务。

## 两个助手同时查到空列表怎么办

```mermaid
flowchart TD
    A["采购查到空列表"] --> S["申请新建可共享工作"]
    B["核价也查到空列表"] --> S
    S --> L["平台锁定同一次协作，先查原调用回执"]
    L -->|已有回执| O["按原样返回"]
    L -->|新调用| P{"有合格的已有工作吗"}
    P -->|同一份明确可共享的请求| J["登记复用，返回原任务号"]
    P -->|有其他候选| V["只返回候选，不启动"]
    P -->|没有| N["创建并入队"]
    V -->|满足要求| I["按编号申请，重新验权"]
    V -->|范围不同| X["带上已排除的编号再次申请"]
    X --> L
```

### 三种问题分别处理

| 问题 | 依据 | 行为 |
| --- | --- | --- |
| 是上次调用恢复后再次出现吗 | [轮次、模型步骤、工具调用号](../../apps/server/src/orchmesh/platform/agent.py#L167-L190)生成稳定操作号，核对动作和参数摘要 | 找回原回执。原先返回了候选，就仍返回那份候选。同号改内容要冲突 |
| 两次新调用能否直接共用 | 同账号、对话和根任务，双方均已允许共享，同一助手、实际发布版本、任务原文、排序去重后的输入文件编号及重做来源均一致。校验原文件授权和内容标识 | 匹配活动或已成功目标时只写委派。未开放共享的请求、独立复核照常独立执行。相同已失败工作需按重做规则处理 |
| 两段不同的话可能在说同一件事吗 | 原型取同一助手、版本、输入文件集合及重做来源下，仍可加入的工作。**没有计算文本相似度** | 只把已授权的短说明和编号还给助手。助手可以加入，或明确排除已看过的候选。不同助手或不同输入材料的情况仍靠查看列表、理解需求后判断 |

**建议采用带候选复查的版本，限制在主动开放共享的任务。** 仅比较原文虽然最省代码，实测一个句号就会重复执行。增加复查后，脚本中两个助手各自写“East stock”和“East inventory”也能选中同一份工作。两个地区确实不同时，模型会多一次判断。若已在列表里看过不合适的目标，可在首次新建时传入可选的 `reviewed_task_ids`，省下重复询问。这是平台发出的已有编号，调用方不必凭空约定名字。它只排除提示，不能绕过严格相同请求、授权或未核实操作检查。

候选过宽时也会打扰助手。例如同一研究助手连续核对多家公司，且都没有附件。优先测量误提示和多出的调用，再考虑缩小候选范围。若条件不足以辨别就不要合并。可查看允许公开的范围，涉及真实业务决定时由有权的用户澄清。不能假设首版已有跨助手私聊。

### 去掉工作键，保留必要的身份

- **用户提交。** 根任务的 `request_id` 仍用于消息重发去重。[现有两条唯一索引](../../apps/server/src/orchmesh/storage.py#L310-L328)分别约束根请求和子工作，不能把两者一起删掉。
- **平台受理。** 模型不再提交 `work_key`。子任务可以彻底停止按工作键匹配。沿用先锁对话、再[锁根](../../apps/server/src/orchmesh/platform/coordination.py#L60-L88)，锁内检查本根已有工作，先决定是否复用，最后才占用容量。创建时同事务提交任务、输入、委派、回执和 DBOS 入队。加入只写委派和回执。返回候选只写回执，锁外才让模型选择。
- **实验与正式表结构。** 原型保留原表，给子任务非空的 `request_key` 填入系统操作号，匹配逻辑完全不读它。干净设计可让该列仅在根任务非空，移除子任务的 `uq_task_work`。保留 [Delegation 的调用身份](../../apps/server/src/orchmesh/storage.py#L390-L400)。原型复用 [Operation 本地回执](../../apps/server/src/orchmesh/platform/operations.py#L47-L63)校验同号换动作，亦可保存没有委派行的候选答复。不要再建一张分工表。所有新建路径都要遵守同一根锁。
- **结果未知。** 失败、取消、过期可按权限另开重做，`retry_of` 仍需指向自己未成功的直属工作。派发是否重复和外部操作是否发生必须分开核实。保留[无回执与已知悉但结果未知的保护](../../apps/server/src/orchmesh/platform/operations.py#L66-L101)。不能指望去掉工作键解决改写后的重复付款或发货。对这类操作要有业务系统自身提供的操作标识、查询回执或人工确认。

## 哪些信息可以让其他助手看到

后续[共享范围研究](context-sharing-20261221.md)验证了一个限制。即使两次委派的初始输入完全相同，任务开始后收到的私人回答仍可能进入最终交付物。[对照实验](context-sharing-experiments-20261221.md)分别检查了查看状态、加入和领取。

1. **只看进度。** 同根内具备协作权限的助手仍能看现有基本状态。原始提示、问答正文、凭据、记忆、文件名、工具返回和最终结果都不进入新列表。共享说明不得从原文直接截取。
2. **允许加入。** 先有平台认可的共享范围，再由发起者选择开放。一个编号、一句标题和模型自己的判断都不能授予权限。拒绝其他根、自己、祖先、已停或已失败的目标。重新读取实际发布版本，校验申请者[自己的文件授权](../../apps/server/src/orchmesh/platform/admission.py#L151-L192)。列表里的 `can_reuse` 仅是提示。
3. **允许领取。** 建立委派后，成功领取才让交付文件成为只读输入。领取和转交分别查权。错误说明不应包含其他分支的原始数据。已停止的调用方不能凭旧回执恢复写入。工作期间发生撤权要阻断后续读取，不能声称能收回此前已披露的内容。

**正式接入前最重要的缺口是授权。** 实验只把合成数据的指定助手版本加入允许名单，模拟“此版本本轮产生的结果均可在同根授权范围内分享”。它没有识别自由文本中的敏感信息，也没有实现逐成果授权。即使最初没有附件，后续回答、助手专属记忆、MCP 或沙盒也可能带入私有材料。真实产品应默认关闭，先只开放已明确允许共享说明和全部交付物的场景。无法证明时由已有授权方领取，再显式传入必要文件。不能只因为版本可用或标题看似无害就公开结果。

## 哪些现成机制可以直接用

| 来源 | 可以借鉴或复用 | 适用边界 |
| --- | --- | --- |
| [Paperclip 的精简列表和访问授权](task-discovery-peers-20261221.md#看得见能留言能接手各需要什么条件) | 精简展示，详情另行检查，创建时锁内复查。[其并发测试][paper]预期同父同标题归到一单 | 不同父任务也要复用是我们的要求。不能把标题当作执行意图 |
| [Codex 多智能体 V2][codex]、[T3 Code][t3] | 在限定协作范围发现其他助手，按既有编号操作，查委派另验身份 | 找到线程、发送消息与获得同一份交付物是不同的权限 |
| Harness 0.83.0 [列表][h-list]、[后代筛选][h-tree] | 活动任务优先、列编号、限制展示数量 | 官方列表由当前运行的后代关系筛选。B 无法依靠此接口发现 A 的子任务。继续复用官方模型循环和延迟工具 |
| [Dask][dask]、[Prefect][prefect] | Dask 区分纯计算和非纯工作。Prefect 可把输入、代码和运行范围作为缓存依据，并用[锁][prefect-lock]处理并发 | 能复用计算不代表可以分享结果。模型请求和有外部影响的工具没有天然的纯函数保证 |
| [DBOS][dbos] | 沿用现有事务入队、执行重放和通知。[队列去重号][dbos-queue]只管特定队列的一段时间 | 项目锁定的 3.9.0 在调用方事务里不支持冲突时直接返回已有工作流。DBOS 也不会决定文件读取资格 |

## 建议落地顺序

1. 先定义哪些交付确实能在本次协作内公开。用只读资料整理、非敏感的库存查询做正例，独立复核、敏感问答和真实外部操作做反例。
2. 在同一版本一起切换模型工具、受理事务、[默认提示](../../apps/server/src/orchmesh/prompts/platform.md#L9)、[管理员覆盖](../../apps/server/src/orchmesh/prompt_settings.py#L33-L42)、[工具标签](../../apps/web/src/lib/toolLabels.ts#L20-L23)、[追踪分类](../../apps/web/src/features/observation/traceModel.ts#L163-L201)和现有验收脚本。按[工作流版本约定](../development/task-runtime-v2.md#L85)排空旧任务。无需双写两种协议。
3. 用真实模型测量任务发现率、错误共用、重复执行、遗漏授权和额外往返。特别检查助手会不会漏填共享说明、反复排除候选，或为了省事总是走私有新建。真实模型表现和生产撤权验证通过后，再决定是否推广到其他类型的工作。

[paper]: https://github.com/paperclipai/paperclip/blob/c75be9112e48b1f46e22cd8b198dfb1d3fc54b15/server/src/__tests__/issue-create-deduplication-routes.test.ts#L213-L247
[codex]: https://github.com/openai/codex/blob/fe973433d0067549b7a9ac483af722466478017d/codex-rs/core/src/tools/handlers/multi_agents_tests.rs#L1557-L1603
[t3]: https://github.com/pingdotgg/t3code/blob/c18d2abb1fe3241e29e8f509ab5b574b04f752ff/apps/server/src/mcp/OrchestratorMcpService.ts#L2163-L2214
[h-list]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L1627-L1659
[h-tree]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L735-L757
[dask]: https://github.com/dask/distributed/blob/0d9f333af38537ee2284e7e2a45b669dc0cc48cd/distributed/client.py#L2120-L2130
[prefect]: https://github.com/PrefectHQ/prefect/blob/06be0ba86ddaf6c764d89727cc92f5cd2d9f0dd2/src/prefect/cache_policies.py#L431-L439
[prefect-lock]: https://github.com/PrefectHQ/prefect/blob/06be0ba86ddaf6c764d89727cc92f5cd2d9f0dd2/src/prefect/transactions.py#L299-L314
[dbos]: https://github.com/dbos-inc/dbos-transact-py/blob/9560f4190f5e0040c7afac722ab0c675608826d3/dbos/_client.py#L722-L745
[dbos-queue]: https://docs.dbos.dev/python/tutorials/queue-tutorial#deduplication
