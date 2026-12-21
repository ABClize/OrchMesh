# Harness 子助手能看到什么

2026-12-21 · OrchMesh `b1f4b5f` · [Pydantic AI 2.83.0 和 Harness 0.83.0](../../apps/server/pyproject.toml#L23-L24) · [官方 Sub-agents 手册](https://pydantic.dev/docs/ai/harness/subagents/)

**新委派有自己的消息历史，子工具默认能读父级依赖和已挂载的工作区。** 例如让 A 查进价、B 写报价，B 的首轮模型请求里没有 A 的对话。只要 A 把进价写进共享文件，B 的读取工具就能把它带进下一次模型请求。

## 从委派到返回

| 位置 | 两个独立命名助手的普通本地委派 |
| --- | --- |
| 子模型首轮 | [新委派](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L2387-L2397)只取父模型写出的 `task`，不附加父历史、原问题或父级指令。父模型写进 `task` 的原文会随之传入。子助手使用自己的指令，框架[标明消息来自另一助手](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_parent_message.py#L161-L192)。默认 [`task_authority='none'`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L387-L394)，改为 `user` 会用用户消息格式。两种格式都不能授予操作权限。未指定路由时，[子助手优先用自己的模型](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L2055-L2076)，没有才沿用父模型。 |
| 工具和依赖 | [默认不继承父工具](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_capability.py#L303-L323)。`inherit_tools=True` 已弃用，优先给子助手单独绑定所需工具。`shared_capabilities` 可显式共享能力，[部分权限和费用限制](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L2011-L2029)也会传入。[子运行](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L2122-L2139)直接接收 `ctx.deps`。依赖不会自动变成提示词，工具返回、动态指令等可以把它带入模型。 |
| 结果 | 普通前台委派成功时，父模型拿到 [`str(result.output)`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L2243-L2255)，不自动附上子工具的原始返回。子助手可以把原文写进结果。应用还可[单独订阅子运行事件](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_capability.py#L320-L323)。启用 TaskControl 时，[`list_tasks`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L1627-L1639) 仅列出调用方的[后代任务](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L735-L748)，不列同级助手。 |
| 特例 | [`include_self=True`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_capability.py#L396-L408) 委派给同一 Agent 时会带上它绑定的指令、能力和工具，父级 `run()` 临时追加的指令不随行。续跑取得的是[该子助手保存的历史](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L2387-L2397)。 |

## 两个助手同时运行

[离线探针](../../.scratch/task-data-model/harness_context_probe.py#L68-L125)让 A、B 两个工具都启动后，才允许 A 写入标记，再由 B 读取。三方的运行号和会话号均不同。父、A、B 各请求两次模型，末列为[父级累计用量中的请求数](../../.scratch/task-data-model/harness_context_probe.py#L213-L244)。

| 配置 | B 读到的依赖标记 | B 读到的同名文件 | 请求数 |
| --- | --- | --- | ---: |
| 默认 | A 写入 | A 写入 | 6 |
| 仅 [`forward_usage=False`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L2032-L2053) | A 写入 | A 写入 | 2 |
| 两者 [`read_only=True`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/workspaces/readonly.py#L20-L54) | A 写入 | 父原文，A 写文件被拒 | 6 |
| 只有 B 指定 [`working_directory`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_toolset.py#L1323-L1349)，解析器给它单独的后端 | A 写入 | B 原文 | 6 |
| 两个 Agent 分别 [`override(deps=…, workspace=…)`](../../.scratch/task-data-model/harness_context_probe.py#L188-L206)，并关闭用量转发 | 空 | B 原文 | 2 |
| [同一 Worker](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_worker.py#L154-L184) 服务两个远程助手，内存传输 | A 写入 Worker 依赖 | 未挂载 | 6 |

- **只读限制写入和命令。** 新委派即使配置了 `workspace_resolver`，省略目录也直接沿用父工作区。[`SubAgents.workspace`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_capability.py#L356-L374) 只选择读取助手定义的位置。只改目录[不能限制路径访问](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/workspaces/workspace.py#L885-L897)。持久委派和远程委派不支持指定另一目录。
- **换依赖也有范围。** [`Agent.override`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/__init__.py#L3105-L3139) 在对应上下文内替换依赖和工作区，重复调用同一 Agent 会复用那份配置。实验中本地子运行仍继承 [`user_id`](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/_run_user.py#L11-L19) 和[截止时间](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/agent/abstract.py#L739-L742)。[远程 Worker](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_worker.py#L289-L316) 用自己的依赖，单独计量后[合回父级](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_control.py#L551-L559)。[DBOS 持久执行不支持远程委派](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/sub_agents/_capability.py#L179-L193)。
- **新会话号不会过滤显式历史。** [直接传 `message_history` 的对照](../../.scratch/task-data-model/harness_context_probe.py#L277-L312)中，`conversation_id="new"` 仍带旧 `system_prompt` 和工具返回。旧 `instructions` 留在历史对象里，当前生效的是接收方的指令。[官方跨助手历史说明](https://pydantic.dev/docs/ai/core-concepts/message-history/#sharing-messages-between-agents)

## 对 OrchMesh 的含义

没有一个选项会同时隔离消息、依赖、工具权限和存储。现行[子任务受理](../../apps/server/src/orchmesh/platform/admission.py#L256-L296)已清空历史和文件基线，单独核准输入。[平台调用](../../apps/server/src/orchmesh/platform/agent.py#L326-L336)把包含原文、指令、工具目录和任务凭据的 [`Turn`](../../apps/server/src/orchmesh/platform/agent.py#L37-L47) 放在依赖中。[工作区工具](../../apps/server/src/orchmesh/platform/agent.py#L171-L188)按 `ctx.deps.token` 选任务。若直接套用本地委派并复用这批工具，子助手会沿用父任务身份，Harness 只读包装管不到这条路径。独立授权的工作应保留各自的 Task、凭据和文件授权，只传本次需要的文字和获准文件。

## 复现

```bash
PYDANTIC_AI_NO_BANNER=1 apps/server/.venv/bin/python -B .scratch/task-data-model/harness_context_probe.py
```

六组并发、[自身委派](../../.scratch/task-data-model/harness_context_probe.py#L247-L274)和显式历史对照通过。使用 `FunctionModel`、内存工作区和 `InMemoryTransport`。未运行真实模型、跨进程传输、DBOS、数据库或虚拟机。表中对象共享只在该进程内验证，持久执行限制据锁定版源码。
