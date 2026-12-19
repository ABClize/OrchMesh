// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { RelationMapDetails } from "./RelationMapDetails";
import { call, fixture } from "./graphFixture";
import { mcpRelations } from "./mcpRelations";
import type { AgentGraph } from "./model";
import type { TraceHistory } from "./useTraceHistory";

afterEach(cleanup);
const graph: AgentGraph = {
  nodes: [
    {
      ...fixture.nodes[0],
      id: "a",
      name: "主助手",
      task_ids: ["root", "other"],
    },
    { ...fixture.nodes[0], id: "b", name: "地图助手", task_ids: ["child"] },
  ],
  edges: [],
  calls: [
    call("root", "root", "succeeded", "v1"),
    {
      ...call("child", "root", "failed", "v2"),
      finished_at: "2026-10-27T00:00:10Z",
    },
    call("other", "other", "succeeded", "v1"),
  ],
  mcp_calls: [
    {
      id: "root:same",
      task_id: "root",
      agent_node_id: "a",
      mcp_id: "shared",
      server_name: "maps",
      tool_name: "weather",
      status: "completed",
    },
    {
      id: "child:same",
      task_id: "child",
      agent_node_id: "b",
      mcp_id: "shared",
      server_name: "maps",
      tool_name: "weather",
      status: "failed",
    },
    {
      id: "other:same",
      task_id: "other",
      agent_node_id: "a",
      mcp_id: "different",
      server_name: "maps",
      tool_name: "weather",
      status: "completed",
    },
  ],
};
function history(id: string): TraceHistory {
  return {
    after: 4,
    available: true,
    loading: false,
    settled: true,
    events: [
      {
        id: `${id}:1`,
        task_id: id,
        seq: 1,
        time: 1000,
        type: "tool/call",
        data: {
          callId: "same",
          name: "mcp__maps__weather",
          arguments: { city: id },
        },
      },
      {
        id: `${id}:2`,
        task_id: id,
        seq: 2,
        time: 2500,
        type: "tool/result",
        data: {
          message: {
            source: { callId: "same" },
            isError: id === "child",
            content: [{ type: "text", text: `${id}_TOOL_OUTPUT` }],
          },
        },
      },
      {
        id: `${id}:3`,
        task_id: id,
        seq: 3,
        time: 2600,
        type: "assistant/message",
        data: { message: { content: [{ type: "text", text: `${id}_REPLY` }] } },
      },
      {
        id: "foreign:4",
        task_id: "foreign",
        seq: 4,
        time: 2700,
        type: "assistant/message",
        data: { message: { content: [{ type: "text", text: "WRONG_OWNER" }] } },
      },
    ],
  };
}
const histories = {
  root: history("root"),
  child: history("child"),
  other: history("other"),
};

test("shared MCP records show each call's content and measured duration without task navigation", () => {
  const onNode = vi.fn(),
    onClose = vi.fn();
  const mcp = mcpRelations(graph).nodes.find((node) => node.id === "shared")!;
  render(
    <RelationMapDetails
      graph={graph}
      mcp={mcp}
      calls={graph.calls.filter((item) => mcp.task_ids.includes(item.id))}
      histories={histories}
      taskLabel={() => "请求 1"}
      onNode={onNode}
      onClose={onClose}
    />,
  );
  const tools = screen.getByRole("region", { name: "MCP 调用明细" });
  fireEvent.click(within(tools).getByText("weather"));
  expect(within(tools).getByText(/1 已完成.*1 失败/)).toBeTruthy();
  const entry = within(tools)
    .getByText("第 2 次 · 地图助手")
    .closest("details")!;
  fireEvent.click(within(entry).getByText("第 2 次 · 地图助手"));
  expect(within(entry).getByText("child_TOOL_OUTPUT")).toBeTruthy();
  expect(within(entry).getByText("用时 1.5 s")).toBeTruthy();
  expect(within(entry).getByText("child")).toBeTruthy();
  expect(within(entry).queryByText("root_TOOL_OUTPUT")).toBeNull();
  expect(screen.queryByRole("region", { name: "关联任务" })).toBeNull();
  expect(
    screen.queryByRole("button", { name: /查看关联任务|请求 1/ }),
  ).toBeNull();
  fireEvent.click(
    within(screen.getByRole("region", { name: "调用方" })).getByRole("button", {
      name: /地图助手/,
    }),
  );
  expect(onNode).toHaveBeenCalledWith("b");
  fireEvent.click(screen.getByRole("button", { name: "关闭关系详情" }));
  expect(onClose).toHaveBeenCalledOnce();
});

test("an MCP edge shows only its caller, even when native call IDs and tool names match", () => {
  const mcp = mcpRelations(graph).edges.find((edge) => edge.source === "b")!;
  render(
    <RelationMapDetails
      graph={graph}
      mcp={mcp}
      calls={[graph.calls[1]]}
      histories={histories}
      taskLabel={() => "请求 1"}
      onNode={vi.fn()}
      onClose={vi.fn()}
    />,
  );
  expect(screen.getByRole("heading", { name: "地图助手 → maps" })).toBeTruthy();
  fireEvent.click(screen.getByText("weather"));
  fireEvent.click(screen.getByText("第 1 次 · 地图助手"));
  expect(screen.getByText("child_TOOL_OUTPUT")).toBeTruthy();
  expect(screen.queryByText("root_TOOL_OUTPUT")).toBeNull();
  expect(screen.queryByText("other_TOOL_OUTPUT")).toBeNull();
});

test("agent content keeps request, own reply and total duration inline, while missing timing stays explicit", () => {
  const agent = graph.nodes[1];
  const { rerender } = render(
    <RelationMapDetails
      graph={graph}
      agent={agent}
      calls={[graph.calls[1]]}
      histories={histories}
      taskLabel={() => "请求 1"}
      onNode={vi.fn()}
      onClose={vi.fn()}
    />,
  );
  expect(
    screen.getByRole("region", { name: "任务输入" }).textContent,
  ).toContain("child");
  expect(screen.getByText("child_REPLY")).toBeTruthy();
  expect(screen.queryByText("WRONG_OWNER")).toBeNull();
  expect(screen.getByText("总用时 10.0 s")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /请求 1/ })).toBeNull();
  rerender(
    <RelationMapDetails
      graph={graph}
      agent={agent}
      calls={[{ ...graph.calls[1], finished_at: null }]}
      taskLabel={() => "请求 1"}
      onNode={vi.fn()}
      onClose={vi.fn()}
    />,
  );
  expect(screen.getByText("耗时未记录")).toBeTruthy();
});
