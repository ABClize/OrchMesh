// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { useState } from "react";
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { Inspector } from "./Inspector";
import { template } from "./templates";
import { disconnect } from "./nodes";
import type { WorkflowGraph } from "./types";
import type { PublishedAgent } from "../catalog";

afterEach(cleanup);
function open(
  initial: WorkflowGraph,
  id: string,
  agents: PublishedAgent[] = [],
  locked = false,
) {
  const onRun = vi.fn(),
    changed = vi.fn();
  function Editor() {
    const [graph, set] = useState(initial);
    const node = graph.nodes.find((n) => n.id === id)!;
    return (
      <Inspector
        node={node}
        graph={graph}
        onChange={(g) => {
          set(g);
          changed(g);
        }}
        onRun={onRun}
        onClose={vi.fn()}
        locked={locked}
        agents={agents}
      />
    );
  }
  render(<Editor />);
  return { onRun, draft: () => changed.mock.lastCall?.[0] as WorkflowGraph };
}
test("a missing source is repaired in the inspector before running only this node or its upstream path", () => {
  const g = disconnect(template("packing"), "input", "cups", "pack", "cups");
  const { onRun, draft } = open(g, "pack");
  expect(screen.getByText(/总杯数缺少来源/)).toBeInTheDocument();
  fireEvent.change(screen.getByRole("combobox", { name: "总杯数来源" }), {
    target: { value: "input.cups" },
  });
  expect(draft().nodes[1].fields.cups).toBe("input.cups");
  expect(screen.queryByText(/总杯数缺少来源/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "仅测本节点" }));
  fireEvent.click(screen.getByRole("button", { name: "运行到这里" }));
  expect(onRun.mock.calls).toEqual([
    ["only", "pack"],
    ["until", "pack"],
  ]);
});

test("editing an input keeps downstream links intact and rejects reserved names", () => {
  const { draft } = open(template("packing"), "input");
  fireEvent.click(screen.getByRole("button", { name: "重命名 cups" }));
  const field = screen.getByRole("textbox", { name: "新字段名" });
  fireEvent.change(field, { target: { value: "constructor" } });
  expect(screen.getByRole("button", { name: "确认" })).toBeDisabled();
  fireEvent.change(field, { target: { value: "total" } });
  fireEvent.click(screen.getByRole("button", { name: "确认" }));
  expect(draft().nodes[0].inputs).toEqual({
    total: "quantity",
    capacity: "quantity",
  });
  expect(draft().nodes[1].fields.cups).toBe("input.total");
  fireEvent.click(screen.getByRole("button", { name: "添加字段" }));
  fireEvent.change(screen.getByRole("textbox", { name: "新字段名" }), {
    target: { value: "warehouse" },
  });
  fireEvent.click(screen.getByRole("button", { name: "确认" }));
  expect(draft().nodes[0].inputs?.warehouse).toBe("text");
  fireEvent.click(screen.getByRole("button", { name: "移除 total" }));
  expect(draft().nodes[1].fields.cups).toBe("");
});
test("a pinned agent is visible after an upgrade and only changes on request", () => {
  const g = template("shipping");
  g.nodes[2].binding = { agent_id: "warehouse", version_id: "v3" };
  const agents = [
    {
      id: "warehouse",
      name: "库存助手",
      description: "仓库管理",
      published_version: "v4",
      tools: [],
      shareable: true,
      mcp_count: 1,
    },
  ];
  const { draft } = open(g, "stock", agents);
  const picker = screen.getByRole("combobox", { name: "已发布的智能体" });
  expect(picker).toHaveValue("v3");
  fireEvent.change(picker, { target: { value: "v4" } });
  expect(draft().nodes[2].binding).toEqual({
    agent_id: "warehouse",
    version_id: "v4",
  });
  expect(draft().nodes[2].fields.warehouse).toBe("input.warehouse");
});

test("changing a condition keeps both named destinations visible", () => {
  const { draft } = open(template("shipping"), "condition");
  expect(screen.getByText("包装建议")).toBeInTheDocument();
  expect(screen.getByText("整箱说明")).toBeInTheDocument();
  fireEvent.change(screen.getByRole("combobox", { name: "比较方式" }), {
    target: { value: ">=" },
  });
  fireEvent.change(screen.getByRole("spinbutton", { name: "阈值" }), {
    target: { value: "2" },
  });
  expect(draft().nodes.find((n) => n.id === "condition")).toMatchObject({
    operator: ">=",
    threshold: 2,
  });
});
test("remove an ordering dependency without also removing the mapped field", () => {
  const { draft } = open(template("shipping"), "stock");
  fireEvent.click(screen.getByRole("button", { name: "取消等待 计算装箱" }));
  expect(draft().nodes[2]).toMatchObject({
    needs: [],
    fields: { warehouse: "input.warehouse" },
  });
});
test("locked inspector displays actual step inputs and does not accept graph edits", () => {
  const graph = template("packing");
  render(
    <Inspector
      node={graph.nodes[1]}
      graph={graph}
      onChange={vi.fn()}
      onRun={vi.fn()}
      onClose={vi.fn()}
      locked
      agents={[]}
      step={{
        id: "pack",
        name: "计算装箱",
        status: "succeeded",
        private_to_caller: false,
        inputs: { cups: 123 },
        output: { boxes: 14 },
      }}
    />,
  );
  expect(screen.getByRole("textbox", { name: "节点名称" })).toBeDisabled();
  expect(screen.getByText("123")).toBeInTheDocument();
  expect(screen.getByText("14")).toBeInTheDocument();
});

test("empty input can opt into a shipping order without bringing unused parameters to other graphs", () => {
  const g = template("packing");
  g.nodes[0].inputs = {};
  const { draft } = open(g, "input");
  fireEvent.click(screen.getByRole("button", { name: "出货字段" }));
  expect(draft().nodes[0].inputs).toEqual({
    cups: "quantity",
    capacity: "quantity",
    warehouse: "text",
  });
});

test("typing placeholders creates unique ports and removes only generated, unwired ones", () => {
  const graph = template("empty");
  graph.nodes = [
    {
      id: "input",
      name: "输入",
      x: 0,
      y: 0,
      operation: "input",
      fields: {},
      inputs: { order_id: "text" },
    },
    {
      id: "message",
      name: "消息",
      x: 350,
      y: 0,
      operation: "text",
      fields: { manual: "" },
    },
  ];
  const { draft } = open(graph, "message");
  const editor = screen.getByLabelText("模板内容");
  const fill = (value: string) =>
    fireEvent.change(editor, { target: { value } });
  fill("{order_id} / {order_id} / {manual} / {name}");
  expect(draft().nodes[1].fields).toEqual({
    manual: "",
    order_id: "",
    name: "",
  });
  fireEvent.change(screen.getByLabelText("order_id来源"), {
    target: { value: "input.order_id" },
  });
  fill("{next} / {constructor} / {when} / {broken");
  expect(draft().nodes[1].fields).toEqual({
    manual: "",
    order_id: "input.order_id",
    next: "",
  });
  expect(screen.getByText(/模板引用格式错误/)).toBeVisible();
  fill(Array.from({ length: 40 }, (_, i) => "{k" + i + "}").join(" "));
  expect(Object.keys(draft().nodes[1].fields)).toHaveLength(32);
  expect(screen.getByText(/最多 32/)).toBeVisible();
});
