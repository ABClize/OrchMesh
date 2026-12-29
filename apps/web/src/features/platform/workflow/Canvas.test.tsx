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
import { Canvas } from "./Canvas";
import { template } from "./templates";
import type { WorkflowGraph } from "./types";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function open(graph: WorkflowGraph, locked = false) {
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
        agents={[]}
        onRun={onRun}
        steps={[]}
      />
    );
  }
  render(<Editor />);
  return { onChange, onRun, size };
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
    { id: "boxes", name: "复核", operation: "pack", x: 360, y: 0, fields: {} },
  ],
};
test("keyboard connection checks incompatible ports, commits matching fields and can be cancelled", () => {
  const { onChange } = open(example);
  const target = screen.getByLabelText("复核输入每箱容量");
  const capacity = screen.getByLabelText("订单输出每箱容量");
  const choose = (el: HTMLElement) => fireEvent.keyDown(el, { key: "Enter" });
  choose(screen.getByLabelText("订单输出仓库"));
  choose(target);
  expect(screen.getByRole("status")).toHaveTextContent("不兼容");
  choose(capacity);
  fireEvent.keyDown(capacity, { key: "Escape" });
  choose(target);
  expect(onChange).not.toHaveBeenCalled();
  choose(capacity);
  expect(onChange.mock.lastCall?.[0].nodes[1].fields).toEqual({
    capacity: "start.capacity",
  });
});
test("locking blocks add, link, delete and duplicate but preserves ability to test a component", () => {
  const { onChange, onRun } = open(example, true);
  expect(screen.getByRole("button", { name: "添加便签" })).toBeDisabled();
  fireEvent.click(screen.getByLabelText("订单输出每箱容量"));
  fireEvent.click(screen.getByLabelText("复核输入每箱容量"));
  const pane = screen.getByRole("region", { name: "流程画布" });
  fireEvent.keyDown(pane, { key: "a", metaKey: true });
  fireEvent.keyDown(pane, { key: "d", metaKey: true });
  fireEvent.keyDown(pane, { key: "Delete" });
  expect(onChange).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText("仅测复核"));
  expect(onRun).toHaveBeenCalledWith("only", "boxes");
});

test("an armed output filters the component library down to valid connections and inserts the exact selected target", () => {
  const { onChange } = open(example);
  fireEvent.click(screen.getByLabelText("订单输出每箱容量"));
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
        operation: "full",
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
  vi.stubGlobal(
    "DOMMatrixReadOnly",
    class {
      m22 = 1;
    },
  );
  const { size } = open(template("packing"));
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
