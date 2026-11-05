import type { AgentGraph } from "./model";

type McpCall = NonNullable<AgentGraph["mcp_calls"]>[number];
type McpRelation = {
  id: string;
  task_ids: string[];
  call_count: number;
  status_counts: Record<string, number>;
  tools: {
    name: string;
    call_count: number;
    status_counts: Record<string, number>;
  }[];
};
export type McpNode = McpRelation & { name: string };
export type McpEdge = McpRelation & { source: string; target: string };

function summarize(id: string, calls: McpCall[]): McpRelation {
  const counts = (items: McpCall[]) =>
    items.reduce<Record<string, number>>((result, call) => {
      result[call.status] = (result[call.status] ?? 0) + 1;
      return result;
    }, {});
  return {
    id,
    task_ids: [...new Set(calls.map((call) => call.task_id))],
    call_count: calls.length,
    status_counts: counts(calls),
    tools: [...new Set(calls.map((call) => call.tool_name))]
      .sort()
      .map((name) => {
        const items = calls.filter((call) => call.tool_name === name);
        return { name, call_count: items.length, status_counts: counts(items) };
      }),
  };
}

export function observedMcpCalls(graph: AgentGraph) {
  const agents = new Set(graph.nodes.map((node) => node.id));
  const tasks = new Set(graph.calls.map((call) => call.id));
  return [
    ...new Map((graph.mcp_calls ?? []).map((call) => [call.id, call])).values(),
  ].filter((call) => agents.has(call.agent_node_id) && tasks.has(call.task_id));
}

/** Aggregate observed calls only, retaining server-provided connection identities. */
export function mcpRelations(graph: AgentGraph): {
  nodes: McpNode[];
  edges: McpEdge[];
} {
  const calls = observedMcpCalls(graph);
  const nodes = new Map<string, McpCall[]>();
  const edges = new Map<string, McpCall[]>();
  for (const call of calls) {
    nodes.set(call.mcp_id, [...(nodes.get(call.mcp_id) ?? []), call]);
    const edgeId =
      "mcp-call:" + JSON.stringify([call.agent_node_id, call.mcp_id]);
    edges.set(edgeId, [...(edges.get(edgeId) ?? []), call]);
  }
  return {
    nodes: [...nodes.entries()]
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([id, items]) => ({
        ...summarize(id, items),
        name: items.at(-1)!.server_name,
      })),
    edges: [...edges.entries()]
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([id, items]) => ({
        ...summarize(id, items),
        source: items[0].agent_node_id,
        target: items[0].mcp_id,
      })),
  };
}
