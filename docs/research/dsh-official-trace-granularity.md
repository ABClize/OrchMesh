# Official DSH Web trace granularity

Researched 2026-11-02 using only official `deepseek-ai/deepseek-harness` source and documentation fetched through GitHub API. No application/model runs or dependency installs.

**Conclusion:** the official Web conversation browser is **Session-based**. Its Trajectory is a view of the selected Session, with Turn → Message/Step groups and individual records inside. The inspected UI does **not** establish “one top-level trace entry per agent-loop iteration.” Separate task panels represent other objects.

## Exact versions

- Official HEAD at lookup: [`ce7073d51254c26cd63b22a60835b8f948deb447`](https://github.com/deepseek-ai/deepseek-harness/commit/ce7073d51254c26cd63b22a60835b8f948deb447), committed 2026-10-29 16:13:15 UTC.
- Release [`dsh-v0.2.1-rc.3`](https://github.com/deepseek-ai/deepseek-harness/releases/tag/dsh-v0.2.1-rc.3): [`1f81c047fc48fa190a683e469daa699857e9afe8`](https://github.com/deepseek-ai/deepseek-harness/commit/1f81c047fc48fa190a683e469daa699857e9afe8), committed 2026-10-23 03:29:36 UTC. All links below pin these commits.

## Observed facts

**Sidebar and drill-down.** The list API returns Session summaries keyed by `sessionId`; live-Agent availability and running state are attributes of that summary. The browser groups Sessions by Workspace, and clicking a Session row opens `node.id`. Thus an entry represents a Session passing the visibility filters, not a particular Step or a freshly constructed driver. This is actual list/query/rendering evidence, independent of the agent-loop README. [API L117–139][api-head], [Workspace grouping L320–342][workspace-head], [row activation L655–675][row-head].

**Trajectory and Inspector.** Trajectory registers in `conversation.view` and resolves its data using the selected `SessionId`; its layout explicitly builds Turn → Message/Step groups. Timeline spans derive from cells, with three lanes selected by record kind: they are not an Agent roster or a count of loop instances. Selecting a record opens a local detail inspector. The separate developer Session Inspector is also bound to the current Session; its raw log nests `turn/start`–`turn/end` and `step/start`–`step/end`. [Trajectory binding L80–95][trajectory-head], [layout L170–232][layout-head], [timeline L51–108][timeline-head], [record inspection L28–40][trajectory-doc], [Inspector L27–35][inspector-doc].

**Terminology.** Session is the durable interaction log. Agent is the live object driving that Session. Turn is a numbered work boundary and can end without entering a Step. Step is documented as one model call plus its requested tool executions. A timeline span is a presentation record inside this hierarchy; it is not interchangeable with Session, Agent, or task. [Session/Turn/Step L5–47][session-doc], [Agent L191–201][agent-source].

**Subagents.** Child entries carry their own `SessionId`. Ordinary sidebar filtering explicitly excludes `origin === 'subagent'`; children are discovered through the parent-header catalog, whose navigation opens the addressed child Session, optionally alongside the parent. This differs from treating every child loop or nested tool/subtool as a root sidebar entry. [filter L223–236][subagent-filter], [child identity L9–19][child-source], [navigation L60–92][child-nav].

**Distinct task panels.** Background Jobs has one row per visible job, scoped through a Session roster, with expandable output. Automation tasks lists schedule IDs and opens Rules/Records; those records acknowledge inbox delivery, not model-execution success. The experimental Team panel reads the Lead Session's `agentTeam` projection and maps task cards by task ID. These panels do not redefine Trajectory's Session grouping. [Jobs L28–48][jobs-doc], [Automation L30–42][schedule-doc], [Team source L193–194][team-source], [task cards L339–346][team-cards].

## rc.3 comparison and design implication

The grouping conclusion holds at rc.3: [Session list L112–134][api-rc3], [row activation L585–600][row-rc3], [Trajectory binding L79–94][trajectory-rc3], [Turn/Step layout L169–231][layout-rc3], and [child filtering L232–245][filter-rc3]. `timeline.ts` and the Inspector's [raw-log grouping implementation L18–40][inspector-groups] are byte-identical across the two pins. HEAD refines input placement within Steps and adds live raw tool-result inspection; Automation controls also evolved. These are not evidence of a switch to an agent-loop index. rc.3 already distinguishes [Automation delivery history from execution results, L95–98][schedule-rc3].

## OrchMesh 对照核验与建议

以下为本次修改前 `e939328` 的基线诊断。2026-11-02 的实现已改为 Conversation → 持久主 Session、Task → 原生日志区间；详见[原生会话接线](../architecture/agent-platform-v1.md#原生会话接线2026-11-02)。旧分散日志只读保留，不宣称能无损合并。

以下是本轮对本地源码的独立核验，不属于官方产品事实：

- `apps/server/src/orchmesh/platform/engine.py:327–345` 为获准执行的请求创建 Task，保存 `conversation_id`、`root_id`、`parent_id`；委派任务继承根任务编号。
- `apps/runtime/task-worker.mjs:208–220` 以 `config.task` 作为 DSH `sessionId`；恢复时使用相同的 `resumeSessionId`。因此当前映射是 **平台 Task → DSH Session**，一段平台 Conversation 可以包含多个 DSH Sessions。
- `apps/web/src/features/observation/fullTraceModel.ts:27–54` 的智能体行由一次调用 `call.id` 生成，展开后读取其执行记录。现有顶层行不是每个 `step/start` 一行；同一 Task 的恢复也不会凭此变成新的调用。

**设计建议，属于推论：** 面向查找和整理历史，以平台对话作为入口；展开一次用户请求对应的根任务执行，再查看主/子智能体调用及各自 Turn、Step、工具记录。管理员排错仍可保留按执行记录检索的视图。现有 `conversation_id` 和 `root_id` 可提供归类关系，不需要为了展示分组把多次执行的日志混为一个记录，也不据此调整执行所有权。

这保留了两个不同维度：对话负责用户历史的归类，独立 Task/Session 负责执行状态、恢复和审计。官方 UI 的 Session 分组可以作为参考，但不能直接据此声称 OrchMesh 的 Conversation 与 DSH Session 一对一。

**Limits:** source inspection only; no browser/runtime acceptance. Filters, plugin composition, and loaded-history windows affect visibility. The official-source inspection covers the conversation browser, Trajectory/Inspector, and the distinct task panels above; it does not claim the absence of every other experimental UI. Local mapping was checked in the separate section above. No product code was changed for this research.

[api-head]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/api/session-controller/src/list.ts#L117-L139
[workspace-head]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/client/ui-workspace/src/client/tree.ts#L320-L342
[row-head]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/client/ui-workspace/src/client/rows/Rows.tsx#L655-L675
[trajectory-head]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/client/ui-trajectory/src/client/index.ts#L80-L95
[layout-head]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/client/ui-trajectory/src/client/layout.ts#L170-L232
[timeline-head]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/client/ui-trajectory/src/client/timeline.ts#L51-L108
[trajectory-doc]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/client/ui-trajectory/README.md#L28-L40
[inspector-doc]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/experimental/session-inspector/README.md#L27-L35
[inspector-groups]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/experimental/session-inspector/src/client/views/session-log/groups.ts#L18-L40
[session-doc]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/docs/subsystems/session.md#L5-L47
[agent-source]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/core/agent/src/runtime-types.ts#L191-L201
[subagent-filter]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/client/ui-workspace/src/client/tree.ts#L223-L236
[child-source]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/subagent/subagent/src/projection-types.ts#L9-L19
[child-nav]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/client/ui-subagent/src/client/index.ts#L60-L92
[jobs-doc]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/client/ui-jobs/README.md#L28-L48
[schedule-doc]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/client/ui-schedule/README.md#L30-L42
[team-source]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/experimental/client-ui-agent-team/src/client/TeamAction.tsx#L193-L194
[team-cards]: https://github.com/deepseek-ai/deepseek-harness/blob/ce7073d51254c26cd63b22a60835b8f948deb447/packages/experimental/client-ui-agent-team/src/client/TeamAction.tsx#L339-L346
[api-rc3]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/api/session-controller/src/list.ts#L112-L134
[row-rc3]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/client/ui-workspace/src/client/rows/Rows.tsx#L585-L600
[trajectory-rc3]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/client/ui-trajectory/src/client/index.ts#L79-L94
[layout-rc3]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/client/ui-trajectory/src/client/layout.ts#L169-L231
[filter-rc3]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/client/ui-workspace/src/client/tree.ts#L232-L245
[schedule-rc3]: https://github.com/deepseek-ai/deepseek-harness/blob/1f81c047fc48fa190a683e469daa699857e9afe8/packages/client/ui-schedule/README.md#L95-L98
