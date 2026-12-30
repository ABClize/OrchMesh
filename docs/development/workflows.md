# 在原对话里调用工作流

2026-12-30 · [Issue #2](https://github.com/ABClize/OrchMesh/issues/2) · [调研、架构图与开发顺序](../research/workflow-20261229.md) · [运行与升级](task-runtime-v2.md#v231-子流程)

从「智能体库 → 工作流」打开[编排器](workflow-studio.md)，可以从空白或模板开始，连线、调试并发布个人工作流。默认主助手能在正式对话中调用已发布流程。工作在后台运行，用户可以继续聊天。新账号的工作流目录为空，模板需要先试跑、发布才能调用。

可以由已授权的智能体选择工具，也可以在编排时[直接指定 MCP 工具与参数](workflow-tools.md)。自定义代码和外部发布另行讨论。

## 核对一次对话调用

例如要检查讲座还有没有座位。新建工作流「讲座余座核对」，声明座位数和报名人数两个正整数输入，用整数减法计算座位数减去报名人数，把差值接到交付结果。在描述里说明负数表示缺座。整图试跑成功后发布。

在主助手对话里问“讲座有 53 个座位，报名 61 人，坐得下吗？”打开任务详情，核对输入和差值 `-8`，再看原对话有没有说明还差 8 个座位。换成 76 个座位、49 人报名，应该还剩 27 个座位。回答的措辞由主助手根据问题和已提交结果决定。

## 升级前检查

旧的装箱复核和出货复核专用入口已经移除。升级前用原版本排空任务、待投递回报并备份。检查草稿、发布版本及其引用的子流程。用到 `pack`、`stock`、`packaging`、`full` 专用步骤或 `packing-v1` 的流程，需要改用整数运算、工具、智能体或文本模板重建。先试跑并发布子流程，再更新父流程绑定。请同时更新直接调用旧出货接口的客户端。

升级不会删除历史记录，也不会自动改写旧流程。旧版试跑记录仍可查看，重新发布前必须在当前版本试跑整个流程。无法打开的流程仍可在列表中下架和归档。下架、归档及恢复接口在图无法解析时只返回草稿摘要。无法解析的版本不提供派工。普通流程按作者声明的字段交付，字段名和文本内容不会触发额外的业务判断。

## 版本与停止

| 事件 | 已受理的任务 | 下一次调用 |
| --- | --- | --- |
| 智能体从 v3 更新为 v4，工作流 v1 仍绑定 v3 | 继续使用 v3 | v1 仍使用 v3 |
| 选择新绑定，确认生成工作流 v2 | v1 的排队、等待和恢复都按 v3 执行 | v2 使用新绑定。旧回执重放仍返回原任务 |
| 子流程改版 | 使用受理时的版本和原授权 | 父流程仍按绑定版本运行，改绑后需要重新试跑发布 |
| 子流程下架 | 原授权有效时可继续 | 依赖它的父流程停止受理 |
| 普通下架智能体 | 若授权仍有效，可按原版本派出尚未开始的节点 | 依赖它的流程停止受理 |
| 紧急停用智能体 | 禁用该智能体已有版本，向所有受影响的活动任务树请求停止 | 重新试运行并发布安全版本后，还要重新绑定 |
| 撤销 v3 的个人 MCP 授权 | 后续需要 v3 授权时拒绝访问。紧急模式同时请求停止受影响的树 | v4 的独立授权保留。可从「曾绑定的智能体授权」撤销历史授权 |

“正在停止”表示写入资格已被撤回，执行端可能还在退出。已发生的外部操作无法自动撤销。若回执缺失，请在子任务里核实，勿重复发起。分支失败时会停止仍在执行的兄弟分支，等所有子任务结算后回报失败。

## 代码与接口

- [目录与版本](../../apps/server/src/orchmesh/platform/workflow_catalog.py)提供 `GET /api/workflows`。只有当前用户已发布且有权执行的流程可由助手调用。
- [个人草稿与版本](../../apps/server/src/orchmesh/platform/workflow_studio.py)通过 `/api/workflows/drafts` 保存受控图，提供试跑、历史、发布、下架与归档。[图编译器](../../apps/server/src/orchmesh/platform/workflow_graph.py)校验连接及执行计划。图中不能提交可执行脚本。
- [派工](../../apps/server/src/orchmesh/platform/background.py)按工具调用标识防重。用户明确再次发起的另一笔订单可以使用相同输入。受理时冻结流程定义、输入、绑定与连接引用。每次派发和恢复还要复核权限，过期授权不会被新授权自动替换。
- [执行器](../../apps/server/src/orchmesh/platform/workflow_runtime.py)使用 Python 标准库对受控有向无环图排序，最多 64 个节点。小图采用 `task.workflow_steps` 存储节点状态和结果，与任务、委派回执及等待一起提交。调研中考虑的独立节点表暂未引入。若开放大图、长输出或按节点检索，需复评存储方式。
- [任务详情](../../apps/server/src/orchmesh/platform/observation.py)通过 `GET /api/tasks/{task_id}` 返回 `workflow_id`、`version_id` 和 `workflow_steps`。规则节点没有模型请求记录。智能体节点和子流程节点分别关联自己的子任务。DBOS 使用原有队列，Pydantic AI 只执行智能体轮次。
- [回报](../../apps/server/src/orchmesh/platform/background.py)沿用原对话的投递和未读机制。成功且不含私有答复的工作流在结果为 1 至 6,000 个字符时交给主助手组织回答。其余工作流直接显示已记录的结果或状态。模型整理失败时保留原始结果，不重新执行流程。任务详情可查原始数据。

## 验收记录

在仓库根目录使用锁定依赖。服务级脚本会创建并清理独立 PostgreSQL。默认使用脚本模型和可计数的本地 MCP。

```sh
./scripts/check.sh
./scripts/test.sh
uv run --directory apps/server --locked python ../../scripts/acceptance/migration.py
uv run --directory apps/server --locked python ../../scripts/acceptance/workflows.py
uv run --directory apps/server --locked python ../../scripts/acceptance/workflow_tools.py
uv run --directory apps/server --locked python ../../scripts/acceptance/workflow_order.py
uv run --directory apps/server --locked python ../../scripts/acceptance/workflow_subflows.py
```

以下命令使用配置中的真实模型，会产生费用。库存和签收数据来自本地测试环境。

```sh
uv run --directory apps/server --locked python ../../scripts/acceptance/workflows.py --live
uv run --directory apps/server --locked python ../../scripts/acceptance/workflow_order.py --live --similar
```

- [工作流验收](../../scripts/acceptance/workflows.py)从普通草稿试跑单价复算，核对试跑总价 27 元、发布后总价 88 元。脚本模型另测混合回报和双用户流程。两个智能体并行运行，等待期间更新绑定并重启，核对原任务仍使用旧版本且仓库只查一次。
- [订单验收](workflow-order-acceptance.md)检查包装复核和签收查询能否各自选对流程。按版本、授权、工具调用及实际输出核对执行。对话内容单独查看，追问无需再次查库。

## 发布前还要核对什么

本地结果支持在隔离环境试用上述场景。真实模型只测过少量订单和相似流程，尚不能推断其他业务的命中率。正式接入前应在目标环境核对业务权限、工具写入和回执约定，以及大目录检索和并发时的响应时间。

本次没有访问真实仓储系统，没有在目标生产环境压测，也没有运行全套 gVisor 验收。升级前须按[运行手册](task-runtime-v2.md#跨版本升级)排空旧版任务及待投递回报并备份，所有执行进程一起切换到 `orchmesh-v2.31`。
