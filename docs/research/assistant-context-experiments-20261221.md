# 默认助手上下文的六组服务对照

2026-12-21 · OrchMesh `b1f4b5f` · [设计建议](assistant-context-20261221.md) · [压缩与恢复](assistant-context-compaction-20261221.md) · [记忆与事务](assistant-context-memory-20261221.md) · [开源对照](assistant-context-peers-20261221.md)

**同一批知识查询，模型拿到了工具返回值，也可能没有拿到答案。** 下列实验分别检查请求是否能发出、所需证据是否仍在、旧数据会不会回来、重启后能否继续。只有四项一起看，才能决定采用哪种机制。

## 测量方法

[脚本](../../.scratch/task-data-model/window_service.py)为每组启动独立 PostgreSQL、FastAPI、DBOS 与本机 Chat Completions HTTP 端点。调用真实应用接口写入合成数据，读取实际 HTTP 请求。模型端按固定动作交还工具调用或预设文本。没有在线推理，也没有调用付费摘要模型。每组都从同一提交导出，保留现有常驻工具。没有叠加[上一轮按需加载实验](assistant-capabilities-experiments-20261221.md)。

模型窗口设为 16,384，预留输出 4,096。按[现有算法](../../apps/server/src/orchmesh/platform/context.py#L14-L56)，扣除输出后留 10% 余量，剩余 11,059 再减实际声明的工具估值。每条消息另加 8。窗口特意较小，便于重现压力。未配置时项目默认用 65,536，预留输出默认为窗口五分之一且最多 8,192。

下表累计估算每个 HTTP 请求的 `messages` 和 `tools` 紧凑 JSON，使用 `tiktoken 0.14.0` 的 `o200k_base`。记录一次完整样本，ID 等会有小幅波动。**这是请求体比较**，与框架的[文本估算器](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_token_estimate.py#L245-L350)分开，未计供应商格式、缓存折扣与输出。每格为估算输入 / 模型请求次数。

| 组别 | 空对话问好 | 查长文中的价格 | 领取一次子任务并核对末尾 | 20 条长偏好后问好 |
| --- | ---: | ---: | ---: | ---: |
| 当前 base | 3,837 / 1 | 超限，已发 1 次 | 19,179 / 4 | 超限，发出 0 次 |
| 官方截断 [truncate](../../.scratch/task-data-model/window-truncate.diff) | 4,318 / 1 | 9,554 / 2，缺价格 | 19,375 / 4 | 超限，发出 0 次 |
| 官方外存 [spill](../../.scratch/task-data-model/window-spill.diff) | 4,318 / 1 | 13,905 / 3 | 24,362 / 5 | 超限，发出 0 次 |
| 片段、分页、偏好限量 [page](../../.scratch/task-data-model/window-page.diff) | 3,861 / 1 | 8,898 / 2 | 22,763 / 5 | 4,928 / 1 |
| 再把偏好放进请求副本 [view](../../.scratch/task-data-model/window-view.diff) | 3,857 / 1 | 8,897 / 2 | 22,669 / 5 | 5,094 / 1 |
| 再过滤旧工具内容，并预览首尾 [guard](../../.scratch/task-data-model/window-guard.diff) | 3,865 / 1 | 8,909 / 2 | 17,308 / 4 | 5,094 / 1 |

委派只计父请求。脚本在真实模型做决定之前指定了读哪一页，尤其 `spill` 读取已知位置，因此结果说明**可取回**，没有测自动定位成功率。`guard` 叠加了两项变化，普通问好没有旧工具结果。该组专门解决长文和旧数据问题，空对话的输入比原版增加 28。

## 一、知识命中了，证据却不一定在

写入 10 篇各约 4,200 字符的中文资料。中间有“核价基准价为 731 元”，查询只提供“核价基准”。短资料对照证明首个请求没有正文，调用 `search_knowledge` 后才出现。

- [当前检索](../../apps/server/src/orchmesh/platform/knowledge.py#L11-L64)从授权资料中最多取 10 篇，返回全文。10 篇都命中，结果超过窗口，第二次请求被拦下。日志中的 `KNOWLEDGE base 0` 表示模型没收到工具结果。
- 只对 `search_knowledge` 和 `get_task_result` 配置 [ToolOutputLimits](https://pydantic.dev/docs/ai/harness/tool-output-limits/)。`Truncate(max_chars=1200)` 的首尾截断可继续，但返回里没有价格。即使只配置截断，[本版本仍注册回读工具](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/tool_output_limits/_capability.py#L371-L439)，普通问好多 481 个估算 token。
- `Spill(preview_chars=180)` 将内容写到测试进程的私有临时目录。首个返回 561 字符，给出句柄。从预先知道的字节位置 6,050 再读 840 字节，价格出现。这个目录仅在单用户实验存在。生产需要用[官方 OverflowStore 协议](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/tool_output_limits/_store.py#L45-L75)衔接平台的授权、过期与清理。句柄本身不能授予访问权。
- `page` 直接在 PostgreSQL 筛选个人知识，避免拉回整库再传回 SQL。返回最多 3 个片段，每段 360 字符，尽量从文字命中点前 100 字符开始。首个结果 1,590 字符，包含价格、标题和位置。保留了空知识库与无匹配两种结果。纯全文分词匹配、仅标题匹配可能只能取到开头，正式版还要支持继续定位和按版本读原文。

原型保留共享知识的版本快照路径，本次长文实测只用个人知识。没有做大库索引、中文分词、跨文档推理或不同查询的召回率测试。

## 二、父助手拿到结论需要几次请求

发布一个测试助手，子任务只运行一次模型，返回约 2,700 字符明细和末尾“复核结论为 621 元”。父助手实际委派、等待、领取。子任务的[最终文本保存位置](../../apps/server/src/orchmesh/platform/durable.py#L84-L101)和[领取时的归属检查](../../apps/server/src/orchmesh/platform/coordination.py#L251-L289)不变。

- 原版一份结果放得下。连续尝试领取 5 次时，只收到第一次的完整结果。第二份出现后触发本任务超限。错误发生在继续请求模型之前。
- 官方截断保留了末尾结论，但整段返回已无法解析为带 `task_id` 的原始 JSON 对象。Spill 首次返回也变成提示和句柄。需要状态、文件 ID 和任务 ID 的场景应该在业务工具内先组织结果。
- `page` 保持结构，返回 480 字符和下一页位置。为看结论多一次模型请求。`guard` 首次改取开头和末尾各 240 字符，分别标明位置。再次请求指定偏移时取连续 480 字符，并核对了第 240 至 719 位与原文逐字一致。
- 压力测试中，反复读取同一内容仍然昂贵。`guard` 的 5 次预览和一次分段读取合计 9 次父模型请求、约 52,438 个估算 token。模型看到小页不等于整次工作便宜。应避免重复领取相同版本、相同范围的内容，并保留用户明确要求重读的能力。

预览长度是实验变量。未测试大量文件元数据、附件、结构化表格或真实模型如何决定是否读中间页。正式版宜要求子助手先给结论和依据。首尾预览只作保底。

## 三、偏好存在哪里，关掉后会发生什么

用两个不同标记。一份由用户在资料库直接创建，一份由脚本助手调用 `remember_preference` 保存。删除两份，并关闭记忆，再在同一对话继续。另开新对话作为对照。

| 观察点 | 当前 | view | guard |
| --- | --- | --- | --- |
| 用户填写的标记在发给模型的哪个角色 | system | user，带来源数据 | 同 view |
| 保存任务完成后，从实际 Harness 会话加载，包含该用户填写的原文 | 有 | 无 | 无 |
| 关闭并删除后，下个 Task 仍有自动注入的该标记 | 无 | 无 | 无 |
| 同一对话的旧保存工具参数中，模型能看见另一份原文 | 能 | 能 | 不能 |
| 已经检索过的短资料被删除，下一次模型请求仍见旧回执里的资料 | 能 | 能 | 不能 |
| 从原始会话分支搜索仍命中已删短资料 | 能 | 能 | 能 |

`view` 在实际模型请求前复制消息并插入带 `UserSource` 的 `DataCapabilityPart`，授权好的偏好只在该副本中出现。取原始消息确定合法裁切位置，用包含偏好的副本做预算。跨等待时从当前 Task 的消息范围找用户输入，避免仅按本次 run ID 判断。两次连续请求每次各带一份。`guard` 另外在继承的已结束任务里将两种私有工具的参数与结果替换为占位信息，保留调用 ID 和配对。它对这两类旧工具一律处理，尚未按具体资料修订做精细判断。

**这些改变都没有实现彻底擦除。** 旧工具输入、结果、用户自行输入的文字、助手复述、DBOS 的运行输入、操作回执与备份有各自的留存语义。原型只检查指定会话、HTTP 请求和搜索结果。当前提示详情页按已存消息重建，也不会自动反映副本变换。上线前应记录所选条目版本、替换范围和预算，详情页按实际发送的视图解释，避免为观测再复制敏感正文。

向个人记忆写入 20 条合成偏好，每条为编号和 110 次重复的同一句话。原版失败时模型还没有收到请求。`page` 从最新 20 条中按整条去重，累计限制到 1,200 字符，样例只放下一条。只测到不会撑爆窗口，未评估长条目被跳过或旧偏好被挤出的质量。生产应按作用域、用户明确确认与实际 token 预算选择。

## 四、历史被裁掉后可以找回来吗

同一对话连续发送 6 组输入，每次带 680 次重复的中文清单。第 6 次请求里已经没有最早的要求。`effective-prompt` 记录省略 10 条消息，用户查看原对话仍可找到第一条。用官方 [ConversationStoreHistorySource](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/conversation_search/_store_source.py#L48-L125)直接查这份 PostgreSQL 数据，固定 `context_lines=0`，用独特英文标记验证命中，未授予模型跨会话搜索权。

| 搜索范围 | 命中 |
| --- | ---: |
| 当前所有者、当前 Task 的 Harness 分支，查最早要求 | 1 |
| 同一分支只评分最近 2 条 | 0 |
| 查另一个对话的独有标记，限制当前分支 | 0 |
| 放宽到同用户的所有分支，再查该标记 | 1 |
| 换不匹配的所有者范围查询原分支 | 0 |
| 检索已经删除的短资料在旧工具结果中的标记 | 1 |

官方实现先对选中分支调用 `load_entries`，再限制参与排名的消息数。减少评分条数不会同时限制数据库读取。`guard` 仍然命中旧资料，说明长期检索也要限制来源。先对当前合资格分支的用户要求与最终答复做过滤，再交给检索。模型输出也可能复述已删除的信息。中文连续词的检索差异见[记忆实验](assistant-context-memory-20261221.md)。

## 五、故障恢复与复现

每组均有两个提问任务。第一个任务保持记忆开启，回答前后各有一份偏好。第二个在 `waiting` 关闭开关，退出应用，强制停止并重启临时 PostgreSQL，再启动新应用。核对问题一致，回答后成功继续，发出的请求没有该偏好和保存工具。仅验证等待点恢复，未覆盖已经发给外部模型的请求、运行中撤权或备份恢复。

```bash
# 从仓库根目录运行，需锁定环境和 Docker
bash .scratch/task-data-model/window_run.sh
# 也可以只跑指定组，或回归推荐原型
bash .scratch/task-data-model/window_run.sh base guard
bash .scratch/task-data-model/window_run.sh regression
```

[运行脚本](../../.scratch/task-data-model/window_run.sh)仅修改临时导出的副本。依赖仓库的[回环 HTTP 与应用夹具](../../scripts/acceptance/harness.py)、[临时数据库](../../scripts/acceptance/postgres.py)、[发布助手](../../.scratch/task-data-model/context_service.py)和[提问恢复](../../.scratch/task-data-model/resource_revocation.py)辅助函数。预期超限也有断言，`PASS` 表示观察与预期一致。

原提交 11 个相关测试文件 75 项通过。最初组合版有 3 项失败。原型修正了无需变换时仍替换请求对象的问题，以及空知识库在 SQLite 测试中提前执行 PostgreSQL 全文语法的问题。[测试补丁](../../.scratch/task-data-model/window-tests.diff)把旧的“偏好写入指令”断言改为“偏好单独保存，关闭后为空”，增加长前缀下偏好计入预算且不污染原消息的检查。最终 76 项通过。均有 1 条 FastAPI 遥测依赖弃用警告。未运行真实模型、浏览器、BoxLite 或完整发布验收。
