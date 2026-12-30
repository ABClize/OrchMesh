// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { useState } from "react";
import { afterEach, expect, test, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { ToolLibrary } from "./ToolAccess";
import { Canvas } from "./Canvas";
import { executionOrder, wires } from "./canvasGraph";
import { componentMime } from "./CanvasLibrary";
import { LibraryPreferences } from "./LibraryPreferences";
import { template } from "./templates";
import { exampleGraph } from "./workflowFixtures";
import type { WorkflowGraph } from "./types";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
const assistant = {
  id: "a",
  published_version: "a1",
  name: "仓库助手",
  description: "查询库存",
  tools: [],
  shareable: false,
};
const lookup = {
  name: "lookup",
  connection: "orders",
  key: "c".repeat(64),
  parameters: { order_id: "text", warehouse_id: "text", amount: "integer" },
  required: ["order_id", "amount"],
};
const subflow = {
  workflow_id: "stock",
  version_id: "ws1",
  name: "库存检查",
  inputs: { sku: "text" },
  outputs: { count: "integer" },
};

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

function open(graph: WorkflowGraph, locked = false, owner?: string) {
  vi.stubGlobal(
    "DOMMatrixReadOnly",
    class {
      m22 = 1;
    },
  );
  const observed = new Map<Element, Set<() => void>>();
  vi.stubGlobal(
    "ResizeObserver",
    class {
      private notify: ResizeObserverCallback;
      constructor(notify: ResizeObserverCallback) {
        this.notify = notify;
      }
      observe(element: Element) {
        const watchers = observed.get(element) ?? new Set();
        watchers.add(() =>
          this.notify([{ target: element } as ResizeObserverEntry], this),
        );
        observed.set(element, watchers);
      }
      unobserve() {}
      disconnect() {}
    },
  );
  function size(element: Element, width: number, height: number) {
    Object.defineProperties(element, {
      getBoundingClientRect: {
        value: () => new DOMRect(0, 0, width, height),
        configurable: true,
      },
      clientWidth: { value: width, configurable: true },
      clientHeight: { value: height, configurable: true },
      offsetWidth: { value: width, configurable: true },
      offsetHeight: { value: height, configurable: true },
    });
    act(() => {
      for (const notify of observed.get(element) ?? []) notify();
    });
  }
  const onChange = vi.fn();
  const onRun = vi.fn();
  function Editor() {
    const [draft, set] = useState(graph);
    const [id, choose] = useState<string | null>(null);
    return (
      <Canvas
        graph={draft}
        onChange={(g) => {
          set(g);
          onChange(g);
        }}
        selected={id}
        onSelect={choose}
        locked={locked}
        agents={owner ? [assistant] : []}
        onRun={onRun}
        steps={[]}
      />
    );
  }
  const client = new QueryClient();
  if (owner) {
    vi.mocked(platformRequest).mockImplementation(async (path) =>
      path.endsWith("/tools")
        ? [lookup]
        : { subflows: [subflow], agents: [], skills: [] },
    );
    render(
      <QueryClientProvider client={client}>
        <ToolLibrary enabled draftId="trial">
          <LibraryPreferences ownerId={owner}>
            <Editor />
          </LibraryPreferences>
        </ToolLibrary>
      </QueryClientProvider>,
    );
  } else render(<Editor />);
  return { onChange, onRun, size, client };
}

test("component search adds a note, supports inline edits and removes the selection", () => {
  const { onChange } = open({ name: "草稿", description: "", nodes: [] });
  const search = screen.getByRole("searchbox");
  fireEvent.change(search, { target: { value: "便签" } });
  fireEvent.click(screen.getByRole("button", { name: "添加便签" }));
  const note = screen.getByLabelText("便签内容");
  fireEvent.change(note, { target: { value: "核实库存" } });
  fireEvent.keyDown(note, { key: "Backspace" });
  expect(onChange.mock.lastCall?.[0].nodes[0].content).toBe("核实库存");
  fireEvent.keyDown(screen.getByRole("region", { name: "流程画布" }), {
    key: "Delete",
  });
  expect(onChange.mock.lastCall?.[0].nodes).toHaveLength(0);
});

test("copying a chain remaps only internal field, branch and dependency references", () => {
  const graph: WorkflowGraph = {
    name: "复核",
    description: "",
    nodes: [
      {
        id: "order",
        name: "输入",
        x: 0,
        y: 0,
        operation: "input",
        fields: {},
        inputs: { cups: "quantity" },
      },
      {
        id: "gate",
        name: "条件",
        x: 350,
        y: 0,
        operation: "condition",
        fields: { value: "order.cups" },
      },
      {
        id: "hint",
        name: "建议",
        x: 700,
        y: 0,
        operation: "text",
        fields: { result: "gate.partial" },
        when: "gate.yes",
        needs: ["gate"],
        content: "{result}",
      },
    ],
  };
  const { onChange } = open(graph);
  const pane = screen.getByRole("region", { name: "流程画布" });
  fireEvent.keyDown(pane, { key: "a", ctrlKey: true });
  fireEvent.keyDown(pane, { key: "c", ctrlKey: true });
  fireEvent.keyDown(pane, { key: "v", ctrlKey: true });
  const result: WorkflowGraph = onChange.mock.lastCall?.[0];
  const [gate, hint] = result.nodes.slice(3);
  expect(result.nodes).toHaveLength(5);
  expect(gate.id).not.toBe("gate");
  expect(gate.fields.value).toBe("order.cups");
  expect(hint.fields.result).toBe(gate.id + ".partial");
  expect(hint.when).toBe(gate.id + ".yes");
  expect(hint.needs).toEqual([gate.id]);
  expect(graph.nodes[2].when).toBe("gate.yes");
});

const example: WorkflowGraph = {
  name: "新工作流",
  description: "",
  nodes: [
    {
      id: "start",
      name: "订单",
      operation: "input",
      x: 0,
      y: 0,
      inputs: { warehouse: "text", capacity: "quantity" },
      fields: {},
    },
    {
      id: "boxes",
      name: "复核",
      operation: "math",
      operator: "*",
      x: 360,
      y: 0,
      fields: {},
    },
  ],
};
test("keyboard connection checks incompatible ports, commits matching fields and can be cancelled", () => {
  const { onChange } = open(example);
  const target = screen.getByLabelText("复核输入右值");
  const capacity = screen.getByLabelText("订单输出capacity");
  const choose = (el: HTMLElement) => fireEvent.keyDown(el, { key: "Enter" });
  choose(screen.getByLabelText("订单输出warehouse"));
  choose(target);
  expect(screen.getByRole("status")).toHaveTextContent("不兼容");
  choose(capacity);
  fireEvent.keyDown(capacity, { key: "Escape" });
  choose(target);
  expect(onChange).not.toHaveBeenCalled();
  choose(capacity);
  expect(onChange.mock.lastCall?.[0].nodes[1].fields).toEqual({
    b: "start.capacity",
  });
});
test("locking blocks add, link, delete and duplicate but preserves ability to test a component", () => {
  const { onChange, onRun } = open(example, true);
  fireEvent.click(screen.getByRole("button", { name: "高级组件" }));
  expect(screen.getByRole("button", { name: "添加便签" })).toBeDisabled();
  fireEvent.click(screen.getByLabelText("订单输出capacity"));
  fireEvent.click(screen.getByLabelText("复核输入右值"));
  const pane = screen.getByRole("region", { name: "流程画布" });
  fireEvent.keyDown(pane, { key: "a", metaKey: true });
  fireEvent.keyDown(pane, { key: "d", metaKey: true });
  fireEvent.keyDown(pane, { key: "Delete" });
  expect(onChange).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText("只试这一步 · 复核"));
  expect(onRun).toHaveBeenCalledWith("only", "boxes");
});

test("an armed output filters the component library down to valid connections and inserts the exact selected target", () => {
  const { onChange } = open(example);
  fireEvent.click(screen.getByLabelText("订单输出capacity"));
  expect(
    screen.queryByRole("button", { name: "添加核对库存" }),
  ).not.toBeInTheDocument();
  fireEvent.click(
    screen.getByRole("button", { name: "添加整数运算并连接右值" }),
  );
  const result = onChange.mock.lastCall?.[0].nodes.at(-1);
  expect(result.operation).toBe("math");
  expect(result.fields).toEqual({ b: "start.capacity" });
});

test("automatic layout leaves dynamic and branch connections intact", () => {
  const graph: WorkflowGraph = {
    ...example,
    nodes: [
      { ...example.nodes[0], x: 925 },
      {
        id: "condition",
        name: "分支",
        operation: "condition",
        x: 0,
        y: 0,
        fields: { value: "start.capacity" },
      },
      {
        id: "full",
        name: "满箱",
        operation: "text",
        x: 0,
        y: 0,
        fields: {},
        when: "condition.no",
        content: "不用处理",
      },
      {
        id: "advice",
        name: "备注",
        operation: "text",
        x: 0,
        y: 0,
        fields: { name: "start.warehouse" },
        content: "{name}",
        when: "condition.yes",
      },
      {
        id: "merge",
        name: "汇合",
        operation: "merge",
        x: 0,
        y: 0,
        fields: { yes: "advice.advice", no: "full.advice" },
      },
      {
        id: "out",
        name: "输出",
        operation: "output",
        x: 0,
        y: 0,
        fields: { note: "merge.advice" },
      },
    ],
  };
  const { onChange } = open(graph);
  fireEvent.click(screen.getByRole("button", { name: "自动排版" }));
  const result: WorkflowGraph = onChange.mock.lastCall?.[0];
  const [start, gate, n, y, join, out] = result.nodes;
  expect(start.x).toBeLessThan(gate.x);
  expect(gate.x).toBeLessThan(n.x);
  expect(y.y).not.toEqual(n.y);
  expect(join.x).toBeGreaterThan(y.x);
  expect(out.x).toBeGreaterThan(join.x);
  expect(result.nodes.map((node) => [node.fields, node.when])).toEqual(
    graph.nodes.map((node) => [node.fields, node.when]),
  );
});

test("initial fit waits for the last card, follows panel resize and respects manual zoom", async () => {
  const { size } = open(exampleGraph("packing"));
  const pane = screen.getByRole("region", { name: "流程画布" });
  const zoom = screen.getByRole("button", { name: "恢复 100%" });
  function measure(label: string) {
    size(screen.getByLabelText(label), 272, 250);
  }
  size(pane, 760, 700);
  measure("订单输入");
  expect(zoom).toHaveTextContent("100%");
  measure("计算装箱");
  measure("交付结果");
  await waitFor(() => expect(zoom).toHaveTextContent("66%"));
  size(pane, 1560, 700);
  await waitFor(() => expect(zoom).toHaveTextContent("105%"));
  fireEvent.click(zoom);
  await waitFor(() => expect(zoom).toHaveTextContent("100%"));
  size(pane, 760, 700);
  await act(async () => {
    await new Promise(requestAnimationFrame);
  });
  expect(zoom).toHaveTextContent("100%");
});

test("connects the actual tool parameter, a new assistant field and the selected subflow output", async () => {
  const { onChange } = open(example, false, "alice");
  fireEvent.click(screen.getByLabelText("订单输出warehouse"));
  fireEvent.click(
    await screen.findByRole("button", {
      name: "添加工具 orders / lookup并连接order_id",
    }),
  );
  expect(onChange.mock.lastCall?.[0].nodes.at(-1)).toMatchObject({
    tool: lookup,
    fields: { order_id: "start.warehouse" },
  });
  fireEvent.click(screen.getByLabelText("订单输出capacity"));
  expect(
    screen.queryByRole("button", { name: /lookup并连接order_id/ }),
  ).toBeNull();
  fireEvent.click(
    screen.getByRole("button", { name: "添加助手 仓库助手并自动添加字段" }),
  );
  expect(onChange.mock.lastCall?.[0].nodes.at(-1)).toMatchObject({
    binding: { agent_id: "a", version_id: "a1" },
    fields: { capacity: "start.capacity" },
  });
  fireEvent.click(screen.getByLabelText("复核输入右值"));
  const search = screen.getByRole("searchbox");
  fireEvent.change(search, { target: { value: "count" } });
  const data = new Map<string, string>();
  const dataTransfer = {
    setData: (key: string, value: string) => data.set(key, value),
    getData: (key: string) => data.get(key),
  };
  fireEvent.dragStart(
    screen.getByRole("button", { name: "添加子流程 库存检查并连接count" }),
    { dataTransfer },
  );
  expect(data.get(componentMime)).not.toContain("库存检查");
  fireEvent.drop(screen.getByRole("region", { name: "流程画布" }), {
    dataTransfer,
  });
  const next = onChange.mock.lastCall?.[0];
  expect(next.nodes.at(-1)).toMatchObject({ operation: "subflow", subflow });
  expect(next.nodes[1].fields.b).toBe("subflow.count");
});

test("favorites and recent inserts are account scoped and restore only live resources", async () => {
  const click = (name: string) =>
    fireEvent.click(screen.getByRole("button", { name }));
  open(example, false, "alice");
  click("高级组件");
  fireEvent.click(
    await screen.findByRole("button", { name: "收藏 工具 orders / lookup" }),
  );
  click("收藏 文本模板");
  click("收藏");
  expect(screen.queryByRole("button", { name: "添加便签" })).toBeNull();
  click("添加文本模板");
  click("添加工具 orders / lookup");
  click("添加文本模板");
  click("最近");
  expect(
    screen
      .getAllByRole("button", { name: /^添加(工具 orders|文本模板)/ })
      .map((b) => b.getAttribute("aria-label")),
  ).toEqual(["添加文本模板", "添加工具 orders / lookup"]);
  expect(JSON.stringify(localStorage)).not.toContain("lookup");
  cleanup();
  open(example, false, "bob");
  click("收藏");
  expect(screen.getByText("点击星标收藏常用组件")).toBeVisible();
  click("最近");
  expect(screen.getByText("最近添加的组件会显示在这里")).toBeVisible();
  cleanup();
  const { client, onChange } = open(example, false, "alice");
  click("收藏");
  await screen.findByRole("button", { name: "添加工具 orders / lookup" });
  click("收藏 文本模板");
  expect(screen.queryByRole("button", { name: "添加文本模板" })).toBeNull();
  click("最近");
  expect(screen.getByRole("button", { name: "添加文本模板" })).toBeVisible();
  client.setQueryData(["workflow-tools", "trial"], []);
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: "添加工具 orders / lookup" }),
    ).toBeNull(),
  );
  click("收藏");
  expect(
    screen.queryByRole("button", { name: "添加工具 orders / lookup" }),
  ).toBeNull();
  fireEvent.drop(screen.getByRole("region", { name: "流程画布" }), {
    dataTransfer: { getData: () => "mcp:" + lookup.key },
  });
  expect(onChange).not.toHaveBeenCalled();
  expect(screen.getByRole("status")).toHaveTextContent("组件已不可用");
});

test("enter chooses the searched compatible parameter, and a stale drop cannot insert a disconnected resource", async () => {
  const { onChange } = open(example, false, "alice");
  fireEvent.click(screen.getByLabelText("订单输出warehouse"));
  const input = screen.getByRole("searchbox");
  fireEvent.change(input, { target: { value: "warehouse_id" } });
  await screen.findByRole("button", { name: /lookup并连接warehouse_id/ });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(onChange.mock.lastCall?.[0].nodes.at(-1)).toMatchObject({
    tool: lookup,
    fields: { warehouse_id: "start.warehouse" },
  });
  fireEvent.drop(screen.getByRole("region", { name: "流程画布" }), {
    dataTransfer: { getData: () => "mcp:" + lookup.key + "|warehouse_id" },
  });
  expect(onChange).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("status")).toHaveTextContent("端口已变化");
});

test("dragging a different card keeps the viewport steady as the inspector closes", async () => {
  const { size, onChange } = open(exampleGraph("packing"));
  const pane = screen.getByRole("region", { name: "流程画布" });
  const zoom = screen.getByRole("button", { name: "恢复 100%" });
  size(pane, 760, 700);
  for (const label of ["订单输入", "计算装箱", "交付结果"]) {
    size(screen.getByLabelText(label), 272, 250);
  }
  await waitFor(() => expect(zoom).toHaveTextContent("66%"));
  fireEvent.click(screen.getByLabelText("计算装箱"));
  const card = screen.getByLabelText("交付结果");
  // React Flow measures its own wrapper for edge panning. A zero-size jsdom
  // rectangle puts every pointer outside, moving the card on each animation frame.
  vi.spyOn(
    pane.querySelector(".react-flow")!,
    "getBoundingClientRect",
  ).mockImplementation(() => pane.getBoundingClientRect());
  function drag(type: string, clientX: number) {
    const event = new MouseEvent(type, {
      bubbles: true,
      cancelable: true,
      clientX,
      clientY: 300,
      buttons: type === "mouseup" ? 0 : 1,
    });
    Object.defineProperty(event, "view", { value: window });
    fireEvent(card, event);
  }
  drag("mousedown", 550);
  drag("mousemove", 553);
  drag("mousemove", 560);
  // Starting a drag deselects the previous card, releasing the panel width.
  size(pane, 1110, 700);
  await act(async () => {
    await new Promise(requestAnimationFrame);
  });
  const during = zoom.textContent;
  drag("mousemove", 598);
  drag("mouseup", 598);
  expect(during).toBe("66%");
  const original = exampleGraph("packing").nodes[2];
  const moved = onChange.mock.lastCall?.[0].nodes[2];
  expect(moved.x).toBeGreaterThan(original.x);
  expect(moved.y).toBe(original.y);
  // Explicitly fitting starts following future panel resizes again.
  await act(async () => {
    await new Promise(requestAnimationFrame);
  });
  fireEvent.click(screen.getByRole("button", { name: "适应画布" }));
  size(pane, 1560, 700);
  await waitFor(() => expect(zoom).toHaveTextContent("105%"));
});

test("the main palette shows business steps and passes the only previous result to a new agent", () => {
  const { onChange } = open({
    name: "分析",
    description: "",
    nodes: [
      {
        id: "start",
        operation: "input",
        name: "问题",
        inputs: { order: "text", count: "integer" },
        fields: {},
        x: 0,
        y: 0,
      },
    ],
  });
  expect(screen.getByRole("button", { name: "添加人工复核" })).toBeVisible();
  expect(screen.queryByRole("button", { name: "添加整数运算" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "添加智能体" }));
  expect(onChange.mock.lastCall?.[0].nodes.at(-1).fields).toEqual({
    order: "start.order",
    count: "start.count",
  });
  fireEvent.click(screen.getByRole("button", { name: "高级组件" }));
  expect(screen.getByRole("button", { name: "添加整数运算" })).toBeVisible();
});

test("the overview shows execution order and switches to all editable field connections without changing the graph", () => {
  const graph = template("approval");
  const { onChange } = open(graph);
  expect(
    executionOrder(graph)
      .map((e) => e.source + "-" + e.target)
      .sort(),
  ).toEqual([
    "agent-human",
    "condition-human",
    "human-output",
    "input-agent",
    "input-condition",
  ]);
  expect(wires(graph)).toHaveLength(12);
  expect(
    screen.getByText("条件成立时由发起人复核，否则免复核"),
  ).toBeInTheDocument();
  expect(screen.queryByLabelText("申请资料输出amount")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "字段连线" }));
  expect(screen.getByLabelText("申请资料输出amount")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "字段连线" }));
  expect(screen.queryByLabelText("申请资料输出amount")).toBeNull();
  expect(onChange).not.toHaveBeenCalled();
});
