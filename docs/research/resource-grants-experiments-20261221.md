# 删除、下架和撤权在什么时候生效

2026-12-21 · [设计建议](resource-grants-20261221.md) · [MCP 源码](resource-grants-mcp-20261221.md) · [Skill 源码](resource-grants-skills-20261221.md) · [开源产品对照](resource-grants-peers-20261221.md)

**最值得先修的两件事都在 MCP 连接上。** 试跑后更换服务器，原有试跑仍可用于发布。对一个已经发出的请求，平台在收到回信前删除连接，原有客户端仍会把答复交给模型。把连接修订号提前固定，再在回执事务里复核，两个现象在实验副本里都能阻止。

实验基线为 `b1f4b5f`。运行两个临时账号、一次性 PostgreSQL 16.10、真实 FastAPI、DBOS 3.9.0、Pydantic AI 2.83.0 和 Harness 0.83.0。HTTP 模型按脚本触发动作，MCP 服务只监听本机，凭据和资料全部合成。实验回答平台能否允许这些动作，不估计真实模型主动触发的概率。

## 1. 谁拥有知识，谁拥有执行中的连接

[双账号脚本](../../.scratch/task-data-model/resource_revocation.py)中，甲是发布者，乙是无 MCP 的普通使用者。使用两个本地服务器，首个只接受甲的合成凭据。切换后使用另一地址、清空旧凭据。通过实际服务器调用记录和随机响应标记区分两个来源。

| 顺序 | 动作 | 基线和隔离副本的共同结果 |
| --- | --- | --- |
| 1 | 乙删除甲的知识和 MCP | 两次均返回 404 |
| 2 | 乙把私人资料关联到某个助手。默认助手在等待中，乙把原文从 V1 改到 V2，再回答 | 默认助手的下一次检索读到 V2。当前 `agent_id` 未构成私人知识的独立访问限制 |
| 3 | 甲的两个助手都绑定知识 V1 和连接。乙分别启动任务，停在待用户回答处。甲改原文为 V2，并尝试删除 | 活跃草稿仍引用时删除返回 409。下架一个助手、把另一个的草稿解绑后可以删除原文。另一个助手的广场响应仍含 V1 |
| 4 | 杀掉应用和临时 PostgreSQL，重启并回答原来的问题 | 两个已受理任务第一次检索都得到甲的 V1，没有甲的 V2 或乙的私人 V2。已下架助手还能调用原绑定连接。对原对话另开新任务被拒绝，仍在架的版本新任务继续读到 V1 |

这里用的下架操作是 [DELETE /agents/{id}](../../apps/server/src/orchmesh/platform/catalog.py#L337-L345)。[新受理会检查归档状态](../../apps/server/src/orchmesh/platform/admission.py#L115-L141)，已受理任务的知识来自冻结定义，连接检查也未把归档等同于撤销。测试没有造出新的数据副本清除功能。

## 2. 接口地址变化和在途响应

[实验补丁](../../.scratch/task-data-model/resource-pin-mcp.diff)只应用于临时源码副本。两组从相同基线和空数据库开始运行。

| 时间窗口 | 当前版本 | 应用实验补丁 |
| --- | --- | --- |
| 试跑成功后，甲换地址，再按原草稿发布 | HTTP 200 | HTTP 409，须重新试跑 |
| 模型已拿到工具定义，暂停模型回复，甲换地址再放行 | 调用返回 `MCP_REVOKED`，没有发往任一服务器 | 同左 |
| 任务在等用户回答，甲换地址后再回答 | 任务失败，没有把旧任务发往新地址 | 同左。尚缺面向用户的更具体恢复提示 |
| 旧发布版接收一项全新工作 | 调用新服务器成功，未重新发布 | 受理返回 409，重新试跑并发布后新请求才成功 |
| 新服务器已登记请求但未返回。甲删除连接，随后放行答复 | 响应标记出现在操作回执和下一次模型请求 | 回执有记录，正文替换为 `MCP_RESPONSE_WITHHELD`，该次工具返回无标记 |
| 同一任务再调一次，随后同对话另开任务 | 第二次调用被拒，未再次发送。另开任务返回 422 | 同左 |

对照使用同步事件、待答问题和服务端实际收到请求的记录确定先后次序。撤权时点在服务端收到请求与发回响应之间。没有依靠固定睡眠猜时序。

补丁复用现有连接修订号，提前加入试跑和发布定义，受理时重新比对，广场响应滤掉新增修订字段。复用 [操作回执事务](../../apps/server/src/orchmesh/platform/operations.py#L165-L197)，写回响应时再核对连接。已发送的调用即使结果被隐藏，也不得按未发送自动重试。

**尚未覆盖的边界**

- 同一服务器在地址、凭据不变时修改工具或实际业务语义，现有配置修订号感知不到。远端身份、操作名单、数据范围仍需单独管理。
- 回执已经提交后才撤权、DBOS 已缓存旧步骤、外部请求已离开本机等情形，需要在下一次披露时另查。实验没有撤回已交付副本，也没有阻止所有并发窗口的外发。
- 补丁仍沿用作者连接和现有广场响应。既有发布版本若缺少修订标识，将被要求重新发布。直接把它应用到生产环境无法完成授权重构。

## 3. 中间助手能转交自己读不了的文件吗

[文件实验](../../.scratch/task-data-model/resource_files.py)用同一套双账号服务。乙在报价对话上传两份文件。报价助手只把其中一份交给协作助手。协作助手没有文件读取工具，先尝试把未获授权的文件交给执行助手，随后改为获准的文件。执行助手在 BoxLite 0.10.8 和 KVM 上实际读取文件、列出输入目录。

- 乙能下载输入文件。甲即使是发布者兼管理员，也不能通过本次测试使用的普通文件下载和对话输入列表接口读取乙的文件。此结论不覆盖管理员另有权限的任务观测入口。
- 未获授权的文件传递返回 `AGENT_UNAVAILABLE`，没有创建额外任务。获准的文件可继续向下传递，最终只有三个任务。虚拟机读到指定内容，输入目录不含另一份文件。
- 任务完成后再上传第三份文件。原对话新任务看见这份文件名，从原任务位置分支则只看见前两份。此步骤验证模型所见元数据。交付件领取后只读及分支读取已由[前一轮虚拟机实验](context-sharing-experiments-20261221.md)覆盖。

[文件授予逻辑](../../apps/server/src/orchmesh/platform/admission.py#L151-L192)目前没有独立的“只许接收者使用，禁止继续转交”开关。[对话输入接口](../../apps/server/src/orchmesh/platform/inputs.py)只提供上传和列举。没有用直接删除数据库行来冒充产品撤权，也没有声称能从正在运行的虚拟机擦除材料。

## 4. 可复用的测试与 SDK 行为

- [Skill 三组补测](../../.scratch/task-data-model/resource_skills.py)覆盖双账号发布、更新、安装、停用、删除、手动技能、委派、复用和预览。使用本地 SQLite 和进程内 HTTP，模拟调度。详见[结果](resource-grants-skills-20261221.md)。
- [MCP 工具目录探针](../../.scratch/task-data-model/resource_mcp_tools.py)通过 ASGI、模拟 MCP 服务和 FunctionModel 核对界面专用工具、目录过滤、直接调用钩子、缓存及同名工具变化。确认全量模式下界面专用工具进入模型请求，按需模式只确认它进入候选目录。详见[结果](resource-grants-mcp-20261221.md)。
- 基线 16 个测试文件共 90 项通过，含新增的 3 项 Skill 补测。隔离副本 6 个文件共 35 项通过。两组有交集。均有一条 FastAPI 引入的 OpenTelemetry 弃用警告。四份新探针通过 Ruff、Pyright 检查。没有进行真实付费模型、浏览器、外部服务或生产环境验收。

## 复现

在项目根目录执行 Bash。使用本地已安装的服务端锁定依赖。使用 Docker 运行一次性数据库和构建本地 OCI 文件系统，只有最后的文件实验需要 Linux KVM。命令不接入项目运行中的数据库或读取原对话。复用[上一轮脚本](../../.scratch/task-data-model/context_service.py)里的临时账号和 MCP 服务。

```bash
set -euo pipefail
root="$PWD"
lab="$(mktemp -d)"
trap 'rm -rf -- "$lab"' EXIT
probe="$root/.scratch/task-data-model"
py="$root/apps/server/.venv/bin/python"
for variant in base pin; do
  mkdir -p "$lab/$variant"
  git archive b1f4b5f apps/server scripts/acceptance deploy/sandbox.Dockerfile |
    tar -xC "$lab/$variant"
  ln -s "$root/apps/server/.venv" "$lab/$variant/apps/server/.venv"
done
cp "$probe/resource_skills.py" "$lab/base/apps/server/tests/test_resource_skills.py"
(
  cd "$lab/base"
  export PYTHONPATH="$PWD/apps/server/src"
  "$py" -B "$probe/resource_revocation.py"
  "$py" -B "$probe/resource_mcp_tools.py"
  cd apps/server
  "$py" -m pytest -q tests/test_{resource_skills,agent_mcp,async_collaboration,task_coordination,task_admission,task_workspace,workspace,capabilities,skills,skill_deletion,skill_search,skill_installations,skill_authoring,skill_runtime,mcp_runtime,admin_agent_deletion}.py
)
(
  cd "$lab/pin"
  git apply "$probe/resource-pin-mcp.diff"
  export PYTHONPATH="$PWD/apps/server/src"
  "$py" -B "$probe/resource_revocation.py" --pinned
  cd apps/server
  "$py" -m pytest -q tests/test_{agent_mcp,mcp_runtime,mcp_observation,task_admission,agent_authoring,task_coordination}.py
)
(
  cd "$lab/base"
  export PYTHONPATH="$PWD/apps/server/src"
  export ORCHMESH_DATA_DIR="$lab/sandbox"
  "$py" -c 'from orchmesh.cli import build_image; from orchmesh.config import Settings; build_image(Settings(_env_file=None))'
  export ORCHMESH_SANDBOX_IMAGE_DIR="$lab/sandbox/images/current"
  "$py" -B "$probe/resource_files.py"
)
```
