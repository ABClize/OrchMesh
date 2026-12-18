# 只用 CubeSandbox 官方 SDK 能否同时撤掉 SSH、DSH Helper 和 bwrap

Type: grilling
Label: wayfinder:grilling
Status: open
Blocked by: 04, 05, 06

## Question

将已确认的产品行为逐项对应到 DSH 原有能力、平台现有职责、Cube 官方 SDK 和模板配置。哪些可以直接满足，哪些只需少量平台适配，哪些缺少可靠保证，哪些需要实机证据？

单独回答三项能否删除，再判断能否一起删除。区分连接认证、文件与进程管理、命令权限限制各自的替代条件。若某环节需要自建机内常驻服务、绕过 SDK 的协议或恢复任一原组件，写清是哪项产品承诺导致，并列出最小让步和代价。给出判断、依据、仍未验证的条件和会推翻判断的证据。

参考[上轮保留原工具的评审](../../../docs/research/cubesandbox-sdk-vs-dsh-ssh-20261218.md#L49-L62)及[当前执行分工](../../../docs/architecture/task-execution-boundaries.md#L71-L81)。

本题依赖[长命令运行时，用户和 Agent 各需要看到什么](04-progress-and-diagnostics.md)、[停止、超时和断线后，什么时候允许继续写文件](05-stop-and-recovery.md)、[不用 bwrap 时，哪些权限必须由平台和虚拟机分别限制](06-isolation.md)。
