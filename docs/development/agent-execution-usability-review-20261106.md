# Agent 执行流程易用性审视（恢复持久挂载前）

日期：2026-11-06；运行代码基线：`87f6d01`。本轮读取真实 Task、原生 Session、最后一次模型输入快照，并执行无预设命令的浏览器任务及镜像兼容性探针；未修改运行代码、智能体配置或管理员保存的提示词。

后续修复记录见 [Skill 易用性修复](skill-usability-20261106.md)。下文保留修复前的证据；只读工具门槛、执行就绪提示及内置基础依赖已另行处理，Claude 专属流程的适配限制仍保留。

后续用户已确认恢复持久挂载，并要求同一主对话后续 Task 沿用工作文件。当前实现及验收以[工作区生命周期](task-workspace-lifecycle.md)为准；本文保留变更前的观察证据。新的环境信息明确提供 Task、工作区作用域、持久性及工具准备状态；读取参考文件的装配门槛、通用继续提示和 Skill 缺少依赖的问题不因挂载恢复自动解决。

## 结论

目前代码和文件工具的执行通道可用，但不能据此认为完整 Skill 使用流程已经顺畅。主要问题是：平台保留 Session 历史、按 Task 回收文件系统，却没有把这份运行约定明确交代给模型；同时，内置 Skill 的部分脚本要求与实际镜像不匹配。

这不是重新挂载宿主工作区才能解决的问题。需要完善环境事实与文件交接，适配内置 Skill 的可用功能，并减少让 agent 处理平台内部装配步骤的负担。

## 1. 实际运行顺序

1. 用户消息受理为新 Task，冻结智能体定义、输入引用和提示词。同一主对话继续使用原生 Session。
2. 有绑定 Skill 时，平台已准备任务容器、只读 `/skills` 和 SSH 文件服务，但尚未给模型 Bash、通用 `read/write/edit`。
3. 模型调用 `skill` 加载说明；如需读脚本或执行代码，再调用 `request_execution`。
4. 该工具设置 `Task.sandbox=true`，只返回 `execution_requested` 和 `/workspace`。worker 调用原生 `concludeTurn()`，结束当前 Turn。
5. DBOS 继续同一 Task，平台装配命令与文件工具，原生 Session 接收通用“继续当前任务”消息，开启后一个 Turn。
6. 模型读取、探测环境，执行脚本，再用 `present` 交付。平台保存正式成果后回收临时容器。
7. 用户追问时创建新 Task：历史仍在，文件系统重新准备；已交付成果复制到新 Task 的 `/workspace/inputs/`，上一 Task 的工作目录不再存在。

```mermaid
flowchart TB
  U[用户请求] --> T[新 Task，沿用 Session]
  T --> S[准备 Skill 文件服务]
  S --> A[Turn 1：读取 Skill、请求执行]
  A --> D[DBOS 继续同一 Task，装配执行工具]
  D --> B[Turn 2：接收通用继续提示、执行]
  B --> P[present，持久保存成果]
  P --> C[回收 Task 容器]
  C --> F[用户追问：新 Task，历史保留]
  F --> I[成果复制到新 inputs，旧临时目录消失]
  I --> S
```

两项连续请求仍属同一 Conversation/Session；Task、Turn、Step 是不同概念。本文的 Step 数统计原生 `step/start`，不把它等同于供应商模型调用次数。

## 2. 从真实轨迹看到的问题

| 任务 | 工具调用数 | 原生 Step | Turn | Task 耗时 |
| --- | ---: | ---: | ---: | ---: |
| 明确提供命令和路径的首次验收 | 9 | 8 | 2 | 14.6 秒 |
| 明确提供命令和路径的复测 | 4 | 5 | 2 | 9.9 秒 |
| 只指定 Skill、数据与交付目标的自然任务 | 17 | 16 | 2 | 46.5 秒 |
| 同一对话自然追问：只改报告名称 | 8 | 8 | 2 | 16.9 秒 |

这是四项单次观察，不是性能基准。自然任务包含脚本参数发现、输出内容核对及离线报告后处理，不能把所有调用都计作平台浪费。

### A. 历史连续，但当前文件系统的身份不明确

自然追问任务的系统输入已经给出了：

```text
/workspace/inputs/e8815b72-301f-521c-b7cb-6d1c135fbf5d/FLOW_AUDIT_A.html
```

模型仍先运行 `ls/grep` 查询旧 `/workspace/FLOW_AUDIT_A`，收到目录不存在；随后又 `find /workspace /tmp`，才转向已提供的输入文件。最后完成了改名和交付，但中间存在可避免的试探。

平台不是完全没有交接文件：成果保存、输入复制和 `input_files` 都工作正常。缺少的是更明确的“本次 Task / 本次工作区”说明。当前平台自定义系统数据提供 `definition`、`input_files`、`user_memory`、`collaboration` 等，却没有独立的执行环境事实段，说明是否新建、作用域及旧临时文件的处理方式。

观测文件顶层的 `task_id` 是平台记录元数据，不能把它当作模型收到的环境说明。模型实际输入在 `input` 内。快照只保留该 Task 最后一次普通模型请求；初始与执行阶段的切换另按源码和原生工具事件还原。

模型误用旧路径不全能归因于缺一条提示：它也没有优先使用已经给出的 `input_files`。环境说明改进需要后续对照验证，不能承诺补一句话就消除操作失误。

### B. 正常启用执行，被包装成通用恢复

`request_execution` 当前描述为分配工作环境，但绑定 Skill 时文件服务容器已经存在。它实际上还承担了“开启命令工具、结束 Turn、重建运行组合、继续同一 Task”的装配流程。

工具结果只有：

```json
{"status":"execution_requested","workspace":"/workspace"}
```

后一个 Turn 收到的继续提示要求核对已保存进度和环境，并提及已有协作者。它没有区分正常启用执行、等待协作者后继续、故障恢复。

自然任务在这次正常切换之后先检查工作区并调用 `list_agent_tasks`，尽管没有子任务。平台的 `collaboration` 数据还包含当前任务自身，进一步增加了理解成本。这里观察到了额外探测，但没有做提示词消融实验，不能断言每次多余调用都由这段继续提示导致。

### C. 读取 Skill 参考文件，也被绑在执行开关后

当前 `skill` 工具返回说明正文和 `resourceBase`，不提供任意附属文件读取。SSH 文件服务虽然已准备好，但 `mountRemote()` 在未启用执行时提前返回，通用 `read` 也不会注册。脚本帮助、参考文档等只读查看因而需要先走执行装配。

锁定 SDK 的 `dsh-tool-fs` 已支持分别配置 `read/readImage/write/edit`。平台可以复用这些现成配置，把只读资源访问与命令、文件修改分开，无需新造一套读文件工具。

### D. 错误明细存在，但 Shell 的成功状态不代表每个子命令成功

前面的人工验收命令使用了 `python ...; echo $?; ...; ls ...`。Python 失败后，最后的 `ls` 仍可成功，因此整个 Bash 调用的 `isError` 为 false，但输出中保留了 Python 退出码和 traceback。

这遵循 Shell 语义，不是平台删除了错误。不能把任意 stderr 都改判为失败。更合适的是保留原生结果，并在 Skill 调用范式里使用正确的命令连接、退出码和输出检查方式。

首次空 `history` 导致脚本报错，是验收时提供的数据不合要求；这项不能算平台权限故障。复测中的目录准备遗漏也包含模型自身的操作失误。

## 3. 内置 Skill 与镜像确实存在兼容性缺口

对当前配置的沙盒镜像，在无网络、非 root、Skill 只读挂载的容器中直接验证：

| 脚本/能力 | 要求 | 当前情况 |
| --- | --- | --- |
| `generate_report.py` | Python 标准库、符合脚本要求的数据 | 已真实运行、生成并交付 HTML |
| `aggregate_benchmark.py` | Python 标准库、评测目录数据 | 源码依赖核对通过，未在本轮完整运行 |
| `quick_validate.py` | `yaml`（PyYAML） | 真实镜像运行失败：`ModuleNotFoundError: No module named 'yaml'` |
| `package_skill.py` | `scripts` 模块运行方式、校验模块及 PyYAML | 从 Skill 根目录正确使用 `python3 -m scripts.package_skill`，仍因缺 `yaml` 失败 |
| `run_eval.py`、`improve_description.py` | `claude -p` 及 Claude Code 的工作目录/认证约定 | 镜像没有 `claude`；与当前 DSH 运行组合也不是同一套约定 |
| `run_loop.py` | 上述评测、描述优化流程 | 不能因报告脚本成功，就宣称这条流程已经适配 OrchMesh |
| Python 依赖安装 | 常见入口 `pip/pip3` | 当前镜像未提供；agent 不能直接按常规 pip 流程补包 |

这里没有修改内置技能，也没有安装依赖。评测脚本的缺口不应通过盲目安装 Claude CLI、传入平台模型密钥、再启动第二套 agent loop 来处理。

平台已有 `save_skill_draft` 和官方解析/快照校验链路，技能作者工作应优先复用。内置 Skill 需要明确说明 OrchMesh 的对应入口、真正可用的脚本及不支持的 Claude 专属分支；若产品承诺内置校验/打包脚本可直接使用，也应随镜像提供它们的基础依赖。

## 4. 建议的处理顺序

1. **补齐内置 Skill 的运行契约。** 为平台内置包核对解释器、模块调用方式和基础依赖；对当前运行组合不支持的评测分支明确说明。不要把依赖缺失包装成目录权限问题。
2. **把 Task 环境事实集中交给模型。** 清楚提供本次任务身份、临时目录作用域、实际创建/复用状态、只读技能路径、授权输入和当前执行能力。环境状态应来自沙盒供给结果，不能只靠 `continuation=true/false` 猜测。
3. **分开只读资源访问与代码执行。** 利用官方工具的现成配置，允许合理查看 Skill 参考文件；继续保留写入与命令的执行权限控制。
4. **减少平台装配细节对模型的负担。** 先区分正常启用、任务恢复和依赖继续的交接。若进一步调整为允许执行的 Skill 任务直接装配命令能力，需通过原生 DSH composition 验证；不私改工具实现、不添加第二套循环，也不改变未获准任务的权限。

保留 Task 临时工作区和 `present` 成果交接。目标是让 agent 可靠理解与使用当前状态，而不是重新长期保存所有中间文件。

## 5. 验证依据与边界

- 原先明确给命令的任务：`c9d33b07-5ef3-4a31-8fc3-7f8e5d0d59ab`、`3388169b-0825-42aa-b476-2ca3f9f4ac1f`。
- 自然任务对话：`59743cef-6765-4803-970b-cc1fa0086480`；Task `196d664d-4ee9-4388-abde-79e71f684e7f`、`bd70a654-d5e4-49aa-a8d2-d4329287d744`。
- 读取 Task 投影和原生 `[session_start_seq, session_end_seq)`，统计工具、Step、Turn；读取有效提示词快照的 `input`，不读取或输出 provider 认证头。
- 本地复现入口：`.data/acceptance/agent-execution-usability-20261106/inspect_tasks.py`。完整受限摘录保存在同目录 `tasks.json`。
- 实际镜像的失败复现：`uv run --directory apps/server python /project/OrchMesh/.data/acceptance/agent-execution-usability-20261106/skill_environment_probe.py --require-basics`。当前返回 1，两个基础脚本均报告缺 `yaml`；结果在同目录 `image.json`。诊断容器自动删除，无网络访问。
- 代码核查：[运行组合](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/runtime/task-remote.mjs)、[原生 Task/Session 驱动](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/runtime/task-session.mjs)、[执行工具回执](../../apps/server/src/orchmesh/platform/tools.py)、[输入和提示词装配](https://github.com/ABClize/OrchMesh/blob/7058ea4/apps/server/src/orchmesh/platform/engine.py)、[实际镜像定义](../../deploy/sandbox.Dockerfile)、[内置 Skill 原包](../../apps/server/src/orchmesh/resources/default-skills/skill-creator-ca45fc49.json)。

现有确定性测试通过，并不覆盖所有实际镜像中的 Skill 脚本兼容性。本轮没有实际调用 Claude、没有执行远端 MCP 业务，也没有声称已修复上述问题。调整运行契约后应增加对应自动检查，并用同样的自然任务与追问做对照验收。
