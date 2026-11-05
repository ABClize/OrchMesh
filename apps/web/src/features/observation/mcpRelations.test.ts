import { expect, test } from "vitest";
import { fixture } from "./graphFixture";
import { scopeGraph, type AgentGraph } from "./model";
import { mcpRelations } from "./mcpRelations";

const graph: AgentGraph = {
  ...fixture,
  nodes: [fixture.nodes[0], { ...fixture.nodes[0], id: "second-agent" }],
  mcp_calls: [
    {
      id: "call-1",
      task_id: "r1",
      agent_node_id: "opaque-node",
      mcp_id: "mcp:shared",
      server_name: "maps",
      tool_name: "weather",
      status: "completed",
    },
    {
      id: "call-2",
      task_id: "child",
      agent_node_id: "second-agent",
      mcp_id: "mcp:shared",
      server_name: "maps",
      tool_name: "route",
      status: "failed",
    },
    {
      id: "call-3",
      task_id: "r2",
      agent_node_id: "opaque-node",
      mcp_id: "mcp:another",
      server_name: "maps",
      tool_name: "route",
      status: "executing",
    },
  ],
};

test("shared connections link each caller, while equal names keep distinct identities", () => {
  const relations = mcpRelations(graph);
  expect(relations.nodes).toHaveLength(2);
  expect(relations.edges).toHaveLength(3);
  expect(
    relations.nodes.find((node) => node.id === "mcp:shared"),
  ).toMatchObject({
    task_ids: ["r1", "child"],
    call_count: 2,
    status_counts: { completed: 1, failed: 1 },
    tools: [
      { name: "route", call_count: 1, status_counts: { failed: 1 } },
      { name: "weather", call_count: 1, status_counts: { completed: 1 } },
    ],
  });
  const scoped = mcpRelations(scopeGraph(graph, "r1"));
  expect(scoped.nodes.map((node) => node.id)).toEqual(["mcp:shared"]);
  expect(scoped.edges).toHaveLength(2);
  expect(mcpRelations(scopeGraph(graph, "r2")).nodes[0].call_count).toBe(1);
});

test("replayed calls count once and orphan calls never create disconnected MCP nodes", () => {
  expect(
    mcpRelations({
      ...graph,
      mcp_calls: [
        ...graph.mcp_calls!,
        graph.mcp_calls![0],
        {
          ...graph.mcp_calls![0],
          id: "orphan-task",
          task_id: "missing",
          mcp_id: "missing-task",
        },
        {
          ...graph.mcp_calls![0],
          id: "orphan-agent",
          agent_node_id: "missing",
          mcp_id: "missing-agent",
        },
      ],
    }),
  ).toEqual(mcpRelations(graph));
  expect(mcpRelations(fixture)).toEqual({ nodes: [], edges: [] });
});
