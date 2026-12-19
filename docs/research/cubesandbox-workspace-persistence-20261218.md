# Task 换了沙盒，同一对话怎样接着用文件

2026-12-18 · OrchMesh `475e08f` · [CubeSandbox v0.9.0](https://github.com/TencentCloud/CubeSandbox/tree/2e20c5e33cfc72febb80987eec03efe5af328c34) · 设计建议，未切换执行链路

**让主对话拥有工作目录，Task 按需拥有一台 Cube。** 首版沿用[单执行节点](../architecture/agent-platform-v1.md#L9-L13)，优先验证 Cube 原生 `host-mount`。平台在 Cubelet 所在节点预建目录，每次创建实例都把选定的目录映射到 `/workspace`。A 写的文件直接留在节点，回收 A 后，B 在原路径接着改。无需常驻沙盒、逐工具上传下载、恢复整机快照或新增文件服务。

**需要单独解决写权限交接。** 原目录可重挂和旧实例已停写是两个条件。SDK 能表达挂载，当前没有足以在所有故障下证明旧实例已停写的返回值。直接复用目录的上线条件是能取得可靠的停写证据。若必须只调 SDK 且不能阻塞后续任务，优先验证下文的独立工作副本和已保存版本。不能把缺少证据的路径默认判为可用。

## 用两次请求看文件归属

```mermaid
flowchart LR
  A["主任务 A 的 Cube"] -->|"① 写 plot.py 和 chart.png"| W[("对话工作目录")]
  W -->|"② A 交还写权后重挂"| B["主任务 B 的新 Cube"]
  W -->|"交付时校验并复制"| R[("独立成果 A、B")]
  S[("绑定的 Skill 版本")] -.->|"只读"| A
  S -.->|"只读"| B
  C["并行子任务的 Cube"] --> X[("独立工作目录")]
```

A 交付月度图后结束。用户下一条要求改成季度图，B 从 DSH Session 得知之前的讨论，从工作目录读到原始表格副本和脚本。B 可以覆盖 `chart.png`，用户下载的月度图仍是 A 的归档。用户只是在回答 A 的提问时继续同一个 Task，不触发目录交接。

| 内容 | 节点上的归属与映射 | 新 Task 看见什么 |
| --- | --- | --- |
| 主任务的脚本、草稿、中间表和依赖 | 沿用 `.data/workspaces/<owner>/<sha256(conversation_id)>/work`，单独读写挂到 `/workspace` | 同账号同一主对话复用。其他对话和历史分支重新分配，按授权继承正式文件 |
| 并行委派 | 沿用 `.data/tasks/<task_id>/work`，独立读写挂到各自的 `/workspace` | 重连同一子任务能继续。父任务通过授权成果获取结果，不能看到子任务整棵目录 |
| 输入 | 原件在归档区，授权后增量放到 `/workspace/inputs/<artifact_id>/<name>` | 同一 ID 不覆盖已编辑副本。新附件用新 ID。工作区已有副本按对话数据管理 |
| Skill | 当前 Task 绑定版本的快照单独只读挂到 `/skills` | 按本次授权重建。单独查阅说明和参考资料走平台，无需分配 Cube |
| 交付成果 | `present` 经平台校验，保存到 `.data/tasks/<task_id>/artifacts/<artifact_id>/`，不挂进 VM | 按成果 ID 和 owner 下载，旧链接不随工作区改动 |
| 临时状态和平台记录 | `/tmp`、系统安装、进程随实例释放。DSH Session、DBOS、密钥和平台数据库留在外面 | 续用已保存的工作文件。DSH 和 DBOS 分别恢复会话及工作流 |

沿用[当前目录约定](../development/task-workspace-lifecycle.md#L5-L28)和[工作区隔离测试](../../apps/server/tests/test_task_workspace.py#L40-L160)。保留 `.venv`、`node_modules` 的文件不保证跨镜像可运行。先固定工作路径、解释器路径、模板、CPU 架构和普通用户 UID/GID。模板变化后校验并按锁文件重建不兼容依赖，保留源码。用户脚本和依赖均视为不可信，平台绝不在宿主机执行它们。

## 选择挂载方式

| 候选 | 文件怎样续用 | 判断 |
| --- | --- | --- |
| 节点本地目录 + `host-mount` | A、B 顺序挂同一目录。数据独立于 Cube 根盘 | 首选验证。与现有部署和数据路径最接近，支持本地文件语义。需要节点固定和停写证明 |
| SDK 托管 Volume | 平台持久保存卷 ID，每次挂同一个卷，任务结束只删 VM | 多节点时再评估 JuiceFS 或既有 NFS。卷支持共享，不自带独占写权。S3/COS 对改名、链接的限制会影响编辑和依赖 |
| 每次分配使用独立目录 | 从平台已确认版本生成副本，变更通过校验后发布下一版本 | 纯 SDK 无法保证旧目录停写时的备选。需要可信快照或安全复制、容量预算与提交协议 |
| 每次 SDK 下载再上传全目录 | 通过文件接口重建目录和依赖 | 不建议。大量小文件、链接、权限、删除和部分上传失败都要额外处理 |
| 暂停、克隆或恢复 VM 快照 | 复原客户机进程或根盘 | 不用于对话文件持久化。外部目录仍指向最新内容，克隆甚至可能共享写入 |

详见[托管卷四种驱动与写入语义](cube-volume-storage-evidence-20261218.md)、[Cube 卷共享及最后一次卸载](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docs/zh/guide/volume.md#L59-L78)和[外部挂载的快照与克隆用例](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/tests/e2e/sdk_compat/cases/host-mount/test_snapshot_clone_rollback.py#L4-L13)。持久目录可承受 VM 回收，不能代替备份。节点盘损坏需独立备份和恢复演练。多节点禁止在另一个节点按相同字符串新建空目录冒充恢复。

## 从 SDK 追到磁盘

1. **创建时声明。** [Node SDK](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/sandbox.ts#L514-L575) 和 [Python SDK](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/python/cubesandbox/sandbox.py#L437-L445) 都把 `metadata` 传给 CubeAPI。[CubeAPI](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L485-L519) 从普通标签中取出 `host-mount` 送入注解。另存不含个人数据的随机操作标记，以备对账。
2. **限定节点和路径。** [Python 的 distribution_scope](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/python/cubesandbox/sandbox.py#L331-L335) 可以限制到一个节点。[普通模板请求](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/util.go#L70-L88)传入[调度过滤器](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/selector/filter/template_locality.go#L41-L102)按 ID 或 IP 匹配。节点定位优先用受控 ID。带 host-mount 的实例在[疏散逻辑](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/evacuate.go#L376-L381)会被跳过。不要依赖跨节点自动迁移。
3. **准备映射。** CubeMaster [解析挂载数组](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/hostdir_mount.go#L89-L127)，[清理路径并校验前缀](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/hostdir_mount.go#L203-L215)。Cubelet [准备临时挂载点](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/storage/hostdir.go#L137-L179)，[递归绑定已有目录，按要求只读重挂](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/storage/hostdir.go#L87-L118)，再由[每个设备的 virtiofs 配置](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/plugins/cbri/cubeboxcbri/virtiofs.go#L65-L95)把目录交给来宾。节点的源目录必须预先存在，原有 [UID、组和权限位](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/docs/zh/guide/troubleshooting/host-mount-permissions.md#L47-L60)仍生效。
4. **写入和保存。** 上述设备配置使用 `VirtiofsCacheNone`。[virtiofsd 的 flush 复制并关闭文件描述符，fsync 才转交宿主文件同步](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/hypervisor/virtiofsd/src/passthrough/mod.rs#L2230-L2285)。不要把 `files.write` 返回、进程退出、数据库提交、文件可见和断电持久化混为一谈。重要整写建议在同目录写临时文件、核对目标版本、同步文件、原子替换、同步父目录，替换前失败保留旧文件，替换已发生但同步或回执失败时核对实际版本，不能假定旧内容仍在。命令自行写入的任意文件无法靠工具包装获得整组事务。
5. **回收。** [Cubelet 存储清理](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/storage/local.go#L1970-L1982)调用[卸载和空目录清理](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/storage/hostdir.go#L192-L274)。目标是每台沙盒的中转挂载目录。[上游真实绑定测试](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/storage/hostdir_cleanup_test.go#L125-L138)明确断言源文件仍存在。[另一用例](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/tests/e2e/sdk_compat/cases/host-mount/test_boundary.py#L302-L345)在写者仍活着时让另一台读到同一文件，既说明可见性也说明没有独占保护。这里是审阅上游用例，未在本机运行这两项测试。

### SDK 接入草图

建议 Python 平台持有管理权限，DSH Worker 通过受控工具接口请求任务实例。分开管理面配置和受限的数据访问配置，避免把管理密钥附在发往来宾的数据请求上。下例只展示服务端确定的挂载参数，省略绑定记录、访问令牌、网络细则和超时。只读 Skill 快照为空时省略该项。

```python
mounts = [{"hostPath": work_on_cubelet, "mountPath": "/workspace", "readOnly": False}]
if skills_on_cubelet:
    mounts.append({"hostPath": skills_on_cubelet, "mountPath": "/skills", "readOnly": True})

sandbox = Sandbox.create(
    template=approved_template,
    distribution_scope=[workspace_node_id],
    metadata={"om-op": operation_id, "host-mount": json.dumps(mounts)},
    allow_internet_access=False,
    network={"allow_public_traffic": False},
    config=private_control_config,
)
```

`hostPath` 按 **Cubelet 所在的挂载命名空间** 解析。[官方示例](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/examples/host-mount/README.md#L34-L61)默认批准 `/data/shared/`。若项目用 Docker 部署，给平台和 Cubelet 配置指向同一持久存储的固定根映射。容器内部路径不能直接透传。只允许专用的工作区根、委派目录根和 Skill 快照根，不能放行整个 `.data`。可将子任务 work 和 skills 叶目录迁到专用根，保留原 task ID、归档和会话位置。禁止将 `tasks/` 整棵树列入可挂范围。

平台从受信的 owner、对话和任务记录生成路径。挂载祖先和叶目录由平台控制，逐层禁止链接，拒绝不预期的子挂载。目录内容仍视为不可信。设置固定非 root 身份、最小读写权限、字节和文件数限制。禁止沿用[旧版根目录 0777](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sandbox.py#L70-L81)作为新方案的权限保证。只读挂载、非 root、模板默认启动行为、管理面隔离与网络限制必须单独验证。

## 交接规则和现有代码改动

### 保留现有分工，补一处必须拦住的路径

[Sandboxes.workspace](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sandbox.py#L51-L62) 已经按 owner 和对话计算主任务目录，委派则按 Task 计算。建议把这段确定目录的逻辑放到 [TaskWorkspaces](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/task_workspace.py#L19-L46)。Cube 客户端只接受平台构造好的挂载清单。DSH Worker 在调用工具前向平台要本 Task 的连接，DBOS 继续负责等待和恢复。无需另建调度器。

- [受理事务](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L255-L300)锁住对话，拒绝重复的活动主任务。它约束业务记录，无法撤销已经打开的文件句柄。
- [目前 prepare](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/task_workspace.py#L25-L48)会重试上一轮清理，但没有使用 `reclaim()` 的返回值。[旧 Docker 按工作区标签排查占用并核对绑定源](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sandbox.py#L94-L139)另有一层保护。移除 Docker 时必须把写权检查移到平台。重试后重读持久状态，确认确实释放再授权。不能仅根据布尔值判断，因为已清理和清理失败都可能返回 False。
- [现有 publish](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L90-L132)记录 DSH 会话范围与成果，[reclaim](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/task_workspace.py#L46-L106)校验成果、释放环境并记下清理时间。继续区分任务已完成、文件已保存、写权已释放、资源已清理。资源回收失败不能反向把已交付结果改成失败。
- [旧入口](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/engine.py#L678-L741)因存在 Skill 就预建环境。目标是 `read`、`glob`、`grep`、`write`、`edit` 首次触及工作区或 `run_command` 首次执行时才建。允许只查阅绑定版本 Skill，不给未获授权的任务工作区或命令权限。

[导入](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sandbox.py#L183-L209)和[成果及草稿导出](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/src/orchmesh/platform/sandbox.py#L244-L286)目前依赖 `docker exec`。本地直挂时，平台可在独占准备和受控归档阶段，对选定的叶目录调用现有的文件操作函数，沿用受限身份、目录句柄、大小和时间限制。还需验证导入的文件归受限用户可编辑，以及归档时能读取其创建的文件。不要在宿主机调用目录里的解释器、脚本或依赖。模型的五个文件工具始终操作 VM 内的工作区。平台只查绑定 Skill 时单独读取版本库。

### 每次挂载都要有明确的持有者

建议在 PostgreSQL 存一条当前工作区绑定，并在 Task 保留实例操作记录。主任务按 `owner + conversation` 唯一，子任务按 `owner + task` 唯一。记录节点 ID、受控存储标识、持有 Task、绑定代次、创建操作号、完整 Cube ID、预期挂载清单摘要和交接状态。凭据只在可信端单独保护。行锁只包住短事务，等待外部请求时不持有数据库事务。

1. **预留。** 首个工作区工具先检查当前授权。锁定绑定并检查上个持有者，原 Task 重连同一实例，新 Task 只有在可用时才登记新代次和操作号。并发首次调用共用一个分配结果。先持久登记再发创建请求。
2. **准备。** 确认是预期节点和磁盘，目录非空与否不能证明身份。新工作区才允许初始化，已登记目录丢失必须停下恢复。独占期间导入授权输入，沿用[按目录句柄访问、同 ID 不覆盖](../../apps/server/src/orchmesh/workspace_access.py#L16-L117)的语义。检查旧文件权限，日常不递归改属主。准备独立的只读 Skill 快照。
3. **绑定。** 固定可信模板，禁止开机自动运行工作区内容。创建后按操作号、完整 ID、模板和挂载清单检查，再按代次条件更新绑定。用一次性随机标记从节点写入、由 VM 读回，核对后移除，检查普通用户读写与 Skill 只读。该探针只排查误挂，[公开详情没有 hostPath](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L1823-L1841)，不能靠它证明所有权或排除另一个写者。真实的访问控制必须发生在创建前。
4. **使用。** 同 Task 复用。工作区写操作和运行命令串行，交付等到文件写完。等待用户、Worker 切段或进程重启不代表任务终止。按原绑定核验后再继续，历史工具结果未知时禁止自动重复执行。
5. **收尾。** 停止接收新写入，等待在途操作结束并检查重要输出。通过[受控读取](../../apps/server/src/orchmesh/workspace_access.py#L16-L60)拒绝路径越界、链接、特殊文件和超限内容。[独立归档](../../apps/server/src/orchmesh/platform/artifacts.py#L21-L59)后校验长度、摘要和归档同步，保留 Session 封存与成果登记的事务边界。脚本可能留下派生进程，不能仅凭命令返回认定目录静止。无法稳定读取的结果不发布。
6. **交还。** 请求销毁并分别核实旧写入者已退出、待写数据已处理。核实失败保持原绑定，禁止自动让下一个 Task 挂上它。按当前 Task 和代次条件释放，迟到回调不能释放 B 的写权。确认后只清理 A 的临时材料。下个 Task 首次使用时再重新挂载。清理未完成由已有 DBOS 流程与启动对账处理，不新增恢复队列。

### 纯 SDK 的两个缺口

**创建回执丢失。** 原始 `host-mount` 在创建时生效。[attachVolume](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/sandbox.ts#L1029-L1059)只能提交卷 ID，[Master 通过插件驱动处理](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/volume_hotplug.go#L149-L208)。不能先建空 VM，再用该接口传任意本地路径。对原目录直挂，要在创建前就保留独占权。请求超时后冻结该次分配，按原操作号对账。没有可信结论时禁止重发、复用路径或把新的私密材料写入它。要求先确认实例再授予任何用户数据时，应选托管卷热挂载或独立的空工作副本，原目录直挂达不到该要求。

**删除回执不代表停写证明。** [SDK kill](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/sandbox.ts#L1110-L1118)只检查响应。[CubeAPI 请求同步删除](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeAPI/src/services/sandboxes.rs#L619-L639)，正常情况下 [Cubelet 等待运行进程消失](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/services/cubebox/destroy.go#L251-L270)并[按进程身份校验](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/Cubelet/services/cubebox/destroy_shim_wait.go#L548-L590)。但 [Master 在节点不可识别的分支](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/sandbox_remove.go#L219-L280)可以跳过运行实例销毁并清路由。连[删除事件](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/CubeMaster/pkg/service/sandbox/sandbox_remove.go#L131-L144)也依赖同一次调用的成功。204、404、列表为空、租约到期、数据库代次增加和文件暂时不变都不足以单独放行。

| 遇到的情况 | 直挂同一份目录时的处理 |
| --- | --- |
| 已有可信节点证据证明旧实例、写入进程及在途写入均已结束，且没有迟到分配 | 释放绑定，B 可操作同一目录。可信节点回执属于额外集成，当前公开 SDK 未提供此证明 |
| 平台或 DBOS 重启 | 先查持久绑定，核对实例及执行进度，禁止仅凭 Worker 不在就新建 |
| 主动停止、断连、磁盘写满、节点不可达或身份不明 | 保留占用和诊断，显示等待核实。已归档的 A 仍可下载，禁止 B 写入同一目录。盘满先处理容量和未完成写入 |
| 任务失败但写入已确定结束 | 工作文件可能含失败现场，保留以便修复。不会自动回滚到上次成功版本 |

### 如果只允许 SDK，还要让 B 能自动继续

把对话持有的内容升级为**已经确认保存的版本**。A 和 B 的可写目录永不相同。平台保管永不作为可写挂载的版本 V0。A 在独立位置处理，成功保存时将稳定的文件集做成独立只读版本 V1，校验并持久化后，用数据库条件更新把当前版本从 V0 指到 V1。B 从 V1 建自己的工作副本，路径仍是 `/workspace`。旧实例即使迟到写入，也只能改 A 的废弃副本，旧代次无法发布新版本。

- 独立目录必须有独立文件身份。支持写时复制的文件系统可验证快照或 reflink，普通目录可验证受控复制。禁止以硬链接、改目录名或只改数据库标记冒充隔离。版本覆盖整棵必要目录，包含删除、重命名、权限和受限链接，不跟随链接读到根外。
- 发布需要稳定的文件集和明确的保存点。复制正在变化的目录不能保证多文件一致。使用可信存储快照并校验应用已完成写入，或只发布已确认完成的受控文件集。缺少证据时保持 V0，用户可见的保存进度也停在 V0，保留 A 供核查。不得把部分修改标成完整版本。
- 旧实例不能接触 V1 或 B 的目录才可恢复文件操作。旧操作的外部副作用、凭据回收和用户要求停止仍需单独核实。若产品要求旧 VM 完全退出才允许任何后续执行，继续阻塞。
- 独立副本和版本发布属于平台存储工作，需要评估是否超出“少量工具适配”的预算。首轮无需同时实现两套后端。先验证直接重挂及交还证据，再决定是否接受版本复制成本。

## 迁移与验收顺序

旧数据保留原位。先用隔离样本验证，再停发旧执行任务，等旧容器和会话写入者退出。核对 owner、对话摘要、节点、权限和旧目录清单，备份工作文件与独立成果。试点从副本开始，切换后同一目录只允许一种执行后端持有。异常时冻结写入、保留待核查目录，恢复到已核实的记录，禁止静默回退 Docker 执行 Agent 代码。

| 真实 KVM 验收项 | 必须观察到的结果 |
| --- | --- |
| 只读 Skill、首次读工作文件、同 Task 并发首次调用 | 分别创建 0 台、1 台、共用 1 台。六工具读写同一个目录 |
| A 写授权输入副本、脚本、子目录、依赖和图 A，结束后销毁，B 改图 | 两个 Cube ID 不同。B 看到原相对路径、文件摘要、执行位、链接和已改输入。实际运行 Python 虚拟环境与 Node 包。A、B 各自的归档均能下载 |
| 两个并行子任务、另一账号、新对话、历史分支 | 同名文件不互相可见。只能按授权取得归档件，Skill 写入失败 |
| 创建回执丢失、Worker 被替换、数据库重启、旧回调迟到 | 不重复创建或放行第二个写者，旧回调无法释放新绑定 |
| 有未退出的写者时模拟节点失联、删除成功却缺退出证据 | 原目录不可重挂。若试验独立副本，旧写入不能改变已保存版本和 B 的内容 |
| 节点目录丢失、权限错、写满、同步错误、导出途中失败 | 不初始化空目录冒充旧工作区，不覆盖原成果，不发布半成品 |

**先做最小验证。** 在隔离节点创建一个测试目录，两次 `create` 传相同工作目录、不同操作号和不同 Skill 快照。A 以普通用户写入随机内容、关闭并同步，将 SHA-256 记在 VM 外。记录 A 的完整 ID。受控试验中从节点独立核实 A 的运行进程和挂载已释放，核对源目录仍存在，再创建 B。B 在同路径验证摘要、修改并交付，核对 A 的归档不变。另一次注入“收到删除成功但节点证据缺失”，预期直接重挂被拒绝。节点侧核实只作验收对照，不能把它算进纯 SDK 能力。

### 本轮验证范围

- 通过 GitHub 树对象复核固定提交，SDK、CubeAPI、Master、Cubelet、virtiofsd 和示例选取的 353 个文件与本地提取内容一致。
- [现有工作区](../../apps/server/tests/test_task_workspace.py)、[执行续接](../../apps/server/tests/test_execution_continuity.py)和[会话](https://github.com/ABClize/OrchMesh/blob/79919a2/apps/server/tests/test_native_sessions.py)共 56 个确定性测试通过。另用临时测试让 `release` 持续失败，证实 `prepare` 正常返回、清理时间为空、下一 Task 仍解析出同一目录。没有启动真正的第二个写者。
- 固定源码的 Python SDK 采用模拟 HTTP 的 24 个选中测试通过。另用请求替身运行本文 Python 片段，验证有无 Skill 两种清单。Node SDK 0.9.0 使用禁止联网的 MockAgent 走两轮 create、getInfo、kill，确认相同工作目录、不同只读 Skill 和指定节点选项被发出。Node 的 `distributionScope` 需要[受控 extra](https://github.com/TencentCloud/CubeSandbox/blob/2e20c5e33cfc72febb80987eec03efe5af328c34/sdk/node/src/sandbox.ts#L568-L575)，不要接受模型透传参数。
- 本地临时目录实验复用了 OrchMesh 的 `stage_input` 和 `read_file`。重复导入保住已改副本。旧文件描述符写入改变了同一文件和硬链接，独立归档和不同文件身份的副本不变。这个实验验证文件共享语义，未经过 virtiofs。
- 未部署 Cube 控制面、未运行真实 VM、故障演练或真实模型。未验证延迟、吞吐、断电耐久性和自动接管。以上测试不能替代真实的 A 销毁后 B 重挂。
