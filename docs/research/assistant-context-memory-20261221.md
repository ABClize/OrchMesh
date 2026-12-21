# 默认助手的偏好该放在哪里

[整体设计](assistant-context-20261221.md) · [接入 PostgreSQL、DBOS 和请求预算的后续实测](assistant-context-experiments-20261221.md)

2026-12-21 · OrchMesh `b1f4b5f` · [Pydantic AI 2.83.0、Harness 0.83.0](../../apps/server/pyproject.toml#L23-L24) · [隔离探针](../../.scratch/task-data-model/window_memory.py)

**建议保留平台逐条管理的偏好，复用 Pydantic AI 组织模型请求的能力。** 用户可以单独关掉或删除某条偏好。直接接入 [Harness Memory](https://pydantic.dev/docs/ai/harness/memory/) 会多出一份模型能改写的笔记，默认还会把笔记快照写进对话。实验中删除笔记后，下一次请求仍带着旧原文。

## 从现有业务划分读写范围

| 资料 | 当前实现 | 建议 |
| --- | --- | --- |
| 记忆开关 | [`Preference.memory_enabled`](../../apps/server/src/orchmesh/platform/catalog.py#L378-L396) 按用户控制，未设置时默认开。[准备运行](../../apps/server/src/orchmesh/platform/agent.py#L74-L95)时过滤保存工具，[执行保存](../../apps/server/src/orchmesh/platform/tools.py#L402-L428)时再查开关。 | 保留两次检查。对委派任务另判是否准许读、写。单独关掉自动注入无法实现这个开关。 |
| 用户偏好和助手专属记忆 | [`Memory`](../../apps/server/src/orchmesh/storage.py#L497-L515) 有条目 ID、所有人、可选助手和启用状态。[当前查询](../../apps/server/src/orchmesh/platform/agent.py#L117-L137)取同一用户的通用及当前助手条目，合计最新 20 条，拼进 `instructions`。默认助手的 `agent_id` 为空时只匹配通用条目。 | 用服务端已授权的条目构造带来源的数据，独立限制总长度。保留[逐条编辑和删除](../../apps/server/src/orchmesh/platform/catalog.py#L448-L486)以及[写入和操作回执的共同事务](../../apps/server/src/orchmesh/platform/tools.py#L458-L501)。 |
| 用户资料和作者共享知识 | [默认助手与构建助手](../../apps/server/src/orchmesh/platform/knowledge.py#L21-L30)按当前用户查询知识，其他版本用[作者发布时冻结的正文和标题](../../apps/server/src/orchmesh/platform/catalog.py#L97-L103)。[检索](../../apps/server/src/orchmesh/platform/knowledge.py#L39-L62)结合 PostgreSQL 全文匹配和子串，最多返回 10 份。 | 继续由 `search_knowledge` 按授权检索。关闭偏好并不会同步关闭知识。共享材料不能授予助手改写用户偏好的权限。 |

以上为仓库源码。当前 [Agent 构造](../../apps/server/src/orchmesh/platform/agent.py#L250-L285)没有接入 Harness 的 `Memory` 或 `ConversationSearch`。下文的结果均来自独立实验。

## 只给本次请求加一份偏好

假设用户自己填写了“今后采购报告先写结论”。[实验代码](../../.scratch/task-data-model/window_memory.py#L215-L260)在 [`before_model_request`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/capabilities/abstract.py#L1973-L1994) 里复制请求列表、本轮含用户问题的消息及其 parts 列表，在问题前插入 [`DataCapabilityPart`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/messages.py#L6210-L6253)，返回请求副本。模型收到有来源标注的数据，平台指令里没有这段文字。实验采用 `UserSource` 表示用户亲自填写，模型推断的记忆应标注 [`ModelSource`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/messages.py#L5657-L5691)。[当前表](../../apps/server/src/orchmesh/storage.py#L497-L509)缺少这项区分。

| 检查点 | 观测到的偏好原文份数 |
| --- | ---: |
| 第一次模型请求、调用一次工具后的第二次请求 | 各 1 |
| `result.all_messages()` 中的原文 | 0 |
| 撤销授权后带原历史再运行 | 0 |
| 无授权的另一用户发起新对话 | 0 |
| 让测试模型刻意在回复里照抄偏好，撤销后再带历史 | 1 |

这条路径只减少系统主动保存的副本。用户原话、模型复述、工具参数与结果仍可能留下同样内容。对用户说明删除范围时应分别讲清偏好、会话及其派生内容。不要直接改共享消息对象或调用 `ctx.enqueue`，后者会留历史。把数据标成 `scope="request"` 会触发 [`UserError`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/messages.py#L5964-L5975)。官方还说明了[请求副本对缓存和压缩的影响](https://pydantic.dev/docs/ai/capabilities/custom/#request-only-changes-and-compaction)。

**接入前要处理历史裁切。** 当前 [`fit_history`](../../apps/server/src/orchmesh/platform/context.py#L35-L48)只在第一项是 `UserPromptPart` 的消息上找切点。[复现实验](../../.scratch/task-data-model/window_memory.py#L263-L281)给定 1,024 的窗口、192 的输出预算、两条长历史和一条短问题。裸问题正常从下标 2 开始发送。把 Harness 快照或自定义偏好前置后，本轮单独能放下，带同样长历史却都报 `InputTooLarge`。建议先从原始对话及任务边界确定可裁切位置，再用含偏好的请求副本计算预算，和 [`InspectRequest`](../../apps/server/src/orchmesh/platform/agent.py#L208-L232) 一起验证。单独把注入移到预算计算之后会漏算偏好。

## Harness 能控制什么

[作用域和读写实验](../../.scratch/task-data-model/window_memory.py#L117-L153)与[权限实验](../../.scratch/task-data-model/window_memory.py#L156-L173)使用两个虚构用户和共享的内存存储。每次运行都指定 `Agent.name` 和 `user_id`。

| 配置 | 实测结果 |
| --- | --- |
| 只挂 `Memory(store=store)` | 用户和助手名字都换了，仍看到同一份 `main/MEMORY.md`。 |
| 从服务端依赖解析 `namespace`，再指定 `agent_name` | 用户、助手分别命中自己的主文件。额外文件只展示文件名，读取后才把正文发给模型。 |
| `inject_memory=False` | 没有自动快照。仍提供读、写、搜索、删除四个工具。能读取并删除附属文件。删除主文件返回重试提示。旧工具返回随显式历史继续可见。 |
| `Permissions("read-only")` | `write_memory` 实际写入。 |
| 给四个工具加 `managed_rules` | `deny` 拒绝写入，`ask` 等待批准，均未写入。两组首个请求都已看到自动快照。现有 [`actions`](../../apps/server/src/orchmesh/platform/agent.py#L288-L291) 会拒绝未处理的 `approvals`。 |

- [存储键](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_capability.py#L277-L292)由应用选定的 `namespace/agent_name` 组成，默认命名空间为空、助手段为 [`main`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_capability.py#L142-L166)。未来若确实要同时挂两本可写笔记，需分别设置[存储范围、能力 ID、标题及工具名前缀](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/README.md#L313-L320)。共享工作区里的[文件工具](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/README.md#L60-L70)能直接读取可达目录，不受笔记工具的命名空间过滤。
- [默认指引](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_capability.py#L62-L73)鼓励主动记录。平台 [`remember_preference` 的说明](../../apps/server/src/orchmesh/platform/tools.py#L42-L48)限定用户明确说过的稳定偏好，执行函数只校验开关和内容长度。若要求确认来源，应由平台核验与用户输入的关联。[权限模式](https://pydantic.dev/docs/ai/harness/permissions/)关注指定类型和有写入标注的工具，[记忆工具注册](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_toolset.py#L353-L364)没有这项标注。[只读工作区自动隐藏写、删](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_toolset.py#L407-L413)仅适用于使用运行工作区的文件后端。

## 旧内容怎样重新进入模型

[快照与检索实验](../../.scratch/task-data-model/window_memory.py#L176-L212)没有让模型在回复里重复偏好。首次运行、内容不变再跑、从后端删除主文件后再跑，累计快照依次为 **1、1、2**。第三次模型请求同时包含旧正文和新加的空记忆声明。卸掉能力再传入这份历史仍能看到旧正文。空历史重新运行则看不到。

- [快照规则](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_capability.py#L363-L397)比较当前窗口中的同范围快照，内容未变就跳过。[清空时](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_capability.py#L654-L667)追加空声明。无新提示的工具恢复不会自动刷新记忆，运行中压缩丢失快照时可恢复原快照。[加载报错](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_capability.py#L518-L537)默认跳过，不能用它保证撤销后移除旧内容。
- [默认预算](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_capability.py#L165-L190)为约 2,000 token，和指引、清单共用，[每四个字符估一个 token](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/README.md#L72-L76)。主文先保留至多 200 行，超预算再[删减文件名和更早的行](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_render.py#L52-L102)。搜索默认最多扫描 1,000 个文件、返回 10 项、共 4,000 字符，单文件上限 65,536 字符。这些限制无法替代整个模型请求的预算。
- [记忆搜索](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_store.py#L169-L214)按空白切分，忽略大小写计子串次数，文件名权重翻倍。[PostgreSQL 后端](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_postgres.py#L344-L379)先按路径范围取有限内容，再交给 Python 评分。实验中“采购报告”命中“今后采购报告先写结论”。[历史搜索](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/conversation_search/_toolset.py#L262-L270)也能搜到旧快照，但 [BM25 分词](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/_history_bm25.py#L17-L34)把连续汉字视为一个词。删除后查历史，“采购报告”命中 0，整句及独立英文标记各命中 1。
- [会话搜索](https://pydantic.dev/docs/ai/harness/conversation-search/)有两层范围。[工具](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/conversation_search/_capability.py#L103-L118)默认取当前会话，`all` 放宽到整个数据源。[数据源](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/conversation_search/_store_source.py#L49-L108)的 `conversation_scope=None` 取消所有人过滤，按用户过滤仍可能覆盖同一用户的其他助手。当前平台[以用户 ID 保存会话](../../apps/server/src/orchmesh/platform/history.py#L90-L99)，没有自动附加助手、父子任务或已获准材料的限制。数据源先加载范围内完整的当前分支历史，再给最近的消息评分，默认 2,000 条。

## 写入、删除和重放

[SQLite 与 PostgreSQL 对照](../../.scratch/task-data-model/window_memory.py#L284-L324)每次重新创建存储对象，实际调用 `write_memory`。两种后端表现一致。

| 操作 | 结果 |
| --- | --- |
| 同一运行、步骤、调用 ID 和参数，改写入人元数据再试 | 返回旧回执，仍为一份正文，元数据保留第一次的写入人。 |
| 同一操作改正文 | `MemoryOperationConflictError`。 |
| 换运行 ID 写相同内容 | 默认追加，正文出现两次，写入人更新。 |
| 使用旧版本删除，再用当前版本删除 | 前者报 `MemoryConflictError`，后者成功。 |
| 删除后再发原写入操作 | 返回已重放的回执，正文没有复活。 |

[操作键](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_toolset.py#L718-L734)包含范围、运行、步骤和调用 ID。按操作去重不能合并不同运行表达的同一偏好。[官方 DBOS 集成](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/README.md#L403-L413)会记录快照加载和工具调用结果。表中是直接运行 Agent 的存储实验，未验证 DBOS 故障恢复。

[单独的事务实验](../../.scratch/task-data-model/window_memory.py#L371-L388)在同一普通 asyncpg 连接池中，先开启模拟业务事务并写一行，然后调用 `PostgresMemoryStore` 写偏好，再回滚业务事务。业务表剩 **0 行**，记忆仍可读取且检索命中 **1 项**。该后端[自行获取连接并开启事务](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_postgres.py#L246-L290)。OrchMesh [保存会话时](../../apps/server/src/orchmesh/platform/history.py#L17-L25)显式借用业务事务的连接。若另行接入官方记忆后端，需要单独设计它与授权检查、业务回执的提交关系。

## 复现和证据范围

```bash
PYDANTIC_AI_NO_BANNER=1 apps/server/.venv/bin/python -B .scratch/task-data-model/window_memory.py --postgres
```

本次运行全部断言通过。脚本禁用外部模型请求，使用 `FunctionModel`、虚构数据、临时 SQLite 和本地已有的 `postgres:16.10` 镜像。[临时容器](../../.scratch/task-data-model/window_memory.py#L327-L392)只绑定回环地址，数据写入内存，结束时删除。省略 `--postgres` 跳过容器。未连接项目数据库，未验证真实提供商、压缩、DBOS、服务端日志或浏览器。测试请求副本只处理本轮存在用户问题的场景，无新问题的恢复路径还需单独设计。

通过 `gh api` 读取[上游提交](https://github.com/pydantic/pydantic-ai/commit/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7)的 Git 树，用 `git hash-object` 对照本地安装包。记忆、会话存储和检索目录的 Python 文件、BM25、权限能力，以及核心消息、会话存储、能力基类、运行图共 27 个 Python 文件和记忆 README 均一致。
