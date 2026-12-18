# Cube 怎样证明退出，DBOS 怎样接回原实例

Type: research
Label: wayfinder:research
Status: resolved
Blocked by: 02, 09

## Question

沿 CubeSandbox 0.9.0 销毁、重启、路由、挂载和重连路径，核对哪些信号能证明进程退出、旧写权终止和资源清理。沿 DBOS Python 3.3.0 与 OrchMesh 的实际入口，核对数据库恢复、Worker 和工具重放、取消与回收。给出可实现的同实例接回步骤、不能继续的条件和分层验证证据。只做本地研究和隔离验证。

本题依据[官方 SDK 能对实例身份、执行权限和停止结果给出哪些保证](02-sdk-evidence.md)及[Cube 销毁后如何为下一次任务保留工作文件](09-workspace-storage.md)。

## Answer

DBOS 可以重进未记账的整段会话。先核对 Task 绑定、控制者、原私有令牌和已发操作，身份有效且没有未决操作时可接回同一实例。不能把删除成功当作旧目录已可交接。节点能提供进程身份，仍需排除迟到分配及其他写者。详见[生命周期与恢复实验](../../../docs/research/cubesandbox-dbos-lifecycle-20261218.md)和[节点退出证据](../../../docs/research/cubesandbox-exit-evidence-20261218.md)。已完成源码、隔离数据库与 SDK 模拟验证，未完成真实 KVM 验收。
