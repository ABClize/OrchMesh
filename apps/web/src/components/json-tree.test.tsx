// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { JsonTree } from "./json-tree";

afterEach(cleanup);

function freeze(value: unknown) {
  if (value && typeof value === "object") {
    Object.values(value).forEach(freeze);
    Object.freeze(value);
  }
}
function field(name: string) {
  const label = `${JSON.stringify(name)}:`;
  return screen
    .getAllByRole("treeitem")
    .find((item) =>
      Array.from(item.children).some((child) => child.textContent === label),
    )!;
}
function expandAll() {
  fireEvent.click(screen.getByRole("button", { name: "全部展开" }));
}
function rendered() {
  return JSON.parse(
    screen.getByRole("tree", { name: "JSON 结构" }).textContent!,
  );
}

test("expanded tree is the original JSON including order, duplicate messages and literal JSON strings", () => {
  const repeated = { role: "user", content: "重复\n内容" };
  const data = {
    z: '  PREFIX\n\t"<literal>\\suffix  ',
    a: {
      false: false,
      zero: 0,
      null: null,
      emptyText: "",
      emptyArray: [],
      emptyObject: {},
    },
    input: {
      messages: [
        repeated,
        {
          role: "assistant",
          content: [
            { type: "text", text: "FIRST" },
            {
              type: "tool-call",
              name: "skill",
              arguments: '{"name":"raw-string"}',
            },
            { type: "opaque", payload: { untouched: true } },
          ],
        },
        repeated,
      ],
      tools: [{ name: "z-tool" }, { name: "a-tool" }],
    },
  };
  const original = structuredClone(data);
  freeze(data);
  render(<JsonTree data={data} />);
  expandAll();
  expect(JSON.stringify(rendered())).toBe(JSON.stringify(original));
  expect(rendered().input.messages[1].content[1].arguments).toBe(
    '{"name":"raw-string"}',
  );
  expect(data).toEqual(original);
});

test("nodes support keyboard folding and repeated bulk actions restore manually closed branches", () => {
  render(
    <JsonTree
      data={{
        input: {
          messages: [{ role: "user", source: { kind: "runtime-context" } }],
        },
      }}
    />,
  );
  const source = field("source");
  const toggle = within(source).getByRole("button", { name: "展开节点" });
  expect(source).toHaveAttribute("aria-expanded", "false");
  fireEvent.keyDown(toggle, { key: "ArrowRight" });
  expect(source).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByText('"runtime-context"')).toBeTruthy();
  fireEvent.keyDown(toggle, { key: "ArrowLeft" });
  expect(source).toHaveAttribute("aria-expanded", "false");
  expandAll();
  fireEvent.click(
    within(field("source")).getByRole("button", { name: "收起节点" }),
  );
  expect(screen.queryByText('"runtime-context"')).toBeNull();
  expandAll();
  expect(screen.getByText('"runtime-context"')).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "全部折叠" }));
  expect(field("input")).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByText('"role":')).toBeNull();
});

test("a refreshed value retains the real new shape without leaving prior scalar or array content", () => {
  const view = render(
    <JsonTree
      data={{ input: { messages: [{ content: "OLD" }], tools: [] } }}
    />,
  );
  expandAll();
  const current = {
    input: {
      messages: [{ content: "NEW", extension: { enabled: false } }],
      tools: [{ name: "skill" }],
    },
  };
  view.rerender(<JsonTree data={current} />);
  expect(rendered()).toEqual(current);
  expect(screen.queryByText('"OLD"')).toBeNull();
});
