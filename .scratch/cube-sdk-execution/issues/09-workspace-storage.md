# Cube 销毁后如何为下一次任务保留工作文件

Type: research
Label: wayfinder:research
Status: resolved
Blocked by: 01, 02

## Question

已确定六个工作区工具共用 Task 的 Cube。按固定版本核对本地目录、托管卷和独立副本，梳理写入路径、创建与回收、跨 Task 重挂和旧实例退出证据。结合单机部署与历史数据给出建议，标明纯 SDK 能做到哪一步、还须实测什么。仅做源码研究和隔离测试，不部署。

本题依据[从读技能到交付文件，Agent 需要哪些执行工具](01-execution-scope.md)和[官方 SDK 能对实例身份、执行权限和停止结果给出哪些保证](02-sdk-evidence.md)。

## Answer

[工作区挂载和持久化研究](../../../docs/research/cubesandbox-workspace-persistence-20261218.md)与[四种托管卷驱动的证据](../../../docs/research/cube-volume-storage-evidence-20261218.md)已保存在本地。

同一节点的主对话目录可以通过创建时 `metadata["host-mount"]` 重挂到不同 Task 的 `/workspace`，回收清理临时挂载点。托管卷支持先创建再挂，原始节点目录不支持该热挂接口。原目录重挂须确认旧写入者退出，SDK 删除返回值无法覆盖所有故障。若只允许 SDK 且需自动续用，评估互不共享写入的工作副本和已保存版本。这里记录技术证据，选择仍见[平台和 Cube 怎样看到同一份工作文件](08-workspace-visibility.md)。

已核对固定源码、SDK 模拟请求、现有平台测试和本地文件语义，未运行真实 KVM。
