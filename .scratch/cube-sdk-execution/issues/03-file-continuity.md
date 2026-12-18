# 改图、续写和发布时，哪些文件变化必须保住

Type: grilling
Label: wayfinder:grilling
Status: open
Blocked by: 01

## Question

主任务交付了图 A。同一对话的下一次请求要修改原脚本生成图 B，同时一个子任务也在处理同名文件。怎样判断用户的工作没有被覆盖，两份交付仍可分别下载？

- 区分上传原件、工作副本、可续用脚本和依赖、只读 Skill、Skill 草稿、临时缓存与正式交付成果。明确同一主对话、历史分支、并行子任务各自可读写的范围。
- 若模型读完脚本后，其他命令已经改动它，是否必须拒绝旧内容覆盖？已经约定同一任务串行修改，这能否覆盖派生进程和重连后的旧写入者？
- 若沙盒写入成功但回执丢失、交付快照失败或读取时文件发生变化，什么可以重试，什么必须保留等待核实？哪些安全校验必须由平台控制？

依据见[后续确认的工作区约定](../../../docs/development/task-workspace-lifecycle.md#L3-L28)、[跨任务复用和隔离](../../../apps/server/tests/test_task_workspace.py#L40-L173)、[受控导出](../../../apps/server/src/orchmesh/workspace_access.py#L16-L60)和[官方 SDK 写入行为](../../../docs/research/cubesandbox-sdk-vs-dsh-ssh-20261218.md#L93-L96)。

本题依赖[从读技能到交付文件，Agent 需要哪些执行工具](01-execution-scope.md)。

本题先确定应保留的内容与版本，具体共享或同步方式另见[平台和 Cube 怎样看到同一份工作文件](08-workspace-visibility.md)。
