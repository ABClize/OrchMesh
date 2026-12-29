import type { AgentGraph, Call } from "./model";

// Synthetic acceptance data only; never admitted as platform tasks or history.
export function relationFixture(complex: boolean): AgentGraph {
  const definitions = [
    ["builtin:assistant", "OrchMesh"],
    ...(complex ? [["planner", "任务规划助手"]] : []),
    ["research", "资料检索助手"],
    ["analysis", "数据分析助手"],
    ["review", "结果复核助手"],
  ];
  const delegations = complex
    ? [
        ["builtin:assistant", "planner"],
        ["planner", "research"],
        ["planner", "analysis"],
        ["analysis", "review"],
        ["review", "research"],
        ["review", "analysis"],
        ["research", "research"],
      ]
    : [
        ["builtin:assistant", "research"],
        ["builtin:assistant", "analysis"],
        ["builtin:assistant", "review"],
      ];
  const names = new Map(definitions.map(([id, name]) => [id, name]));
  const tasks = new Map<string, string>([["builtin:assistant", "root"]]);
  const calls: Call[] = [];
  const makeCall = (
    id: string,
    owner: string,
    parent: string | null,
  ): Call => ({
    id,
    root_id: "root",
    kind: parent ? "child" : "chat",
    parent_id: parent,
    conversation_id: "layout-acceptance-only",
    session_id: `demo-session:${id}`,
    session_legacy: false,
    agent_id: owner,
    version_id: `demo-version:${owner}`,
    name: names.get(owner)!,
    prompt: `合成测试任务：${names.get(owner)}；不会执行模型或工具请求。`,
    status: "succeeded",
    activity: "succeeded",
    worker_attached: false,
    created_at: "2026-11-06T00:00:00Z",
    error: null,
    sandbox_requested: false,
    revision: 1,
  });
  calls.push(makeCall("root", "builtin:assistant", null));
  const edges = delegations.map(
    ([source, target], index): AgentGraph["edges"][number] => {
      const task = makeCall(`task-${index}`, target, tasks.get(source)!);
      if (complex && source === target) {
        task.status = task.activity = "failed";
        task.error = "合成测试错误";
      }
      calls.push(task);
      if (!tasks.has(target)) tasks.set(target, task.id);
      return {
        id: `delegate:${source}:${target}`,
        source,
        target,
        kind: "call",
        task_ids: [task.id],
        call_count: 1,
        active_count: 0,
        status_counts: { [task.status]: 1 },
      };
    },
  );
  const nodes = definitions.map(([id, name]) => {
    const owned = calls.filter((call) => call.agent_id === id);
    const counts = owned.reduce<Record<string, number>>((result, call) => {
      result[call.activity] = (result[call.activity] ?? 0) + 1;
      return result;
    }, {});
    return {
      id,
      agent_id: id,
      name,
      task_ids: owned.map((call) => call.id),
      version_ids: [`demo-version:${id}`],
      call_count: owned.length,
      active_count: 0,
      status_counts: counts,
      activity_counts: counts,
    };
  });
  const uses = [
    ["research", "search", "web_search"],
    ["analysis", "database", "query_data"],
    ["analysis", "amap", "maps_weather"],
    ["review", "search", "web_search"],
    ...(complex ? [["planner", "amap", "maps_geo"]] : []),
  ];
  return {
    nodes,
    edges,
    calls,
    mcp_calls: uses.flatMap(([agent, mcp, tool], index) =>
      [0, 1].map((attempt) => ({
        id: `mcp-call:${index}:${attempt}`,
        task_id: tasks.get(agent)!,
        agent_node_id: agent,
        mcp_id: `mcp:${mcp}`,
        server_name: mcp,
        tool_name: tool,
        status:
          complex && mcp === "amap" && attempt === 1 ? "failed" : "completed",
      })),
    ),
  };
}
