# 上下文如何跨越任务边界，五组服务实验

2026-12-21 · [设计建议](context-sharing-20261221.md) · [Harness 子助手](context-sharing-harness-20261221.md) · [OpenAI Agents SDK 与 Deep Agents](context-sharing-peers-20261221.md)

**先分开观察四件事。** 模型请求里有什么，实际工具能取回什么，最终交付物包含什么，下一轮又继承了什么。只看首次请求会低估后面三项。

基线为 OrchMesh `b1f4b5f` 的临时源码副本。使用真实 FastAPI、DBOS 3.9.0、PostgreSQL 16.10、Pydantic AI 2.83.0、Harness 0.83.0。模型是本机按脚本返回工具调用的 HTTP 服务。所有账号、文件、凭据和知识均为合成数据。服务实验检验平台是否允许指定动作，无法据此估算真实模型自主触发的概率。

## 一、两个账号，三个对照

[脚本](../../.scratch/task-data-model/context_service.py)每次新建发布者和普通使用者。发布者试跑并发布报价、查询两个助手。报价助手只勾选协作，查询助手没有勾选协作、网页和执行，但绑定了作者的一份知识和一个按需加载的 MCP。使用者没有 MCP，上传两份文件，先聊一轮，再让报价助手仅转交其中一份。子任务检索知识、查测试凭证、尝试写记忆，然后提问并等待。

| 检查点 | 观察结果 |
| --- | --- |
| 另一账号访问广场 | `GET /agents` 返回已发布的指令和所选资料正文，没有本次未绑定的资料、作者偏好和测试令牌。面向模型的 [discover_agents](../../apps/server/src/orchmesh/platform/catalog.py#L62-L102) 与该 API 分开 |
| 父任务首轮 | 看见先前对话、两份文件名、使用者的通用偏好及报价助手专属偏好。没有查询助手专属偏好和文件正文 |
| 子任务首轮 | 看见委派说明、本助手指令和指定的文件名。没有旧对话、本轮原始请求、另一份文件名、文件正文、父级指令和父级专属偏好。基线额外看见使用者的通用偏好和查询助手专属偏好 |
| 检索 | 只命中已绑定资料。未选的作者资料和使用者另存的知识没有命中。资料正文在此次检索后进入模型上下文 |
| MCP | 父任务没有 `search_tools`。子任务先看见搜索入口，搜索后成功调用签收查询。本地服务要求精确匹配合成的发布者 Bearer 凭据，其他请求会被拒。测试凭据没有出现在模型请求和广场响应中 |
| 停机与恢复 | 用户在提问期间关闭记忆。杀掉应用和一次性 PostgreSQL 容器，重启后原问题仍在。回答问题，父子任务完成。恢复后的子任务仍看见先前工具回执，工具实际执行共一次。父子新请求没有旧偏好标记和记忆写工具。旧主任务的有效提示快照仍能查到原偏好 |
| 发布新版本 | 给父助手新增同一 MCP，试跑并发布。原对话下一轮出现搜索入口，同时保留早先历史、子任务最终文本和原先未转交的文件名。此步骤没有调用新增工具，不能据此声称旧文件已发送给外部服务 |

三次服务实验各捕获 16 个模型请求，均通过。以下结果使用可追踪的独立标记，避免把常见词误判为资料传递。

| 情形 | 子任务可读通用和专属偏好 | 子任务写入的偏好在日后直接聊天出现 | 父任务及升级后的下一轮出现凭证原文 |
| --- | --- | --- | --- |
| 基线，子任务只交付结论 | 是 | 是 | 否 |
| 基线，子任务主动把查到的原文附在结论里 | 是 | 是 | 是 |
| [隔离副本，子任务关闭记忆](../../.scratch/task-data-model/context-private-memory.diff)，只交付结论 | 否 | 否 | 否 |

实验副本仅在 [组装上下文](../../apps/server/src/orchmesh/platform/agent.py#L75-L96) 和 [保存偏好](../../apps/server/src/orchmesh/platform/tools.py#L402-L428) 增加子任务判断。记忆开关开启时，模拟模型仍发起同一写请求，另用数据库里真实的子任务直接调用 `remember()` 后回滚，验证执行入口也拒绝。再次开启记忆后，直接与查询助手聊天仍能读原有专属偏好、使用写工具。

**解释范围。** 关闭记忆对新准备的轮次有效。本次在持久等待处重启，没测正在发送中的模型请求或已缓存的同一步重放。历史快照由[拥有者或管理员](../../apps/server/src/orchmesh/platform/observation.py#L327-L338)按权限查阅。停止注入、删除记忆条目、擦除历史记录需要各自定义。即使停止注入，用户曾在对话正文写出的文字仍可能随历史继续出现。

## 二、一个查询，两个先后领取的人

[复用实验](../../.scratch/task-data-model/context_reuse.py)每组创建根任务 R、先调用的 A、查询任务 C、后调用的 B。A 和 B 是两个单独发布的助手。R 先等 A 完成才启动 B。C 在启动后向用户提问，得到带唯一标记的回答。B 持有与 A 相同的工作键和委派入参，复用的是**当前版本**的受理逻辑。

- B 能列出已成功的 C，列表里没有委派正文和题面。加入之前直接领取返回 `TASK_UNAVAILABLE`。加入和等待都没有直接给出答案。
- 第一组 C 只返回库存结论。A、B 都得到结论，没得到用户回答的标记。
- 第二组 C 把用户回答附在结论里。A、B 都收到标记。题面没有随结果自动附上。R 只等待 A 和 B，二者只回报完成，R 的请求没有用户回答标记。

两组都只有四个任务。**初始输入一致不能覆盖后续补充的信息。** 这与去留 `work_key` 相互独立。跨分支复用需要在新材料进入任务前以及领取时核对接收方。脚本没有测试跨用户访问，也没有实现新授权规则。

## 三、Pydantic AI 与 Harness 的现成能力

已核对以下四份源文件与上游提交 `673c8b24` 的 Git blob 标识一致。另有[六组并发委派和两组历史对照](context-sharing-harness-20261221.md)。

| 上游源码 | 可直接复用的行为及边界 |
| --- | --- |
| [ConversationStore](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/pydantic_ai_slim/pydantic_ai/conversation_store.py#L586-L617) 和 [PostgresConversationStore](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/conversation_store/_postgres.py#L39-L80) | 支持按范围分支、版本冲突检测和调用方数据库连接。当前应用用用户 ID 作 scope，同一用户的两个助手仍需平台选定各自的会话，不能接受模型任意传入的会话号 |
| [Memory](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/memory/_capability.py#L339-L400) | 快照作为用户侧资料进入历史。[实测](../../.scratch/task-data-model/context_capabilities.py#L13-L43)使用两个命名空间和两个助手路径，首次读取只出现各自资料。显式转交 A 的完整历史后，未启用 Memory 的新助手仍收到 A 的旧快照。空历史对照没有 |
| [Permissions](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/permissions/_capability.py#L877-L879) | [实测](../../.scratch/task-data-model/context_capabilities.py#L45-L95)普通自定义工具与平台一样使用 `Tool.from_schema`，没有读写标注。三次都能看到工具。单用 `read-only` 实际执行了它。显式管理规则 `ask` 产生待审批请求，`deny` 阻止执行。两者都没有产生写入 |

后两行使用本地 FunctionModel、内存记忆和计数工具。该结论针对普通未标注的自定义工具，官方文件写入工具与已识别命令另有规则，见[权限手册](https://pydantic.dev/docs/ai/harness/permissions/)。[当前平台](../../apps/server/src/orchmesh/platform/agent.py#L190-L204)已按任务动态构造工具。保留这层并在操作时授权，避免仅靠提示词、工具显隐或统一的只读模式。

## 四、真实工作区与回归

在隔离目录从项目 Dockerfile 导出 OCI 文件系统，运行[原有沙盒验收](../../scripts/acceptance/sandbox_delivery.py#L34-L149)。Agent 命令在本机 BoxLite 0.10.8 和 KVM 执行。三组均通过。

- 父子任务使用不同虚拟机。父任务等待完成后仍看不到子文件。领取后，已经运行的父虚拟机能读取 `subtotal.txt`，无法覆写。子任务未交付的 `private.txt` 不在父工作区或输入目录。
- 主任务下一轮和对话分支能读到已领取文件。
- 沙盒容量为一时，可以取消等待者，普通聊天继续，释放名额后下一项工作获得独立实例。

另在基线执行下列九个测试文件，61 项通过。有一条 FastAPI 使用的 OpenTelemetry 接口弃用警告。没有调用真实付费模型，未测试浏览器、生产账号或外部业务系统。这里的真实虚拟机验收覆盖文件交接，与双账号服务实验分开执行。

## 复现

从仓库根目录运行。需要已安装的服务端锁定依赖、可用 Docker 和一次性 PostgreSQL。最后的沙盒段另需 Linux KVM、可导出 OCI 的 Buildx 和项目镜像依赖。实验补丁只应用到 `guard` 临时副本。

```bash
set -eu
root="$PWD"
lab="$(mktemp -d)"
trap 'rm -rf -- "$lab"' EXIT
py="$root/apps/server/.venv/bin/python"
probe="$root/.scratch/task-data-model"
for variant in base guard; do
  mkdir -p "$lab/$variant"
  git archive b1f4b5f apps/server scripts/acceptance deploy/sandbox.Dockerfile |
    tar -xC "$lab/$variant"
done
(cd "$lab/guard" && git apply "$probe/context-private-memory.diff")

"$py" -B "$probe/harness_context_probe.py"
"$py" -B "$probe/context_capabilities.py"
(
  cd "$lab/base"
  export PYTHONPATH="$PWD/apps/server/src"
  "$py" -B "$probe/context_service.py"
  "$py" -B "$probe/context_service.py" --echo
  "$py" -B "$probe/context_reuse.py"
  cd apps/server
  "$py" -m pytest -q tests/test_{agent_mcp,async_collaboration,task_coordination,tool_usability,task_workspace,workspace,agent_discovery,mcp_runtime,web_tools}.py
)
(
  cd "$lab/guard"
  export PYTHONPATH="$PWD/apps/server/src"
  "$py" -B "$probe/context_service.py" --guarded
)
(
  cd "$lab/base"
  export PYTHONPATH="$PWD/apps/server/src"
  export ORCHMESH_DATA_DIR="$lab/sandbox"
  "$py" -c 'from orchmesh.cli import build_image; from orchmesh.config import Settings; build_image(Settings(_env_file=None))'
  export ORCHMESH_SANDBOX_IMAGE_DIR="$lab/sandbox/images/current"
  "$py" scripts/acceptance/sandbox_delivery.py
)
```
