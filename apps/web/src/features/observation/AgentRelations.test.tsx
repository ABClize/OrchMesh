// @vitest-environment jsdom
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { AgentRelations } from "./AgentRelations";
import type { AgentGraph } from "./model";
import { call, fixture } from "./graphFixture";
import { scopeGraph } from "./model";
vi.mock("@/components/ui/button-clean", () => ({
  Button: ({
    children,
    onClick,
    "aria-label": label,
  }: {
    children: React.ReactNode;
    onClick: () => void;
    "aria-label": string;
  }) => (
    <button onClick={onClick} aria-label={label}>
      {children}
    </button>
  ),
}));
beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
const graph: AgentGraph = {
  nodes: ["A", "B", "独立"].map((id) => ({
    id,
    name: id,
    agent_id: id,
    task_ids: [],
    version_ids: [],
    call_count: 2,
    active_count: 0,
    status_counts: { succeeded: 2 },
    activity_counts: { succeeded: 2 },
  })),
  edges: [
    ["A", "B"],
    ["B", "A"],
    ["A", "A"],
  ].map(([source, target]) => ({
    id: `${source}-${target}`,
    source,
    target,
    kind: "call",
    task_ids: ["task"],
    call_count: 2,
    active_count: 0,
    status_counts: { succeeded: 2 },
  })),
  calls: [],
};

test("MCP nodes show observed failures and clickable dashed calls without changing agent colors", () => {
  const select = vi.fn();
  const sample: AgentGraph = {
    ...fixture,
    mcp_calls: [
      {
        id: "m1",
        task_id: "child",
        agent_node_id: "opaque-node",
        mcp_id: "mcp:maps",
        server_name: "maps",
        tool_name: "route",
        status: "failed",
      },
      {
        id: "m2",
        task_id: "r1",
        agent_node_id: "opaque-node",
        mcp_id: "mcp:maps",
        server_name: "maps",
        tool_name: "weather",
        status: "completed",
      },
    ],
  };
  const { container, rerender } = render(
    <AgentRelations graph={fixture} selected={null} onSelect={select} />,
  );
  const agentColor = screen
    .getByRole("button", { name: /^latest，/ })
    .style.getPropertyValue("--agent-color");
  rerender(
    <AgentRelations graph={sample} selected="mcp:maps" onSelect={select} />,
  );
  const mcp = screen.getByRole("button", { name: /^MCP maps，2 次调用/ });
  expect(mcp.getAttribute("aria-expanded")).toBe("true");
  expect(mcp.textContent).toContain("失败");
  fireEvent.click(mcp);
  expect(select).toHaveBeenLastCalledWith("node", "mcp:maps");
  fireEvent.click(
    screen.getByRole("button", {
      name: /查看 latest 调用 MCP maps 的 2 次记录/,
    }),
  );
  expect(select).toHaveBeenLastCalledWith(
    "edge",
    'mcp-call:["opaque-node","mcp:maps"]',
  );
  expect(
    container.querySelector('.relationship-line[stroke-dasharray="5 5"]'),
  ).not.toBeNull();
  expect(
    screen
      .getByRole("button", { name: /^latest，/ })
      .style.getPropertyValue("--agent-color"),
  ).toBe(agentColor);
});

test("single and multiple agents keep the same identity color without avatar dots or duplicate legends", () => {
  const single = { ...graph, nodes: [graph.nodes[0]], edges: [] };
  const { rerender } = render(
    <AgentRelations graph={single} selected={null} onSelect={vi.fn()} />,
  );
  expect(screen.queryByRole("list", { name: "智能体颜色" })).toBeNull();
  const lone = screen.getByRole("button", { name: /^A，/ });
  expect(lone.querySelector(".observation-identity-dot")).toBeNull();
  expect(screen.queryByText(/箭头指向/)).toBeNull();
  rerender(<AgentRelations graph={graph} selected={null} onSelect={vi.fn()} />);
  expect(screen.queryByRole("list", { name: "智能体颜色" })).toBeNull();
  const node = screen.getByRole("button", { name: /^A，/ });
  expect(node.querySelector(".observation-identity-dot")).toBeNull();
  const identity = node.style.getPropertyValue("--agent-color");
  rerender(
    <AgentRelations graph={single} selected={null} onSelect={vi.fn()} />,
  );
  expect(
    screen
      .getByRole("button", { name: /^A，/ })
      .querySelector(".observation-identity-dot"),
  ).toBeNull();
  expect(lone.style.getPropertyValue("--agent-color")).toBe(identity);
  rerender(<AgentRelations graph={graph} selected={null} onSelect={vi.fn()} />);
  expect(
    screen
      .getByRole("button", { name: /^A，/ })
      .style.getPropertyValue("--agent-color"),
  ).toBe(identity);
});
test("a single Agent's self call matches its card border without an identity dot", () => {
  const { container } = render(
    <AgentRelations
      graph={{
        ...graph,
        nodes: [graph.nodes[0]],
        edges: graph.edges.filter(
          (edge) => edge.source === "A" && edge.target === "A",
        ),
      }}
      selected={null}
      onSelect={vi.fn()}
    />,
  );
  const node = screen.getByRole("button", { name: /^A，/ });
  const identity = node.style.getPropertyValue("--agent-color");
  expect(identity).toMatch(/^var\(--agent-identity-[1-8]\)$/);
  expect(node.querySelector(".observation-identity-dot")).toBeNull();
  expect(
    container
      .querySelector('[data-edge-id="A-A"] .relationship-line')
      ?.getAttribute("style"),
  ).toContain(identity);
});

test("cycles, self calls and isolated agents remain finite and direction buttons select edge identities", () => {
  const onSelect = vi.fn();
  render(
    <AgentRelations
      graph={graph}
      selected="A-B"
      onSelect={onSelect}
      details={<div>唯一详情</div>}
    />,
  );
  expect(screen.getByRole("region", { name: "智能体协作关系" })).toBeTruthy();
  expect(screen.getByRole("region", { name: "关系详情" })).toBeTruthy();
  expect(screen.getAllByRole("button", { name: /，2 个任务，/ })).toHaveLength(
    3,
  );
  expect(screen.getAllByText("唯一详情")).toHaveLength(1);
  expect(screen.getByText("自身任务 · 2 次")).toBeTruthy();
  fireEvent.click(
    screen.getByRole("button", { name: "查看 B 交给 A 的 2 个任务" }),
  );
  expect(onSelect).toHaveBeenCalledWith("edge", "B-A");
});
test("unknown task selections still expose details without a matching graph group", () => {
  render(
    <AgentRelations
      graph={graph}
      selected="task-opaque-id"
      onSelect={vi.fn()}
      details={<div>任务详情</div>}
    />,
  );
  expect(screen.getAllByText("任务详情")).toHaveLength(1);
});
test("waiting dependencies do not animate as actively executing", () => {
  const call = {
    id: "task",
    root_id: "task",
    kind: "chat" as const,
    parent_id: null,
    conversation_id: "c",
    session_id: "session",
    session_legacy: false,
    agent_id: null,
    version_id: null,
    name: "A",
    prompt: "test",
    status: "waiting",
    activity: "waiting_dependency",
    worker_attached: false,
    created_at: "2026-10-27",
    error: null,
    sandbox_requested: false,
    revision: 1,
  };
  const { container, rerender } = render(
    <AgentRelations
      graph={{ ...graph, calls: [call] }}
      selected={null}
      onSelect={vi.fn()}
    />,
  );
  expect(container.querySelectorAll('[data-running="true"]')).toHaveLength(0);
  rerender(
    <AgentRelations
      graph={{ ...graph, calls: [{ ...call, activity: "executing" }] }}
      selected={null}
      onSelect={vi.fn()}
    />,
  );
  expect(container.querySelectorAll('[data-running="true"]')).toHaveLength(3);
});

test("real agent identity colors stay stable across reordering, renaming and new agents", () => {
  const onSelect = vi.fn();
  const { container, rerender } = render(
    <AgentRelations graph={graph} selected={null} onSelect={onSelect} />,
  );
  const first = screen.getByRole("button", { name: /^A，/ });
  const second = screen.getByRole("button", { name: /^B，/ });
  const colorA = first.style.getPropertyValue("--agent-color");
  const colorB = second.style.getPropertyValue("--agent-color");
  expect(colorA).toMatch(/^var\(--agent-identity-[1-8]\)$/);
  expect(colorA).not.toBe(colorB);
  expect(screen.queryByRole("list", { name: "智能体颜色" })).toBeNull();
  expect(screen.getByText("任务委派")).toBeTruthy();
  const line = container.querySelector(
    '[data-edge-id="A-B"] .relationship-line',
  )!;
  expect(line.getAttribute("style")).toContain(colorB);
  const marker = line.getAttribute("marker-end")!.slice(5, -1);
  expect(
    document
      .getElementById(marker)!
      .querySelector("path")!
      .getAttribute("stroke"),
  ).toContain(colorB);
  rerender(
    <AgentRelations
      graph={{
        ...graph,
        nodes: [
          { ...graph.nodes[0], id: "new-agent", name: "新成员" },
          ...graph.nodes
            .toReversed()
            .map((node) =>
              node.id === "A" ? { ...node, name: "改名后的智能体" } : node,
            ),
        ],
      }}
      selected="A"
      onSelect={onSelect}
    />,
  );
  const renamed = screen.getByRole("button", { name: /^改名后的智能体，/ });
  expect(renamed.style.getPropertyValue("--agent-color")).toBe(colorA);
  expect(
    screen
      .getByRole("button", { name: /^B，/ })
      .style.getPropertyValue("--agent-color"),
  ).toBe(colorB);
  fireEvent.click(renamed);
  expect(onSelect).toHaveBeenCalledWith("node", "A");
});

test("status markers retain actual running, waiting, failed and completed counts independently of identity", () => {
  const statuses = [
    ["executing", "running"],
    ["waiting_user", "waiting"],
    ["waiting_approval", "waiting"],
    ["failed", "failed"],
    ["succeeded", "completed"],
  ];
  const nodes = statuses.map(([activity], index) => ({
    ...graph.nodes[0],
    id: `agent-${index}`,
    name: `成员${index}`,
    activity_counts: { [activity]: 2 },
  }));
  const { rerender } = render(
    <AgentRelations
      graph={{ calls: [], edges: [], nodes }}
      selected={null}
      onSelect={vi.fn()}
    />,
  );
  const first = screen.getByRole("button", { name: /^成员0，/ });
  const identity = first.style.getPropertyValue("--agent-color");
  statuses.forEach(([, tone], index) => {
    const node = screen.getByRole("button", {
      name: new RegExp(`^成员${index}，`),
    });
    expect(
      node.querySelector(".relation-map-symbol")!.getAttribute("data-tone"),
    ).toBe(tone);
  });
  rerender(
    <AgentRelations
      graph={{
        calls: [],
        edges: [],
        nodes: nodes.map((node, index) =>
          index === 0
            ? { ...node, activity_counts: { failed: 1, executing: 1 } }
            : node,
        ),
      }}
      selected={null}
      onSelect={vi.fn()}
    />,
  );
  const mixed = screen.getByRole("button", { name: /^成员0，/ });
  expect(mixed.style.getPropertyValue("--agent-color")).toBe(identity);
  expect(mixed.textContent).toContain("1 失败");
  expect(mixed.textContent).toContain("1 执行中");
  expect(
    mixed.querySelector(".relation-map-symbol")!.getAttribute("data-tone"),
  ).toBe("failed");
});

test("a background workflow renders its own nested calls without the initiating chat", () => {
  const graph = {
    ...fixture,
    calls: [
      ...fixture.calls,
      { ...call("job", "job", "succeeded", "v4"), kind: "background" as const },
      call("month", "job", "succeeded", "v5"),
    ],
    nodes: [
      ...fixture.nodes,
      { ...fixture.nodes[0], id: "budget", task_ids: ["job"] },
      { ...fixture.nodes[0], id: "monthly", task_ids: ["month"] },
    ],
    edges: [
      {
        ...fixture.edges[0],
        id: "launch",
        target: "budget",
        task_ids: ["job"],
      },
      {
        ...fixture.edges[0],
        id: "nested",
        source: "budget",
        target: "monthly",
        task_ids: ["month"],
      },
    ],
  };
  const scoped = scopeGraph(graph, "job");
  render(<AgentRelations graph={scoped} selected={null} onSelect={vi.fn()} />);
  expect(scoped.edges.map((edge) => edge.id)).toEqual(["nested"]);
  expect(scoped.nodes.map((node) => node.id)).toEqual(["budget", "monthly"]);
  expect(scopeGraph(graph, null).edges.map((edge) => edge.id)).toEqual([
    "launch",
    "nested",
  ]);
});
