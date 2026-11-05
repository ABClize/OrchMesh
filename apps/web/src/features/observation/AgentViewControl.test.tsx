// @vitest-environment jsdom
import { useState } from "react";
import { afterEach, expect, test } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { AgentViewControl } from "./AgentViewControl";
import { relationFixture } from "./graphLayout.fixtures";

afterEach(cleanup);

test("agent tabs retain repeated invocation selection rather than merging task records", () => {
  const graph = relationFixture(true);
  const research = graph.nodes.find((node) => node.id === "research")!;
  function Harness() {
    const [task, setTask] = useState("root");
    return (
      <>
        <AgentViewControl graph={graph} taskId={task} onSelect={setTask} />
        <output aria-label="当前任务">{task}</output>
      </>
    );
  }
  render(<Harness />);
  const group = screen.getByRole("radiogroup", { name: "查看智能体" });
  expect(within(group).getAllByRole("radio")).toHaveLength(5);
  fireEvent.click(within(group).getByRole("radio", { name: "资料检索助手" }));
  const select = screen.getByRole("combobox", { name: "智能体调用记录" });
  expect(within(select).getAllByRole("option")).toHaveLength(3);
  fireEvent.change(select, { target: { value: research.task_ids[0] } });
  fireEvent.click(within(group).getByRole("radio", { name: "OrchMesh" }));
  fireEvent.click(within(group).getByRole("radio", { name: "资料检索助手" }));
  expect(screen.getByLabelText("当前任务").textContent).toBe(
    research.task_ids[0],
  );
  fireEvent.click(within(group).getByRole("radio", { name: "资料检索助手" }));
  expect(
    within(group)
      .getByRole("radio", { name: "资料检索助手" })
      .getAttribute("aria-checked"),
  ).toBe("true");
});
