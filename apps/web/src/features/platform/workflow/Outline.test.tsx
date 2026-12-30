// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { Outline } from "./Outline";
import { template } from "./templates";
import { exampleGraph } from "./workflowFixtures";
import type { WorkflowGraph } from "./types";

afterEach(cleanup);
const editor = (graph: WorkflowGraph) => ({
  graph,
  selected: null,
  onSelect: vi.fn(),
  onChange: vi.fn(),
  onRun: vi.fn(),
  locked: false,
  agents: [],
  steps: [],
});
test("mobile steps include parallel and exclusive routes; opening, running or removing one targets its own ID", () => {
  const props = editor(exampleGraph("shipping"));
  render(<Outline {...props} mode="steps" />);
  expect(screen.getByText(/判断余数 · 是/)).toBeInTheDocument();
  expect(screen.getByText(/判断余数 · 否/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "配置 包装建议" }));
  expect(props.onSelect).toHaveBeenCalledWith("packaging");
  fireEvent.click(screen.getByRole("button", { name: "运行到 包装建议" }));
  expect(props.onRun).toHaveBeenCalledWith("until", "packaging");
  fireEvent.click(screen.getByRole("button", { name: "删除 包装建议" }));
  const next = props.onChange.mock.lastCall?.[0] as WorkflowGraph;
  expect(next.nodes.find((n) => n.id === "merge")?.fields).toEqual({
    yes: "",
    no: "full.advice",
  });
});
test("field view preserves zero trial values and can rewire a parameter", () => {
  const props = editor(exampleGraph("packing"));
  render(
    <Outline
      {...props}
      mode="fields"
      steps={[
        {
          id: "output",
          name: "交付结果",
          status: "succeeded",
          private_to_caller: false,
          inputs: { remainder: 0 },
        },
      ]}
    />,
  );
  expect(screen.getByText("0")).toBeInTheDocument();
  fireEvent.change(
    screen.getByRole("combobox", { name: "计算装箱的左值来源" }),
    { target: { value: "" } },
  );
  expect(props.onChange.mock.lastCall?.[0].nodes[1].fields.a).toBe("");
});
test("a new node is selected for configuration", () => {
  const props = editor(template("empty"));
  render(<Outline {...props} mode="steps" />);
  fireEvent.change(screen.getByRole("combobox", { name: "添加组件" }), {
    target: { value: "input" },
  });
  expect(props.onChange.mock.lastCall?.[0].nodes[0].operation).toBe("input");
  expect(props.onSelect).toHaveBeenCalledWith("input");
});
