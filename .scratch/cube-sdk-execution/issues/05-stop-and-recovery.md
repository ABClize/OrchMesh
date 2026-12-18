# 停止、超时和断线后，什么时候允许继续写文件

Type: grilling
Label: wayfinder:grilling
Status: open
Blocked by: 02, 03, 08, 10

## Question

用户主动停止、脚本报错、工具超时、等待用户回答、Worker 重启、节点失联，是不同的情况。每种情况分别应该结束哪一项工作、保留哪些进度、能否自动恢复？

允许在无法确认命令退出时销毁实例并换机，必须先确认旧环境不能继续写入。分别讨论三个容易混淆的场景。

- **首次分配时丢失回执**。假如使用 Cube 卷，能否先创建不带用户数据的空实例，确认归属后再用 [SDK 挂载工作卷](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/sandbox.ts#L1029-L1059)？如果挂载回执也丢了，怎样核实哪台机器已经获得写权？若采用创建时就授予目录的 host-mount，要怎样处理创建回执丢失或迟到的请求？
- **脚本执行时断联**。父进程已退出，子进程可能还在写图。什么证据足以让新实例取得工作区？若无法确认旧实例已退出，独立工作副本配合平台只接纳当前实例的结果，能否保护已保存进度？哪些数据可能丢失？
- **用户主动停止**。何时显示“正在停止”“结果待确认”或“已停止”？如何防止重启后自动恢复已经被用户停止的任务，或重复交付旧结果？

对照[当前停止入口](../../../apps/server/src/orchmesh/platform/engine.py#L1116-L1155)、[仍有写入者时拒绝下一轮](../../../apps/server/tests/test_native_sessions.py#L231-L258)、[恢复承诺](../../../docs/product/agent-platform-discovery.md#L100-L119)与[删除确认的限制](../../../docs/research/cubesandbox-task-refactor-20261218.md#L73-L77)。

本题依赖[官方 SDK 能对实例身份、执行权限和停止结果给出哪些保证](02-sdk-evidence.md)、[改图、续写和发布时，哪些文件变化必须保住](03-file-continuity.md)、[平台和 Cube 怎样看到同一份工作文件](08-workspace-visibility.md)和[Cube 怎样证明退出，DBOS 怎样接回原实例](10-lifecycle-evidence.md)。还需选择是否接受可信节点核验，以及证据不足时等待还是使用独立副本。
