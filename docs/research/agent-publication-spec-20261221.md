# 能用 AgentSpec 代替发布版本吗

2026-12-21 · OrchMesh `b1f4b5f` · [发布设计](agent-publication-20261221.md) · [离线实验](../../.scratch/task-data-model/agent_spec_probe.py) · [服务对照](agent-publication-experiments-20261221.md)

**建议保留平台自己的发布版本，继续用 Python 构造运行中的 Agent。** 在本地给报价助手换了一份商品手册，平台的两份冻结定义不同。用官方 `AgentSpec.from_dict` 读入后，两份却相等。若用它判断“这次发布是否和试跑一致”，新版手册会借用旧版的试跑结果。[实验只改了正文](../../.scratch/task-data-model/agent_spec_probe.py#L42-L87)。[现有发布检查](../../apps/server/src/orchmesh/platform/catalog.py#L299-L335)比较冻结定义，尚未采用这种有损转换。

[依赖](../../apps/server/pyproject.toml#L23-L24)为 Pydantic AI Slim 2.83.0 和 Harness 0.83.0。[官方 v2.83.0](https://github.com/pydantic/pydantic-ai/tree/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7) 指向 `673c8b24`。经 GitHub 树记录核对，本机两个包分别有 590 和 532 个 Python 源文件，内容均与该提交相符。以下行为按此提交判断。

## 谁保存哪份数据

| 当前对象 | 交给 AgentSpec 会怎样 | 建议 |
| --- | --- | --- |
| [草稿](../../apps/server/src/orchmesh/platform/catalog.py#L24-L40)的名称、描述、指令 | 样例中仅这三项保留。官方[字段][fields]均有默认值，允许空对象，也接受指令列表。平台要求名称和指令各为非空字符串，有长度限制 | 保留平台输入校验。广场从[当前发布版本](../../apps/server/src/orchmesh/platform/catalog.py#L62-L84)取摘要。精简[列表](../../apps/server/src/orchmesh/platform/catalog.py#L177-L206)中借用 `draft` 返回的整份定义 |
| `tools` | 被丢弃。平台存的是协作、执行和网页权限。官方 `tools`、`toolsets` 属于 [Python 构造参数][construct]，声明式能力还可自己提供工具 | 保留平台授权，再给 [DynamicToolset](../../apps/server/src/orchmesh/platform/agent.py#L250-L285) 提供本次可用工具。调用时还需核对[协作](../../apps/server/src/orchmesh/platform/coordination.py#L95-L102)、[执行](../../apps/server/src/orchmesh/platform/workspace_tools.py#L249-L259)与[网页](../../apps/server/src/orchmesh/platform/web_tools.py#L197-L206)权限 |
| `knowledge_ids`、`knowledge`、`skills`、`mcps` | 全部丢弃。Harness 的 [Skills.from_spec][skills] 读取目录，Pydantic AI 的 [MCP.from_spec][mcp] 接收 URL 和连接参数，都不能证明谁授权了本次使用 | 沿用[资料快照](../../apps/server/src/orchmesh/platform/catalog.py#L87-L103)与[批准的技能修订](../../apps/server/src/orchmesh/platform/skills.py#L437-L468)。MCP 目前[发布只存 ID 和名称](../../apps/server/src/orchmesh/platform/mcp.py#L130-L149)，[受理才固定连接修订](../../apps/server/src/orchmesh/platform/admission.py#L142-L148)。建议在试跑和发布就核对目标、修订、账号及允许的操作，[调用前再复核](../../apps/server/src/orchmesh/platform/remote_tools.py#L115-L144) |
| [助手身份、版本和发布指针](../../apps/server/src/orchmesh/storage.py#L88-L113) | 无所有者、发布记录、下架、试跑或授权语义。`metadata` 是可随运行传入的字典 | 保留稳定助手 ID 和不可变修订。符合条件时，让发布指针指向已经试跑的那份修订。试跑成功、发布者明确确认、可供他人使用仍需分别判断 |
| [任务执行配置](../../apps/server/src/orchmesh/platform/admission.py#L46-L61) | 官方 `model` 接受字符串或配置提供方的对象，不能直接承接平台的路由快照、文件授权和会话起点 | 继续按[会话或父任务确定模型、记录版本与差异](../../apps/server/src/orchmesh/platform/admission.py#L215-L295)。[解析模型](../../apps/server/src/orchmesh/platform/agent.py#L156-L164)时核对路由，运行时传入 [Turn、指令、超时和预算](../../apps/server/src/orchmesh/platform/agent.py#L326-L336) |

**试跑到发布可以少复制一次正文。** [试跑](../../apps/server/src/orchmesh/platform/admission.py#L115-L139)已经写入 `AgentVersion`，[发布](../../apps/server/src/orchmesh/platform/catalog.py#L308-L332)又插入一份。复用前须核对助手归属、当前冻结内容和全部依赖，另查试跑有无借用临时权限。现有 [Task.definition](../../apps/server/src/orchmesh/storage.py#L360-L363) 会叠加任务差异，不能直接把它当作待发布的修订。

**无需增加 AgentSpec 副本。** 若将来要交换可信配置，按需导出允许的字段，明确标注省略了哪些绑定，禁止据此恢复发布权限。

**资源字段要逐层校验。** 平台草稿顶层已禁止额外字段，但 [SkillBinding](../../apps/server/src/orchmesh/platform/catalog.py#L24-L40) 和 [McpBinding](../../apps/server/src/orchmesh/platform/mcp.py#L20-L22) 默认忽略未知项。[给两者各加一个未知字段](../../.scratch/task-data-model/agent_spec_probe.py#L88-L94)，常规校验后仍与原稿相等，显式传入 `extra="forbid"` 才报两处错误。若要新增授权字段，应先定义并校验这些字段，再用于发布比较。

## 官方代码能复用到哪里

[Agent Specs 文档](https://pydantic.dev/docs/ai/core-concepts/agent-spec/)描述的是 **Pydantic AI** 提供的配置格式。`AgentSpec` 读取字典、JSON 或 YAML，`Agent.from_spec` 负责构造 Agent。**Harness** 提供一批可注册的能力，例如 [AskUser.from_spec][ask]。它把可声明的参数收窄到延迟答题等选项，回答者函数仍由代码提供。Harness 的 [use_default_from_spec][helper] 只处理子类继承时的签名，没有另一套发布版本加载器。

下表是对同一套锁定依赖执行的检查。特别要区分读入配置、按生成的 JSON Schema 验证、构造 Agent、向模型发送请求这几个步骤。

| 实测输入 | 结果 | 对平台的影响 |
| --- | --- | --- |
| [含资源的冻结定义](../../.scratch/task-data-model/agent_spec_probe.py#L74-L87) | 默认解析忽略未知顶层字段。`AgentSpec.model_validate(..., extra="forbid")` 和对原始数据应用[扩展 Schema][schema]均拒绝。扩展 Schema 接受 `{}`，保留供应商扩展设置 | 严格校验要赶在有损解析之前。即使通过官方 Schema，仍须查平台必填项、权限与字段范围 |
| [未知能力和 AskUser](../../.scratch/task-data-model/agent_spec_probe.py#L120-L139) | 未知名称可读入，构造时才报错。安装 Harness 后仍要显式注册 AskUser。漏掉 `answerer` 构造失败，传字符串违反 Schema 却能构造，未执行这个错误配置 | [构造流程][instantiate]中的[参数验证][validate]专门处理模板，普通类型注解不会自动变成全参数校验。只检查能否实例化会漏错 |
| [嵌套能力与模型覆盖](../../.scratch/task-data-model/agent_spec_probe.py#L172-L206) | 注册 AskUser 后，内置 [PrefixTools][prefix] 能包装它。传入 `capabilities=[]`，本地模型仍收到 `probe_ask_user_question` 和 Python 工具。指令按配置、代码顺序拼接。代码把 `max_tokens` 从 20 改成 40，额外设置仍保留 | [构造时的合并规则][merge]意味着，覆盖模型、追加受信指令或传空能力列表，都不足以清空其他设置 |
| [结构化输出与逐次运行](../../.scratch/task-data-model/agent_spec_probe.py#L209-L241) | 构造时要求 `sku` 且禁止额外属性，本地模型只返回 `{"other": true}`，仍得到该字典。改用 `run(spec=...)`，非默认的 `description`、`end_strategy`、`tool_timeout`、`output_schema`、`deps_schema` 均告警并忽略 | [StructuredDict][output] 仅提供形状提示。需要强约束时由平台按类型或 Schema 校验实际值。[运行时字段][ignored]和构造时有差别 |
| [字面文本](../../.scratch/task-data-model/agent_spec_probe.py#L242-L247) | `run(instructions=...)` 保留 `{{example}}`。相同字符串经 AgentSpec 触发模板编译，锁定环境缺少 `pydantic-handlebars`，抛出 ImportError | 保持作者指令按原文传入。即使另装依赖，[模板][template]会读取运行依赖，不能向作者开放含内部任务信息的完整 [Turn](../../apps/server/src/orchmesh/platform/agent.py#L37-L47) |

[能力名解析][registry]按显式类型、名称映射、安装包入口、模块、内置能力的顺序查找。安装包入口不能替换内置名。扩展注册表依然保留 `MCP`、`LocalWorkspace` 等内置项，嵌套能力也会沿用同一解析环境。构造时指定的名称映射没有自动带到下一次 [run(spec=...)][run]，实测重新传 AskUser 会报未注册。运行时传入的能力与已有能力叠加，[override(spec=...)][override] 提供非空能力时则会替换，持久执行还有额外限制。

## 文件往返和信任边界

[文件实验](../../.scratch/task-data-model/agent_spec_probe.py#L97-L117)对包含 AskUser 的配置验证了两个细节。

- [默认字典表示][short]使用 `name` 和 `arguments`，可由 AgentSpec 自己读回，却没有通过为配置文件生成的扩展 Schema。[to_file][file] 使用短格式，默认另外生成 Schema。JSON 写入 `$schema` 字段，YAML 写入注释。传 `schema_path=None` 后本例两个文件都能读回相等的对象。比较平台修订时应比较规范化的业务内容，避开文件格式和路径差异。
- 本版本没有 `Agent.to_spec()` 或 `Agent.to_file()`。保存已有声明无法自动导出 [OrchMesh 构造的 Agent](../../apps/server/src/orchmesh/platform/agent.py#L250-L285) 内的动态工具、模型解析函数、DBOS 回调、回答处理和上下文裁剪逻辑。

**广场作者提交的内容不能直接作为官方配置加载。** [上游明确把配置视为与构造代码同等可信][trust]。[模型提供方][provider]可以指定目标地址及要读取的环境变量。[实验](../../.scratch/task-data-model/agent_spec_probe.py#L140-L170)使用不存在的变量名，传 `defer_model_check=True` 仍在构造时失败。显式指定本地模型可避免构造该提供方。提供方的 `SecretStr` 参数拒绝明文，但 [MCP][mcp] 的 `authorization_token` 是普通字符串，模拟标记原样出现在序列化结果中。

因此，作者只选择平台提供的能力和资源。平台解析受信的模型、连接与工作区，并按本次授权组装运行参数。若以后需要管理员导入配置，可复用官方解析、Schema 和注册机制。先检查原始字段、嵌套能力、参数、模型设置和依赖来源，再由服务端显式构造。导入、发布、任务授权分别校验。

## 复现

在仓库根目录使用已安装开发依赖的服务端虚拟环境。

```sh
apps/server/.venv/bin/python -B .scratch/task-data-model/agent_spec_probe.py
```

本次脚本断言、Ruff 和 Pyright 通过。冻结调用真实平台函数，数据库读取由内存对象代替。模型请求只进入本地 FunctionModel，MCP 和本机工作区仅检查声明。未启动 PostgreSQL、DBOS 工作流、外部模型、MCP 服务或虚拟机，未验收实际发布和撤权。

[fields]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/spec.py#L69-L164
[schema]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/spec.py#L233-L317
[construct]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/__init__.py#L1557-L1583
[merge]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/__init__.py#L1631-L1679
[instantiate]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/__init__.py#L7078-L7138
[validate]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_template.py#L14-L54
[registry]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/spec.py#L358-L390
[prefix]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/capabilities/prefix_tools.py#L46-L58
[run]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/__init__.py#L3044-L3087
[ignored]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/__init__.py#L6227-L6234
[override]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/__init__.py#L3127-L3169
[template]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/template.py#L63-L135
[short]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_spec.py#L55-L114
[file]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/spec.py#L189-L231
[mcp]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/capabilities/mcp.py#L436-L477
[ask]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/ask_user/_capability.py#L165-L189
[skills]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/skills/_capability.py#L345-L374
[helper]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/_from_spec.py#L11-L26
[trust]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/docs/agent-spec.md#L107-L111
[provider]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/docs/agent-spec.md#L32-L56
[output]: https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/docs/agent-spec.md#L241-L250
