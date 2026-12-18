# 长命令运行时，用户和 Agent 各需要看到什么

Type: grilling
Label: wayfinder:grilling
Status: open
Blocked by: 01, 02

## Question

生成一份报告耗时八分钟，前七分钟没有输出，最后返回大量日志和一个非零退出码。要让用户知道任务还在进行，让 Agent 能找出失败原因并修正，最少需要保存什么？

区分聊天文字增量、工具开始和结束、命令日志、可继续读取的长结果。用户不要求逐行日志，哪些结果仍需可回看，哪些允许截断？讨论等待、无输出、输出超限、失败和回执丢失怎么展示。旧的 `bash` 记录与新的 `run_command` 返回结果怎样都能辨认成功与失败？

两个 SDK 的普通命令都会先收齐输出。只在返回之后截断，无法限制收集过程的内存。若只返回限量日志摘要，原始内容留在有配额的临时目录，是否足够调试？用户希望保留哪些证据供任务结束后查看？

依据见[进度与结果展示](../../../docs/product/frontend-experience-design.md#L55-L62)、[现有失败识别](../../../apps/web/src/features/observation/traceModel.ts#L28-L43)、[长输出读取](../../../apps/runtime/task-output.mjs#L110-L151)和[命令输出实验](../../../docs/research/cubesandbox-sdk-vs-dsh-ssh-20261218.md#L88-L95)。

本题依赖[从读技能到交付文件，Agent 需要哪些执行工具](01-execution-scope.md)、[官方 SDK 能对实例身份、执行权限和停止结果给出哪些保证](02-sdk-evidence.md)。
