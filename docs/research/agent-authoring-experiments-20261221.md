# 从一句需求到第二个账号拿到新助手

2026-12-21 · [创建流程设计](agent-authoring-20261221.md) · [结构化工具与审批](agent-authoring-pydantic-20261221.md) · [上一轮发布实验](agent-publication-experiments-20261221.md)

**同一段中文需求在原版和原型各跑了一遍。** 原版已能由默认助手提问、恢复并保存草稿。并发编辑时能复现旧稿覆盖新规则，试跑请求还能看见作者的全局记忆。原型拒绝过期编辑，关闭试跑记忆，再将作者选中的版本交给另一账号使用。

## 实验装置

- [脚本](../../.scratch/task-data-model/authoring_service.py)用真实 HTTP 接口、临时 PostgreSQL 16.10、FastAPI、DBOS 3.9.0 和 Harness 会话存储。一个合成管理员作为作者，一个普通账号作为使用者。Docker 只运行测试数据库，未启动 Agent 容器、BoxLite 或工作区命令。
- [本地模型服务](../../scripts/acceptance/harness.py#L32-L74)按预设次序返回工具调用。它只给参数和文本，工具校验、Skill 正文读取、问题落库、草稿保存、试跑、发布及恢复都由应用执行。试跑返回的“差额 20 元”是预设文本。实验验证流程能运行，无法衡量真实模型识别创建意图、自动选工具或算金额的准确率。
- 原版为 `b1f4b5f` 干净导出。原型在另一份导出中依次应用[上轮候选版本补丁](../../.scratch/task-data-model/agent-promotion.diff)、[本轮聊天创建补丁](../../.scratch/task-data-model/agent-authoring-chat.diff)。本轮补丁依赖前者。两组数据和配置各自独立，未读取实际账号或使用管理员的本机提示词。
- 作者侧的操作由脚本模拟客户端发起。试跑和发布均直接请求平台。没有在前端实现新界面，也没有把自由文本自动转换成授权。

## 两组运行的区别

| 场景 | 原版 | 隔离原型 |
| --- | --- | --- |
| 默认对话，未加斜杠、未设置创建模式 | 工具有 `save_agent_draft`，能读取内置创建 Skill 并发起追问 | 删除旧创建器授权分支后相同 |
| 问题等待时强停 API，再强停并重启数据库，恢复服务登录后答题 | 保留原问题，缺职责的调用被拒，修正后成功。重发相同创建请求返回原 Task，只有一次成功存稿回执 | 同左 |
| 查找目标前先列草稿 | 结果中包含同账号另一份草稿的完整私有规则 | 只列摘要，按 ID 另取一个详情 |
| 模型读完草稿，暂停模型响应，让网页先改同一字段，再放行聊天写入 | 网页新加的“不做四舍五入”被覆盖 | 工具返回 `DRAFT_CHANGED`，网页原值保留。过期网页再写也收到 409 |
| 重新读稿，按用户要求修改一个字段 | 同一助手 ID，简介保留网页修改，目标规则更新 | 同左 |
| 提交样例试运行 | 先创建 `draft:` 对话，再发首条消息 | 一次请求创建独立对话、根任务和 DBOS 工作。过期修订 409，另一账号 404。相同请求重发返回原任务，改内容复用请求号 409 |
| 检查试跑实际收到的模型请求 | 无创建对话内容、原上传文件名、创建工具。有全局记忆标记和 `remember_preference` | 同样不继承创建资料。全局记忆标记、偏好写入工具也都消失 |
| 在普通聊天里发送“确认发布” | 没有发布工具。正式接口调用前，另一账号仍看不到助手 | 同左 |
| 作者提交正式确认 | 现有 `confirm: true`，另建正式版 | 验证选中试跑及修订。字符串形式的确认返回 422，旧修订 409，另一账号 404。重复确认返回同一个已试版本 |
| 使用者正式调用 | 请求包含改后的规则，无创建权限、作者记忆标记、输入文件名或样例 | 同左 |

[从提问到并发修改](../../.scratch/task-data-model/authoring_service.py#L124-L216) · [试跑与确认](../../.scratch/task-data-model/authoring_service.py#L219-L295)

**这三件事容易误读。**

1. 看到另一份草稿的正文发生在同一账号内。这里暴露的是无关信息进入当前模型请求，未观察到跨用户读取。
2. 重发创建请求用的是同一个请求号。模型在全新的一次调用里再次要求“新建”，可能仍会建出两个助手。需要把后续编辑绑定到已选助手 ID。
3. 原型用新对话和独立 Task。页面仍可把试跑进度嵌在原聊天中。当前脚本知道两个对话的对应关系，刷新后的卡片关联、定向文字确认、外部工具审批和附件选择器仍待实现。

## Harness Skills 和延迟加载

[独立实验](../../.scratch/task-data-model/authoring_skills_probe.py)使用当前内置 `agent-creator` v8、官方 FunctionModel 和一个只返回标题的示例函数。这里不使用 DBOS。

| 对照 | 结果 |
| --- | --- |
| 通过项目 `parse_bundle` 解析内置正文 | 结果与仓库保存的定义一致。项目已在导入时使用官方 `Skills.load` |
| 在临时目录中只放这份 SKILL.md，交给 Harness Skills | 第一次请求看到目录说明及 `load_capability`。加载后收到完整创建指引。说明里提到的存稿工具并未自动注册 |
| 把同一份正文和示例函数放进 `Capability(defer_loading=True)` | 第一次请求隐藏函数，加载后出现函数和正文 |
| 在下一次运行沿用历史，同一个能力 ID 换成新正文 | 新函数可见，新正文进入请求，旧正文仍在历史消息中 |
| 延续同一历史但换能力 ID 或取消注册 | 旧正文依然可见。换 ID 后新函数尚未加载，完全取消注册时也没有继承工具 |

探针检查的是 FunctionModel 接收的消息与工具。说明可以作为消息增量出现，仅读取 `info.instructions` 会漏掉。上述结果支持保留受理时的资源修订、调用时再验权。不能据此推断整个生产工具集已能直接切换到官方延迟能力。

## 复现

在仓库根目录运行。需要本机已安装锁定的 Python 开发依赖、Docker 可运行临时 PostgreSQL。脚本还会引用[已有研究辅助函数](../../.scratch/task-data-model/context_service.py)。使用 Bash。

```bash
set -euo pipefail
repo="$PWD"
py="$repo/apps/server/.venv/bin/python"
probes="$repo/.scratch/task-data-model"
export PYDANTIC_AI_NO_BANNER=1
"$py" -B "$probes/authoring_skills_probe.py"
"$py" -B "$probes/authoring_output_probe.py"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
for variant in original chat
do
  mkdir "$tmp/$variant"
  git archive b1f4b5f2c13c865261e9ebaed457e81fde42eecf apps/server scripts/acceptance |
    tar -xC "$tmp/$variant"
  (
    cd "$tmp/$variant"
    flags=()
    if [ "$variant" = chat ]
    then
      git apply "$probes/agent-promotion.diff"
      git apply "$probes/agent-authoring-chat.diff"
      flags=(--chat)
    fi
    PYTHONPATH="$PWD/apps/server/src" "$py" -Bu "$probes/authoring_service.py" "${flags[@]}"
  )
done
```

## 验证范围

- 原版服务端 `tests/test_{agent_authoring,agent_discovery,agent_mcp,assistant_skills,builtin_skills,default_skills,prompt_settings,skill_authoring,skill_parser,skill_runtime_guidance,skill_search,task_admission,platform,skill_validation_errors}.py` 共 83 项通过，1 条 FastAPI 遥测依赖的弃用警告。隔离导出要为迁移测试提供 `apps/server/.venv/bin/python`。
- 原版前端 `DraftChat.test.tsx` 与 `AffectTool.test.tsx` 共 10 项通过。三个研究脚本通过 Ruff 和 Pyright。审批和结构化输出另用真实 DBOS、临时 SQLite 及模拟工具做了[独立对照](agent-authoring-pydantic-20261221.md)。
- **实验补丁仅用于复现。** 它更改了接口和迁移，未同步前端与 API 契约，仍保留 `draft:` 的内部表示和原有通用试跑入口。尚未覆盖不同助手同时争用同一请求号、管理员批量归档、试跑全部间接权限、真实 MCP 及其撤权、真实模型、浏览器或完整 CI。`accepted_trial` 仅记录当前确认，未设计长期审计保留。
