# 谁能用 Skill，停用后谁还能读

2026-12-21 · OrchMesh V2 `b1f4b5f` · [资源授权设计](resource-grants-20261221.md) · [三组补测](../../.scratch/task-data-model/resource_skills.py) · [复现](resource-grants-experiments-20261221.md)

**安装管个人点选，绑定管智能体带哪一版，任务授权管这一次能读什么、做什么。** 例如小林把报价模板 V1 绑进报价助手，小周无须安装就能使用该助手。小周想在普通聊天里自己点选这个公共模板，才需要先安装。模板里写了“执行脚本、登录采购系统”，也不会给任务增加执行权或采购账号。

## 当前产品怎么处理

| 操作 | V2 的实际边界 |
| --- | --- |
| 创作和试用 | [草稿归作者，管理员可按 ID 查阅](../../apps/server/src/orchmesh/platform/skill_authoring.py#L63-L73)。作者可在普通对话用 `/技能名` 选择允许手动调用的草稿。[独立 Skill 试用入口已移除](../api/skill-catalog.md#L56)，保留旧对话的冻结版本。私有草稿可以临时带给本轮自选助手，不能直接绑进智能体定义。[选择校验](../../apps/server/src/orchmesh/platform/capabilities.py#L43-L111) |
| 审核和共享 | 用户[提交时锁定文件包](../../apps/server/src/orchmesh/platform/skill_authoring.py#L432-L480)，由[管理员核对归属和基础版本后批准](../../apps/server/src/orchmesh/platform/skill_authoring.py#L559-L650)。管理员也能[直接导入公共库](../../apps/server/src/orchmesh/platform/skills.py#L568-L600)。其他登录用户可查看已发布版本的**全部文件**，包括参考资料和脚本。[删除私人创作项](../../apps/server/src/orchmesh/platform/skill_authoring.py#L347-L369)会撤回待审提交，公共版保留。 |
| 安装和解绑 | [个人安装](../../apps/server/src/orchmesh/platform/skill_installations.py#L103-L143)只关联账号和目录项。移除不影响其他人或已有绑定。系统内置创建器不可移除。智能体可直接绑定启用的公共版本，编辑草稿解绑后，要[重新试跑并发布](../../apps/server/src/orchmesh/platform/catalog.py#L299-L335)才改变对外版本。 |
| 委派 | [新子任务只用目标发布版](../../apps/server/src/orchmesh/platform/admission.py#L215-L252)。父任务选中的私人 Skill 不传递，委派说明里的斜杠也不能触发[仅限手动调用的绑定](../../apps/server/src/orchmesh/platform/capabilities.py#L179-L208)。这些限制管挂载，父助手仍可能把已读内容写进说明。 |

**预览也会披露正文。** 默认 OrchMesh 主任务即使没有选中本人草稿，也能通过 [`inspect_skill(scope=mine)`](../../apps/server/src/orchmesh/platform/skill_tools.py#L132-L169) 取得[正文和文件名](../../apps/server/src/orchmesh/platform/skill_tools.py#L219-L231)。实测同一任务直接读取对应 `/skills` 路径会被拒绝。建议预览也检查本次获准的草稿范围。把私有包临时交给别人的助手前，要考虑该助手[能调用哪些外部服务](../../apps/server/src/orchmesh/platform/admission.py#L215-L239)。

## 双账号实验

在 `/tmp` 源码副本运行 41 项仓库测试和 3 项补充测试，全部通过。使用[临时 SQLite 和进程内 HTTP](../../apps/server/tests/conftest.py#L12-L45)，[模拟调度并将试跑记为成功](../../apps/server/tests/scenarios.py#L12-L47)。以下测的是受理、发布判断、工具目录和实际文件读取。未调用真实模型、浏览器、DBOS 或虚拟机，也未验证并发撤权。

| 复验步骤 | 结果 |
| --- | --- |
| 甲发布绑定 V1 的助手，乙未安装。乙直接调用助手，再安装并等公共库更新到 V2 | 普通聊天未安装时手输命令返回 422。安装后手输取 V2，发布助手仍取 V1。乙卸载、甲仅改草稿解绑，发布助手仍取 V1。[版本核验](../../apps/server/src/orchmesh/platform/skills.py#L437-L468) |
| 管理员先停用再删除。每步都新建任务，同时让运行中的任务读原文件 | 新任务均返回 422，原任务均读到 V1。停用时乙还能下载 V1，删除后详情返回 404。[停用和删除](../../apps/server/src/orchmesh/platform/skills.py#L625-L670)需区分，删除还要求未归档助手草稿已解绑。[详情下载](../../apps/server/src/orchmesh/platform/skills.py#L534-L566)与[运行读取](../../apps/server/src/orchmesh/platform/skills.py#L486-L508)检查不同。 |
| 停用目标助手的一项仅限手动调用的 Skill，再委派 | 即使子任务根本用不到该项，[先核对整个发布版](../../apps/server/src/orchmesh/platform/admission.py#L115-L139)仍使新委派返回 422。[相同请求复用旧任务](../../apps/server/src/orchmesh/platform/coordination.py#L163-L179)仍成功。 |
| 绑定仅限手动调用的 Skill，依次用普通消息、[菜单格式](../../apps/web/src/features/chat/commands.ts#L27-L59)、纯文本 `/技能名` 试跑，每次成功后发布 | 依次返回 409、409、200。普通消息过滤掉手动项，菜单请求多出 [`input_capabilities`](../../apps/server/src/orchmesh/platform/capabilities.py#L169-L176)，发布时却比较[整个任务生效定义](../../apps/server/src/orchmesh/platform/catalog.py#L310-L327)。建议比较试跑保存的智能体版本与待发布定义，另查试跑是否借用了额外资源。 |

## 建议保留和补齐的规则

1. **沿用现有包和权限检查。** [Agent Skills 规范](https://agentskills.io/specification)定义了包结构和分层加载，`allowed-tools` 仍是实验字段。平台已用 [Harness 解析](../../apps/server/src/orchmesh/platform/skills.py#L191-L223)。实测声明 `allowed-tools: Bash` 的包能读，未授执行权时调用命令仍返回 `EXECUTION_DENIED`。[读文件与执行分开检查](../../apps/server/src/orchmesh/platform/workspace_tools.py#L243-L273)。允许通用命令后，应把已挂载脚本视为可运行，外发限制还需约束沙盒网络和工具出口。
2. **按来源放置说明。** 当前把技能描述写进 [instructions](../../apps/server/src/orchmesh/platform/agent.py#L106-L137)。可复用 [Harness Skills 的来源分层](https://pydantic.dev/docs/ai/harness/skills/)，用户或外部包的描述、正文以有来源的数据展示。审批发布不自动提升为平台指令。[上游目录处理](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/skills/_capability.py#L125-L147)与[调用标志](https://github.com/pydantic/pydantic-ai/blob/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7/src/pydantic_ai_harness/pydantic_ai_harness/skills/_loader.py#L129-L143)已与本地 0.83.0 源码核对。
3. **分开普通停用和紧急撤销。** 普通停用阻止新受理，原任务按冻结版本完成。紧急撤销应标明撤销某次发布还是封禁完全相同的文件包。[相同包共享摘要](../../apps/server/src/orchmesh/platform/skills.py#L253-L296)，前者按目录 ID 和版本判断，后者按包摘要判断。下载、预览、受理、复用、读取、挂载、模型发送和恢复前都需复核。若包已[挂载到运行环境](../../apps/server/src/orchmesh/platform/sandboxes.py#L145-L160)，还要停掉受影响任务和虚拟机，隔离相关历史、保存点和待交付结果。已经下载或发出的内容无法追回。V2 尚无这套紧急撤销机制。
