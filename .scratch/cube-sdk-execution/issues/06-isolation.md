# 不用 bwrap 时，哪些权限必须由平台和虚拟机分别限制

Type: grilling
Label: wayfinder:grilling
Status: open
Blocked by: 01, 02

## Question

用户只给 Agent 查看技能的权限，随后另一个有执行权限的任务要安装依赖并运行脚本。如何保证前者不能执行代码，后者也只能操作获准的资源？

仅查阅绑定 Skill 不创建虚拟机。首次操作工作区即启动 Cube，如何保证未获权限的 Agent 不能借查阅触发工作区操作？五个文件工具怎样限制目录和文件种类，防止链接、路径变化、超大文件和复杂正则影响其他用户或平台？现有[受控文件读取](../../../apps/server/src/orchmesh/workspace_access.py#L16-L60)与[DSH 本地文件及搜索接口](../../../docs/research/dsh-six-tools-cube-sdk-20261218.md#L11-L17)分别能保障什么？

逐项明确凭据归属、代码执行身份、文件视图、只读挂载、进程与资源上限、外网、内网及管理接口的权限。脚本默认断网，批准的依赖源用完如何撤回权限，怎样与平台独立授权的 Web、MCP 分开？

尤其要区分给一次命令指定普通用户，与阻止脚本调用 Cube 内置管理服务 `envd` 的权限。哪些限制必须在模板或节点强制执行？哪些能直接由官方 SDK 表达？恢复后如何重新核实？若只能靠提示词维持某项限制，应怎样判断这项缺口的影响？

参考[权限边界](../../../docs/architecture/execution-directories-and-permissions.md#L9-L42)、[主任务与委派执行权限](../../../apps/server/tests/test_execution_continuity.py#L33-L112)、[原模板和网络假设](../../../docs/research/cubesandbox-task-refactor-20261218.md#L64-L71)。

本题依赖[从读技能到交付文件，Agent 需要哪些执行工具](01-execution-scope.md)、[官方 SDK 能对实例身份、执行权限和停止结果给出哪些保证](02-sdk-evidence.md)。
