# 默认助手装了 100 个 Skill，会把多少内容交给模型

2026-12-21 · OrchMesh V2 `b1f4b5f` · [探针](../../.scratch/task-data-model/capability_skills_probe.py) · [上轮创建实验](agent-authoring-experiments-20261221.md) · [资源授权](resource-grants-skills-20261221.md)

**普通聊天仍只带两份内置 Skill 的摘要。** 本轮安装 100 个测试包，选择菜单列出 102 项（含 2 项内置），普通任务的指令和工具定义逐项相同。点名一个，就多带一份摘要和读取路径。要帮用户发现合适的方法，可以复用已有的分页搜索。把整个安装库交给 Harness 自动发现，反而会引入全量读取，还会改变同名选择和版本语义。

建议继续用 Harness 解析包，用平台固定本次获准的版本。运行时优先解决两处问题。第一，来源不明的描述会进入高优先级指令。第二，手输斜杠与菜单对数量和身份的处理不一致。官方提供了来源分级和按需读取的组件，适合局部引入。

## 目录在三个地方出现

| 谁在看 | 现在看见什么 | 这次实测 |
| --- | --- | --- |
| 人打开 [斜杠菜单](../../apps/server/src/orchmesh/platform/capabilities.py#L252-L319) | 当前助手固定项、启用的内置和已安装项、本人符合条件的草稿。只列允许用户调用的项 | 102 项测试目录中，查询接口为版本表发出 **102 次** 单条 SELECT，每次都选取含文件包的 `files` 列。响应里只有摘要。开销首先落在数据库 |
| 模型开始 [普通任务](../../apps/server/src/orchmesh/platform/admission.py#L87-L112) | [默认绑定](../../apps/server/src/orchmesh/platform/skills.py#L471-L483)只取启用内置。当前[随包提供](../../apps/server/src/orchmesh/platform/builtin_skills.py#L13-L36) `agent-creator` 和 `skill-creator`。本轮合并显式选择后，[指令](../../apps/server/src/orchmesh/platform/agent.py#L96-L137)带名称、描述和路径 | 安装前后均为 **1,710** 字符。手打 `/quote-000 查价` 后为 **2,005** 字符，首个请求没有测试正文。调用 `read` 后才看见它 |
| 默认助手用工具查询 | [公共市场检索](../../apps/server/src/orchmesh/platform/skill_tools.py#L26-L73)有 SQL 分页。[个人和当前任务检索](../../apps/server/src/orchmesh/platform/skill_tools.py#L149-L197)先构造候选列表再切页。查询不改变绑定 | `find_skill(scope=mine, query="quote")` 命中 100 项，首批给 10 项。把 100 项都点名后，`scope=current, limit=1` 除了 1 项结果，还在 `current_task_skills` 附上全部 102 项 |

以上是[临时库与 FunctionModel 的实测](../../.scratch/task-data-model/capability_skills_probe.py#L308-L386)。[预览](../../apps/server/src/orchmesh/platform/skill_tools.py#L198-L231)仍可披露未绑定候选的正文。已绑定项可用 [read、glob、grep](../../apps/server/src/orchmesh/platform/workspace_tools.py#L121-L175) 访问。单次 `read` 默认取 500 行，每行最多 2,000 字符，整段截到 32,000 字符，返回的行号和[内置适配说明](../../apps/server/src/orchmesh/platform/skill_runtime.py#L9-L38)也要计入预算。查一份文件时，当前实现先[取齐全部绑定包](../../apps/server/src/orchmesh/platform/skills.py#L486-L508)，再挑出匹配路径。首次发送的字数不能反推服务端读了多少数据。

**先减掉重复工作。** 菜单批量查询版本 ID、名称、说明和调用标记，避开文件列。个人搜索尽量在库内分页，单项预览和读取按授权版本取包。个人和当前任务搜索的每条结果已有本轮可用标记，可省掉反复附送的完整目录。保留 `scope=current` 作为分页查看当前绑定的入口。

## 同样 100 个包，交给 Harness 会怎样

[Agent Skills 规范](https://agentskills.io/specification#progressive-disclosure)建议先提供摘要，用到时再给正文和附件。[官方 Skills 文档](https://pydantic.dev/docs/ai/harness/skills/)描述了模型按需加载的接口。这里分别测文件系统和模型输入，两者发生在不同时间。

每个测试包的描述有唯一标记和 200 个汉字，正文有另一个标记和 4,096 个 ASCII 字符。100 份 `SKILL.md` 合计 476,500 字节。[探针](../../.scratch/task-data-model/capability_skills_probe.py#L109-L148)在每次模型调用前记录累计 `read_bytes` 次数，并对 FunctionModel 收到的消息调用官方 `estimate_token_count`。下表的 token 是**消息估算**，不含工具定义，不能换算成真实账单。

| 配置 | 首次请求看见什么 | 后续脚本指定的动作 | 累计读取次数 | 各次请求估算 token |
| --- | --- | --- | --- | --- |
| `operator`，平台控制 | 指令目录含 100 份摘要 | `load_capability` 加载一份指引 | 100 → 100 | 20,809 → 21,888 |
| `user`，用户自己的文件 | 100 份摘要各自带来源，作为用户数据进入对话 | `list_skills` 再列一遍，`load_skill` 将正文放在工具回执后的数据块 | 100 → 200 → 300 | 29,674 → 50,480 → 51,611 |
| `none`，外部文件 | 只有通用提示和查询工具，没有测试摘要 | `list_skills` 返回全部 100 份摘要，`load_skill` 在工具结果中给一份正文 | 100 → 200 → 300 | 49 → 20,855 → 21,895 |
| `operator`，`include` 只选一项 | 一份摘要 | 到此结束 | 1 | 291 |

- [发现阶段](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/skills/_loader.py#L672-L716)先枚举目录，再按名字筛选。入选的文件会[整份读取并解析](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/skills/_loader.py#L751-L766)。`include` 能省文件内容读取，仍会枚举目录。直接构造 `Skills(...)` 没有 [Coder 默认发现的总量限制](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/skills/_capability.py#L141-L149)。
- 官方按[每份文件所在工作区的来源级别](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/workspaces/authority.py#L15-L37)分流。独立指定的 `workspace=` 也要设置来源。把第三方文件复制到普通本地目录，范围内文件默认会按 `operator` 处理。[用户来源的两类数据块](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/skills/_parts.py#L10-L49)解释了为什么 `user` 首次输入仍然很大。
- 两个低级别来源的[列表和加载工具](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/skills/_toolset.py#L52-L80)都会[重读候选集](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/skills/_capability.py#L626-L648)。脚本刻意先列再读，知道名称可以直接加载。首次请求后把测试正文从 V1 改成 V2，`operator` 加载到 V1，`none` 直接加载到 V2。[实测](../../.scratch/task-data-model/capability_skills_probe.py#L179-L202)说明可变目录不能替平台固定修订。

## 长对话要在哪一步算预算

[当前检查](../../apps/server/src/orchmesh/platform/agent.py#L208-L232)在 `before_model_request` 调用 [fit_history](../../apps/server/src/orchmesh/platform/context.py#L14-L56)，预留输出和工具定义空间，最多丢弃旧任务，不能截断当前任务的工具调用。把窗口设为 16,384，输出预留 2,048，得到三种结果。

1. **当前项目。** 传 31 条结构化选择被 [API 的 30 条上限](../../apps/server/src/orchmesh/main.py#L80-L84)拒绝。只在文本里输入 100 个不同斜杠命令，受理返回 202，绑定共 102 项。指令增到 31,210 字符，消息估算 23,775 token。接入现有检查后，首轮即抛出 `InputTooLarge`，模型调用为零。[受理与执行对照](../../.scratch/task-data-model/capability_skills_probe.py#L344-L386)
2. **试接官方 Skills。** 单独组合 `Skills` 和当前检查，`operator` 目录超限被拦。将相同目录改为 `user`，29,674 token 的消息却到达 FunctionModel。调换两者注册顺序也一样。[Skills 先排队](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/skills/_capability.py#L606-L624)，框架在[所有 before 钩子执行完后才投递](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_agent_graph.py#L5571-L5588)。[现有生产装配](../../apps/server/src/orchmesh/platform/agent.py#L257-L283)没有挂载这项 Skills 能力。
3. **试验修正。** [改在 prepare_model_request 做只读预算检查](../../.scratch/task-data-model/capability_skills_probe.py#L265-L305)，两种来源都在模型调用前被拦下。该[官方钩子](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/capabilities/abstract.py#L1996-L2023)按每次实际尝试执行，之后还会有压缩和[模型适配](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_agent_graph.py#L6244-L6255)。这个实验只验证了无旧历史时的拒绝，不能证明临界请求都能准确计费或恢复。

建议在合并菜单和手输结果后统一检查数量与文本预算。超限时让用户缩小选择，保留明确点选的身份。对带历史的任务，先限制候选页和正文片段，再裁剪旧轮。正式接入时补测重试、恢复、压缩后重新列目录和实际适配器发出的请求。

## 斜杠、同名和停用归谁处理

[调用标记](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/skills/_loader.py#L129-L143)和[实测](../../.scratch/task-data-model/capability_skills_probe.py#L203-L231)表明，Harness 能识别两种调用资格，并提供 `render(arguments)`。宿主负责命令解析、身份校验和显式调用。现有平台的斜杠是“本次允许使用”的选择操作，用户输入 `/manual 42` 后，模型仍要主动读文件，拿到的正文中 `$ARGUMENTS` 原样保留。

| 场景 | 观察到的行为 | 建议 |
| --- | --- | --- |
| 只允许手动的私稿 | `disable-model-invocation: true` 仍被 Harness 完整解析，模型目录中没有它。V2 的 `/manual 42` 会纳入本轮，独立 `quote` 字段不会。正文代码块中的独立 `/manual` 也会选中，紧跟中文逗号的 `/manual，查价` 不会 | 菜单与手输入口共用明确的命令语法，发送前标明实际选择，代码示例按字面处理 |
| 禁止用户调用 | `user-invocable: false` 仍可进入 Harness 模型目录。V2 菜单隐藏该私稿，手打未绑定的 `/automatic` 被当作普通文字，若带明确引用则会[拒绝](../../apps/server/src/orchmesh/platform/capabilities.py#L43-L74) | 明确选择失败时反馈原因，区分查不到与没有调用资格 |
| 自己创建与内置同名的 `agent-creator` | [实测](../../.scratch/task-data-model/capability_skills_probe.py#L389-L435)菜单接口给出两份。手打时绑定内置。指定自己私稿的 ID 和修订后，本轮同名位置换成私稿。[默认助手未设置 pinned](../../apps/server/src/orchmesh/platform/admission.py#L232-L252)，[按名称合并](../../apps/server/src/orchmesh/platform/capabilities.py#L77-L176)时允许覆盖 | 创建快捷入口固定到已核对的内置 ID 和包摘要。私稿仍可编辑、预览，冲突时请用户改名或明确切换，不能借同名获得内置信任 |
| 目录停用 | 测试将公共项标为停用，新任务手打时返回 422，原任务仍能读取冻结正文。Harness 的两个调用标记均不表示平台下架 | 沿用[目录及版本校验](../../apps/server/src/orchmesh/platform/skills.py#L437-L468)。需要对运行中的任务紧急撤销时，另按[授权研究](resource-grants-skills-20261221.md)处理 |

**官方同名判定也不能替代整包版本。** [不同正文](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/skills/_loader.py#L559-L588)同级默认报错，可设 `keep_first`，跨级冲突时 `operator` 优先。但[相同 SKILL.md](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/skills/_loader.py#L533-L545)先被当作一份，附件不参与比较。[两个税率包的复验](../../.scratch/task-data-model/capability_skills_probe.py#L151-L176)中，第一份来自外部，后一份为平台提供，正文相同、CSV 税率表不同。Harness 没有报告冲突，打开 `read_files` 后直接得到第一份 CSV。平台[按所有文件计算修订](../../apps/server/src/orchmesh/platform/skills.py#L253-L257)，两者确实是不同版本。

**前端还有一个有条件的失败。** [正常迁移](../../apps/server/migrations/platform_versions/m20261104_agent_creator.py#L46-L61)生成 UUID。[启动时补齐缺失记录](../../apps/server/src/orchmesh/platform/builtin_skills.py#L68-L72)可能生成 `builtin:agent-creator`。用仓库现有 [skillTokens.ts](../../apps/web/src/features/chat/skillTokens.ts#L8-L29) 编解码，额外的冒号会触发“技能引用不完整”。这是 Node 函数复验，未在浏览器点击。建议给各字段做可逆编码，兼容已有草稿，并用实际 API 返回的两种 ID 做往返测试。

## 文字来源和工具权限分开处理

同名私稿的描述中放入一条可疑测试语句，首次请求在 `instructions` 的 JSON 中看见了它。正文只在这次 `read` 回执中出现。换成声明 `allowed-tools: Bash` 的私稿后，默认助手的工具列表没变，保存助手草稿的工具本来就可见。探针没有让真实模型遵从这些文字，也没有执行脚本。[平台解析](../../apps/server/src/orchmesh/platform/skills.py#L191-L223)把这类字段记录为未映射配置，[执行检查](../../apps/server/src/orchmesh/platform/workspace_tools.py#L243-L273)和[创建资格](../../apps/server/src/orchmesh/platform/authoring.py#L17-L26)另行判断。

建议采用以下边界。

1. **平台发布且逐版核对的内置指引**可以进入受信指令。若需要连同少量已授权的创建工具一起延迟，可复用[上轮验证过的 Capability](agent-authoring-experiments-20261221.md#harness-skills-和延迟加载)。保留单一加载入口，避免重复把同一份说明交给模型。
2. **用户本人明确选择的私有内容**用带来源的用户数据。**第三方公共包、其他作者的包和待核来源**优先用分页工具结果。批准上架不自动授予平台指令级别。来源级别只改变文字如何进入模型，每次实际调用仍检查任务和资源权限。
3. **复用扫描作为审核提示。** [ArtifactScanner](https://pydantic.dev/docs/ai/harness/artifact-scanning/) 可在入库时独立使用。探针中默认加载器接受四份测试包，启用扫描后把可疑描述和引用同一句话的教学样本都标记了。[源码](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/artifact_scanning/_scanner.py#L101-L120)明确了模式匹配能力的局限。命中时保留原因供复核，未命中仍按原来源处理。
4. **继续由平台固定任务版本、读取文件和授权执行。** 等有实证表明小批受信包需要官方加载器，再以限定的只读目录和 `include` 试接。[独立 workspace 读取在进程内完成](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/skills/_capability.py#L278-L303)，恢复时不能依赖可变的用户目录。脚本继续受 BoxLite、文件挂载和任务执行权约束。

## 复现范围

从仓库根目录运行。Python 探针使用[临时 SQLite 与进程内 HTTP](../../apps/server/tests/conftest.py#L12-L45)、[模拟调度](../../apps/server/tests/scenarios.py#L12-L38)、实际受理与工具、官方 FunctionModel，关闭真实模型请求。7 项通过，有 1 条 FastAPI 遥测依赖弃用警告。没有启动 DBOS、PostgreSQL、BoxLite、浏览器或真实模型。数据量及选择次序均由脚本指定，不能据此预测自动选中率和线上延迟。

```sh
PYTHONDONTWRITEBYTECODE=1 PYDANTIC_AI_NO_BANNER=1 PYTHONPATH=apps/server/tests \
  apps/server/.venv/bin/python -m pytest -q -s -p no:cacheprovider \
  -c apps/server/pyproject.toml .scratch/task-data-model/capability_skills_probe.py

(cd apps/web && node --input-type=module <<'JS'
import { nativeSkillText, skillDirective } from "./src/features/chat/skillTokens.ts"
for (const id of ["00000000-0000-4000-8000-000000000001", "builtin:agent-creator"]) {
  const item = { name: "agent-creator", kind: "published", id, revision: "e".repeat(64) }
  try { console.log(id, nativeSkillText(skillDirective(item))) }
  catch (error) { console.log(id, error.message) }
}
JS
)
```

[项目依赖](../../apps/server/pyproject.toml#L23-L24)为 Harness 0.83.0 和 Pydantic AI Slim 2.83.0。通过 GitHub Contents API 与[固定提交](https://github.com/pydantic/pydantic-ai/tree/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7)逐文件比较 SHA-256，本地 Skills 的 `_capability.py`、`_loader.py`、`_toolset.py`、`_parts.py`，以及核心 `_agent_graph.py`、`capabilities/abstract.py`、`workspaces/authority.py`、`_token_estimate.py` 均一致。
