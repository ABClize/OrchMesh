# DSH 官方 GUI 时间概览调研

调研日期：2026-11-04。范围：官方介绍页、GUI 图片、官网演示、官方组件说明与本项目的数据投影。没有启动官方应用或运行模型验收；本轮没有修改产品实现。

## 结论

用户记得的功能确实存在：官方 Trajectory 提供按 **Input / Model / Tools** 分成三条通道的时间概览。它不是把 Turn / Step 各画成一行。模型时间条可区分 TTFT 与 decoding；具体内容与指标通过记录 Inspector 查看。[官方 GUI 图片][gui-image]、[官网 Developer tools 演示][homepage]、[锁定版本组件说明][rc3-readme]

本项目可以沿用这一信息分工：甘特图保留请求和智能体分组，增加真实的模型时间信息及输入事件；Turn / Step 继续作为执行记录定位信息。下面的具体落地方式是 OrchMesh 建议，不是声称官方 GUI 已实现了我们的任务分组。

## 版本与证据边界

- 本项目 `apps/runtime/package.json` 锁定 `0.2.1-rc.3`，对应官方提交 `1f81c047fc48fa190a683e469daa699857e9afe8`。
- 本轮查询上游 HEAD 为 `8bd073392eef6f54e921a093b95076248eb08cbb`，提交时间 2026-11-03T07:27:29Z。[上游固定提交][head-commit]
- 官网当前演示与介绍页图片用于核对视觉结构；它们没有绑定到上述包版本，不能单凭图片判定版本行为。具体计时能力另行核对了 rc.3 文档及本机安装包类型。
- 官网演示注明不会运行命令；介绍页中的真实 GUI 图片也是既有截图。本轮没有对官方 GUI 做实际运行验收。

## 官方实际展示什么

| 位置 | 核实到的内容 | OrchMesh 参考方式 |
| --- | --- | --- |
| 时间概览 | Input / Model / Tools 三条通道；Model 时间条区分 TTFT 和 decoding | Input 用事件标记，Model 和 Tools 使用有依据的时间区间 |
| 记录列表 | 来源标签、用户与助手消息、工具、嵌套 Subtool、上下文压缩记录 | 不把所有记录都变成甘特图行 |
| Inspector | 内容、输入输出、token 用量、耗时、计时信息、图片与附件；工具有 Summary / Payload / Result / Schema / Timing | 点时间条或记录后查看详情，避免在图上堆字段 |
| 请求状态 | 生成中、等待输出、重试；恢复成功后仍可查看重试次数与最后错误 | 在模型条及详情中显示实际状态与重试信息 |
| 时间交互 | 时间范围筛选、缩放、平移、悬停精确时间，查看历史时暂停跟随尾部 | 图负责时间关系与并行性，内容留给详情 |

视觉依据：[官方 GUI 图片][gui-image]、[官网演示][homepage]。字段和时间交互依据：[rc.3 README 第 12、34、38、44、46、60、66 行][rc3-readme]、[当前版本说明][head-readme]。

官方介绍页说明，模型可见信息写入统一的追加日志，包括系统提示、推理、工具调用及结果、子智能体调度、上下文注入；Trajectory 支持按来源检查。它支持更丰富的记录查看，但不意味着每类日志都适合绘制耗时条。[官方介绍页][introduction]

## 模型时间的语义

rc.3 已保留模型流的开始时间、TTFT，以及结算后基于 token 时间戳计算的生成耗时。tokens/s 还要求存在实际记录的 usage；缺少数据时不能补算一个看似精确的数字。历史回复同样保留这些记录。[rc.3 计时说明][rc3-timing]

官方 TTFT 从 Step 的开始时间量到首个 token，可能包含较早重试尝试的输出。这是官方指标语义，不应擅自改成另一个定义。**Step 总耗时还可能包含工具执行，不能直接当成模型耗时。** 没有完整结束记录时，应显示开始标记或未结束状态，不伪造完成时间。[rc.3 计时与时间概览说明][rc3-timing]

## 本项目当前缺口

本轮静态核对结果：

1. 已安装的 `@deepseek-ai/dsh-session/lib/types/types.d.ts:331` 定义 `assistant/message` 的 `data.stream`，其中保存带时间戳的模型流；`assistant/attempt` 也有 `stream`。它不是 `message` 对象内部的字段。
2. `apps/server/src/orchmesh/platform/observation.py:182` 的公开字段白名单没有投影这两个事件的 `stream`。`assistant/message` 保留了 `usage`，但不足以还原模型计时；`assistant/attempt` 只保留 Turn / Step 定位字段。
3. `apps/web/src/features/observation/fullTraceModel.ts:54` 进一步把展开后的图表记录限制为 tool 和 llm/retry，因此模型流不会自动出现在当前甘特图中。

因此，目前的缺口主要在现有原生数据的投影和展示，不能归因为 DSH 不支持，也无需仅为获取这些指标先升级 DSH。实施时应从官方流语义导出所需的计时与用量元数据，保留既有授权和公私边界，不直接向公共接口放开整个原始流、提示词或供应商诊断信息。

## 建议的信息范围

- **Input**：有记录的输入及上下文变化使用事件标记；没有真实持续时间的事件不画耗时条。
- **Model**：真实模型生成区间，拆分 TTFT / decoding；点击查看 token 用量、速度、重试及相关请求和响应。指标缺失就标明未记录。
- **Tools**：调用到返回的区间，保留真实并行关系和嵌套调用；Skill 经工具加载时作为实际工具记录，不重复制造一个 Skill 耗时。
- **Turn / Step**：保留在执行记录及定位信息中，不增加甘特图行。
- **范围**：沿用现有甘特图与协作关系各自独立的“当前请求 / 全部请求”控制，不把模型历史输入等同于全部请求的执行时间。

上述建议尚未实现；本轮仅调研。原生数据和源码静态核对不等于本项目模型运行、接口授权和图表交互验收。

[homepage]: https://www.deepseek.com/en/harness/
[introduction]: https://www.deepseek.com/harness/zh/
[gui-image]: https://www.deepseek.com/harness/images/harness/trajectory-real-view.zh.png
[head-commit]: https://github.com/deepseek-ai/deepseek-harness/commit/8bd073392eef6f54e921a093b95076248eb08cbb
[head-readme]: https://github.com/deepseek-ai/deepseek-harness/blob/8bd073392eef6f54e921a093b95076248eb08cbb/packages/client/ui-trajectory/README.zh.md
[rc3-readme]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/client/ui-trajectory/README.md
[rc3-timing]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/client/ui-trajectory/README.md#L44-L46
