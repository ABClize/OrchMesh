# OrchMesh 任务执行需要哪些能力，纯 CubeSandbox SDK 能否满足

Label: wayfinder:map

## Destination

从用户实际要完成的任务出发，确定 DSH 执行能力中哪些必须保留、哪些可以简化、哪些可以删除。判断只用 CubeSandbox 官方 SDK 能否同时撤掉 SSH、DSH Helper 和 bwrap，达不到时指出具体缺口和受影响的产品能力。

## Notes

- 用户确认的首版范围为执行 Python、Node、Shell、Skill 脚本与构建命令。用户看任务进度和结果，无需交互终端、逐行命令日志或长期后台服务。
- 同一任务串行执行会改工作文件的命令，各自隔离的子任务可以并行。普通报错可原地修复。命令卡死又无法确认退出时，允许销毁实例并丢失临时进程与未保存状态。确认旧环境不能再写入后，才能从保存的文件和进度继续。结果未知的操作不自动重发。
- 脚本默认断网，仅在需要下载依赖时放行批准的源。Web 与已授权 MCP 由平台独立调用。地图和实验记录随 `research` 分支同步。

- 2026-12-18 已与用户确认评估边界。允许少量平台工具适配，允许配置 Cube 原生模板与内置服务。需要自建机内常驻助手、直接接底层协议、保留 SSH 或 bwrap 的做法都单独标为超出纯 SDK。记录任何只能通过绕开 SDK 直接调用管理接口满足的条件。
- 沿用[任务与对话的约定](../../GLOSSARY.md)。每个需要执行的 Task 按需使用一个逻辑沙盒，同一时刻最多一个实例可写。Docker 可用于部署，Agent 代码只在 Cube 的任务微虚拟机运行。保留 DSH 的模型循环和会话、DBOS 等待和接管、平台授权与 A2A 协作。
- 讨论用例贯穿「读 Skill → 处理销售表并生成图 → 出错后修正 → 交付 → 下一次追问改图」。分别检验并行委派、断线、停止、重启、切换用户和历史分支。既有[产品需求](../../docs/product/agent-platform-discovery.md#L91-L119)与[后续工作区约定](../../docs/development/task-workspace-lifecycle.md#L3-L28)有差异时，区分临时文件、可续用的工作文件与独立交付成果。
- 以 [OrchMesh 现有工具组合](../../apps/runtime/task-remote.mjs#L13-L48)、DSH 0.3.0-rc.3 和 CubeSandbox v0.9.0 为对照。[上次评审](../../docs/research/cubesandbox-sdk-vs-dsh-ssh-20261218.md)按尽量兼容原工具比较，本次重新审视该前提。静态源码、模拟实验和真实 KVM 验收分开记录。
- 每次按 `wayfinder` 选择一项未认领且依赖已解决的问题。讨论时用 `grilling` 和 `domain-modeling`，外部事实用 `research`。本地 Markdown 跟踪，问题按文件编号排序，认领先写 `Status: claimed`，结论写入该问题的 `## Answer` 后更新索引。地图只用于规划。

## Decisions so far

<!-- 每项已解决问题保留一个标题链接和一句摘要。 -->
- [官方 SDK 能对实例身份、执行权限和停止结果给出哪些保证](issues/02-sdk-evidence.md) 托管卷可先绑定空实例再挂卷，模板权限和输出限额需验证，单凭删除成功无法确认旧实例停止写入。
- [从读技能到交付文件，Agent 需要哪些执行工具](issues/01-execution-scope.md) 六个工作区工具在同一台任务 Cube 内操作文件。首次访问工作区或运行命令才启动，单独查阅绑定的 Skill 免启动。
- [Cube 销毁后如何为下一次任务保留工作文件](issues/09-workspace-storage.md) 节点目录可跨实例重挂。纯 SDK 在故障下缺少旧写权已撤销的证明，需验证停写证据或独立副本。
- [Cube 怎样证明退出，DBOS 怎样接回原实例](issues/10-lifecycle-evidence.md) 平台按 Task 绑定和操作记录接回原实例。SDK 删除成功无法证明所有旧进程已退出，直挂交接还需核验节点和未决分配。

## Not yet specified

- 若某种必要行为超出官方 SDK，需要根据实际缺口再界定可接受的产品调整或最小例外。
- 工作区验收样例已列出。其他未决能力需要根据各自的用户路径补充验收。

## Out of scope

- 开发或部署新执行链路、运行真实模型或 VM 验收、修改数据库与现有任务数据。
- 重新选择虚拟化产品、重写 DSH 循环或 DBOS、增加另一套恢复队列，或在宿主机与 Docker 上备用执行 Agent 代码。
- 修改现有上线计划、切换生产流量或对运行性能作未经测量的承诺。
