import type { components } from "@/lib/api-schema";
export type AgentGraph = components["schemas"]["AgentGraph"];
export type AgentNode = components["schemas"]["AgentNode"];
export type Call = components["schemas"]["TaskNode"];
export type TaskDetail = components["schemas"]["TaskDetail"];
export type EventPage = components["schemas"]["EventPage"];
export type HumanAction = TaskDetail["actions"][number];
export type HumanAnswer = components["schemas"]["ActionAnswer"]["answer"];
export type ObservedEvent = components["schemas"]["ObservedEvent"];
export function reviewLabel(step: components["schemas"]["WorkflowStep"]) {
  if (step.status === "waiting" && step.review_required) return "待人工复核";
  if (step.status === "succeeded" && step.review_required != null)
    return step.review_required ? "复核通过" : "本次免复核";
}
export const emptyGraph: AgentGraph = { nodes: [], edges: [], calls: [] };
export const isForeground = (call: Call) =>
  call.kind === "chat" || call.kind === "report";

export const taskLabel: Record<Call["kind"], string> = {
  chat: "最新请求",
  report: "后台回报",
  background: "后台任务",
  child: "协作任务",
};

export const isActive = (status: string) =>
  ["accepted", "running", "waiting", "cancelling"].includes(status);
export function activityLabel(activity: string) {
  return (
    (
      {
        accepted: "排队中",
        cancelling: "正在停止",
        running: "执行中",
        saving: "保存结果中",
        awaiting_capacity: "等待执行名额",
        executing: "执行中",
        waiting: "等待中",
        waiting_approval: "等待你的审批",
        waiting_user: "等待你的回答",
        waiting_review: "等待核实操作",
        waiting_dependency: "等待其他智能体",
        waiting_sandbox: "等待沙盒名额",
        resuming_or_transitioning: "准备继续执行",
        succeeded: "已完成",
        completed: "已完成", // MCP call
        failed: "失败",
        cancelled: "已停止",
        stopped: "已停止", // MCP call
        unknown: "结果未知",
        expired: "已超时",
      } as Record<string, string>
    )[activity] ?? "状态待更新"
  );
}
export function countsLabel(counts: Record<string, number>) {
  return Object.entries(counts)
    .filter(([, count]) => count > 0)
    .map(([status, count]) => `${count} ${activityLabel(status)}`)
    .join(" · ");
}
export function formatTime(value: string | number) {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "时间未知"
    : date.toLocaleString("zh-CN", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      });
}
function counts(calls: Call[], field: "status" | "activity") {
  return calls.reduce<Record<string, number>>((result, call) => {
    result[call[field]] = (result[call[field]] ?? 0) + 1;
    return result;
  }, {});
}
// Filter using server-provided identities: never reconstruct node IDs from names.
export function scopeGraph(
  graph: AgentGraph,
  rootId: string | null,
): AgentGraph {
  if (!rootId) return graph;
  const calls = graph.calls.filter((call) => call.root_id === rootId);
  const byId = new Map(calls.map((call) => [call.id, call]));
  const summarize = (ids: string[]) => {
    const items = ids.flatMap((id) => {
      const call = byId.get(id);
      return call ? [call] : [];
    });
    return {
      task_ids: items.map((c) => c.id),
      call_count: items.length,
      active_count: items.filter((c) => isActive(c.status)).length,
      status_counts: counts(items, "status"),
      items,
    };
  };
  const nodes = graph.nodes.flatMap((node) => {
    const { items, ...summary } = summarize(node.task_ids);
    return items.length
      ? [
          {
            ...node,
            ...summary,
            name: items.at(-1)!.name,
            version_ids: [
              ...new Set(
                items.flatMap((c) => (c.version_id ? [c.version_id] : [])),
              ),
            ],
            activity_counts: counts(items, "activity"),
          },
        ]
      : [];
  });
  // A background root keeps its launch edge in the conversation graph.
  // Its calling chat can be outside the selected root.
  const visible = new Set(nodes.map((node) => node.id));
  return {
    calls,
    mcp_calls: graph.mcp_calls?.filter((call) => byId.has(call.task_id)),
    nodes,
    edges: graph.edges.flatMap((edge) => {
      if (!visible.has(edge.source) || !visible.has(edge.target)) return [];
      const { items, ...summary } = summarize(edge.task_ids);
      return items.length ? [{ ...edge, ...summary }] : [];
    }),
  };
}
export function mergeHistory(
  previous: ObservedEvent[],
  page: EventPage,
  taskId: string,
) {
  const events = new Map(previous.map((event) => [event.seq, event]));
  for (const event of page.events)
    if (event.task_id === taskId) events.set(event.seq, event);
  return [...events.values()].sort((a, b) => a.seq - b.seq);
}
export function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

// Show only outstanding dependencies in a live wait.
export function pendingDependencies(
  task: Pick<TaskDetail, "activity" | "waiting_for">,
  calls: Call[],
) {
  if (task.activity !== "waiting_dependency") return [];
  const byId = new Map(calls.map((call) => [call.id, call]));
  return (task.waiting_for ?? []).filter((id) => {
    const call = byId.get(id);
    return !call || isActive(call.status);
  });
}
