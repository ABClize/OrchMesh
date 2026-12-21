# 运行时精简实验与复现

2026-12-21 · [设计结论](runtime-architecture-20261221.md) · [运行脚本](../../.scratch/task-data-model/runtime_run.sh)

以 `b1f4b5f2c13c865261e9ebaed457e81fde42eecf` 导出隔离副本。[依赖](../../apps/server/pyproject.toml#L10-L25)为 [Pydantic AI 2.83.0、Harness 0.83.0](https://github.com/pydantic/pydantic-ai/tree/673c8b24bda051be5b0c27bf9dbbdcfb6d20b6c7) 和 [DBOS 3.9.0](https://github.com/dbos-inc/dbos-transact-py/tree/685f5122431859a7440c8b77645224522d55deb8)。服务实验使用本地 FastAPI、实际 DBOS、临时 PostgreSQL 16.10、合成账号和本机脚本模型。工作区另用真实 Linux/KVM 与 BoxLite。未连接现有应用数据库、真实模型或外部用户的 MCP 服务。

## 同一进程第二次启动会发生什么

[启动探针](../../.scratch/task-data-model/runtime_lifespan.py)在同一事件循环里依次执行四件事。

1. 启动应用 A，提交 `BEFORE`，等待成功。
2. 使用另一个临时数据目录构造应用 B，尝试在 A 仍运行时启动。两个实例都连接同一个测试数据库。预期拒绝 B。
3. 回到 A 提交 `AFTER`，要求仍可完成。
4. 正常关闭 A，再启动新实例提交 `REBOUND`，检查三次请求顺序。

两版都拒绝了 B。**原版第三步在 15 秒内未完成，实验版四步全部完成。** 原版退出时还出现线程池已关闭的异常。沿调用链能解释这个现象。

- [lifespan](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/main.py#L123-L138) 依赖数据目录文件锁。不同目录不会互斥。它在启动前已经进入无条件关闭管理器的 `finally`。
- [bind](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/runtime.py) 此时才发现另一服务已经启动。B 失败后仍执行[全局 DBOS.destroy 和 bind(None)](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/durable.py#L293-L331)，影响 A。
- 实验版在进入业务初始化和清理区间前非阻塞取得进程锁。取不到就退出，原实例继续工作。取得后才允许本实例执行关闭，退出时释放进程锁。全量重新注册时显式销毁旧注册表。

这是同进程、多应用、不同目录的复现条件。未观察到普通单实例运行会自行触发。文件锁仍需保留。进程锁无法为另一台机器上的工作者提供所有权证明。

## 每轮重放需要写多少数据

[探针](../../.scratch/task-data-model/runtime_service.py)让一个 Task 连续暂停七次。第一批两个问题，先答一个。确认只出现一次模型请求，终止 API 进程，再强制停止并重启临时 PostgreSQL。重新启动服务，只剩另一个问题。重复同一答案返回 200，冲突修改返回 409。随后每批一个问题，最后交出文本。再从同一对话发起新任务，核对继承的八个答案及仅有的两条用户输入。

| 副本，逐项累加 | `read_turn` 输出合计 | `DBOS.getResult` 输出合计 | 两列合计 | 带 `state` 的待办数 | 8 条待办的 payload 文本字节 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 原版 `base` | 164,960 | 215,264 | 380,224 | 8 | 2,392 |
| [显式依赖、精简等待](../../.scratch/task-data-model/runtime-lean.diff) `lean` | 165,132 | 214,480 | 379,612 | 0 | 1,456 |
| [压缩轮次返回值](../../.scratch/task-data-model/runtime-packed.diff) `packed` | 165,052 | 44,184 | 209,236 | 0 | 1,456 |
| [重建内置工具](../../.scratch/task-data-model/runtime-compact.diff) `compact` | 82,200 | 44,248 | 126,448 | 0 | 1,456 |

四组全通过。第一次任务完成后、第二次任务入队前，从 `dbos.operation_outputs` 读取这两类函数各八条记录，按 `sum(octet_length(output))` 统计字节数。待办单独按 `payload::text` 计数。四组九次请求中 `tools` 数组排序键后序列化得到同一摘要 `3eda0a50…d28c5`。复现脚本对比完整摘要，确保这一场景下发送的工具说明和顺序相同。不同运行的时间戳、编号和压缩长度会带来小幅波动。

**从 380,224 到 126,448 字节，减少 66.7%。** 只计算两类步骤的序列化输出。工作流状态、其他步骤、消息、文件、索引、数据库压缩和 WAL 都不在这两列。没有测量请求延迟、模型成本或全库磁盘节省。工具声明相同也不能证明所有任务都有相同授权。本地工具迁移是另一组实验。

### 每组实际改动

- `lean` 把 Agent 与 DBOS 事务在启动时注册。模型、工具、流式预览经 `RunDeps` 取本机服务，禁止序列化该对象。仍用平台原有的工具注册与回执。模型别名固定，保留原路由复核。用会话中的待答请求恢复，检查答案编号集合，拒绝未接入的审批。去掉普通待办的跨轮 `state`，把 `join` 改成显式字段。直接调用 DBOS 批量取消，保留 `drained` 轮询。
- `packed` 复用[现有 ConversationTypeAdapter 与 zlib](../../apps/server/src/orchmesh/platform/history.py#L69-L88)。子工作流只返回本任务窗口的压缩字节，父工作流在失败处理范围内解包。仍保留本任务前几轮消息供恢复后重建预览，交给正式历史时只写增量。仅压缩不会消除长任务反复传递历史前缀的增长。
- `compact` 只保存八项内置能力选择和本轮外部工具描述。恢复后由同一执行版本的纯函数重建本地声明。这个实验复用当前字典生成器，便于做等价对照。正式版本可直接选择类型函数，避免先生成再解析。只有固定的执行代码能可靠重建。不能用最新发布的能力名单或重新访问 MCP 代替旧的工具定义。

第一步删了多份状态，节省的字节很少，主要收益是消除不一致的来源。第二步省的是会话返回值，第三步省的是相同的本地工具声明。后两步可独立取舍。若要求跨执行版本恢复，须先证明新旧步骤序列、工具参数和序列化对象兼容。此处四组分别使用新库。

## 文件会不会因删除待办状态丢失

[BoxLite 针对性场景](../../.scratch/task-data-model/runtime_workspace.py)把 `saved-route` 写进 `route.txt`，随后提问。检查第一台虚拟机已退出并移除，工作区存在 checkpoint，问题里没有 `state`。终止 API，强制停止并重启 PostgreSQL。用户答复后让助手只输出文字，严禁再通过工具重建文件。

实测该 Task 只有最初一条 VM 绑定。结论里的 checkpoint 仍指向已封存的文件。再开同一对话的下一项 Task，另一台 VM 读出了相同内容。全程模型动作依次是 `save → city → TEXT_ONLY → readback → FOUND`。

依据是 [release](../../apps/server/src/orchmesh/platform/sandboxes.py#L262-L287) 在没有新 VM 时也会返回最近已释放绑定的结果。历史头由每轮 [history.save](../../apps/server/src/orchmesh/platform/history.py#L90-L99) 返回。普通待办里无需为每个问题复制这两个值。仍要保留以下区别。

- 因未完成的直属子任务进入 `join` 时，[候选结论](https://github.com/ABClize/OrchMesh/blob/b1f4b5f2c13c865261e9ebaed457e81fde42eecf/apps/server/src/orchmesh/platform/lifecycle.py#L134-L163)随待办保存，之后直接结算。删除这份结论会丢失交付内容。
- 失败、取消和超时按现有规则回退到任务起点，工作区保存失败不能冒充成功。本轮没有修改这些语义。
- 原来跨轮合并字典可能把上一份快照的 `skipped_files` 留给下一份。实验版只报告最新绑定的跳过项。若产品希望汇总历次跳过项，应保留逐次证据并显式汇总。多次更换快照后警告的展示尚未单独验收。

## 验证范围

| 范围 | 结果 | 能说明什么 |
| --- | --- | --- |
| 隔离版 `lean` 与 `compact` 的后端测试 | 各 305 通过，1 条 FastAPI 遥测依赖弃用警告 | 适配了三个测试文件，保留原断言，增加缺答和错号检查。第一次归档缺前端构建产物导致首页检查 404，复制本机已构建的 `apps/web/dist` 后完整重跑 |
| `compact` 的静态检查 | Ruff 检查、格式检查及项目规定的 `pyright src` 通过。六个新探针单独检查通过 | 额外把三个改动的后端测试文件交给 Pyright，显式指向各自副本的 src 和 tests。原版 79 处、实验版 78 处，涉及模拟上下文和可空对象等。测试文件超出项目类型检查范围 |
| `compact` 的七组服务验收 | 7 组脚本退出成功，21 条 PASS | MCP 动态调用、协作、历史大小、执行失败、数据库恢复、历史恢复和整体接管。包括 52 个任务、104 条消息，单名额四任务协作，两次应用与数据库重启，提交拒绝与过期请求 |
| `compact` 的工作区验收 | 专项 1 项和[原有脚本](../../scripts/acceptance/sandbox_recovery.py) 10 项通过 | 包括纯 Skill 查阅、退出证据、命令中断不重发、同一 VM 接管、文本和二进制恢复。依赖本机 KVM |
| [工具源码实验](runtime-architecture-tools-20261221.md) | 46 次显式工作流和一次 fork | 单独验证了两个类型函数、输入拒绝、故障重放和等待元数据。没有把所有工具替换进服务副本 |
| [Harness 实验](runtime-architecture-harness-20261221.md)与[DBOS 实验](runtime-architecture-dbos-20261221.md) | 临时 PG 实测别名并发、日志快照、事务回滚、进程终止、版本匹配、取消及退出信号 | 多进程提前结算是故意复现的反例。仅在独立探针中用事件替代轮询，不应由此宣称支持多机接管 |

未跑真实供应商模型、浏览器交互、生产部署、分布式沙盒、跨不兼容应用版本接管。没有用测试结果替代线上开关或验收。全部补丁只是研究材料，不能直接用于运行中的数据库。

## 复现

从项目根目录使用已按锁文件安装的 `apps/server/.venv`。运行器导出固定提交到临时目录，按顺序应用补丁，最后清除副本。保留当前目录下的研究脚本和此前的 `human_service.py`、`context_service.py`。PG 使用临时容器。只有 `vm` 构建本地 OCI 镜像并实际启动 BoxLite。`regression` 使用已有前端构建目录。

```bash
run=.scratch/task-data-model/runtime_run.sh
bash "$run" base lean packed compact
bash "$run" lifespan
bash "$run" tools harness dbos
bash "$run" regression acceptance
bash "$run" vm
```

要单独复现未修复的启动问题，运行 `bash .scratch/task-data-model/runtime_run.sh negative`。此模式有意保留原始异常，预期在 `AFTER` 请求处超时并以非零状态退出。
