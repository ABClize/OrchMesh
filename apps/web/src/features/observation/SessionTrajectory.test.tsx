// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { SessionTrajectory } from "./SessionTrajectory";
import { sessionRecords, type NativeEvent } from "./sessionTraceModel";
import { recordElementId } from "./trajectoryPresentation";

const scope = "native:conversation:session";
function event(
  seq: number,
  type: string,
  data: NativeEvent["data"] = {},
): NativeEvent {
  return {
    seq,
    type,
    data,
    time: Date.parse("2026-11-03T00:00:00Z") + seq * 100,
    task_id: "task",
    ownership: "task",
  };
}
afterEach(cleanup);

test("native groups only collapse while messages read inline and one tool expands in place", () => {
  const records = sessionRecords(scope, [
    event(0, "turn/start", { turn: 17 }),
    event(1, "user/message", { content: [{ type: "text", text: "查找文件" }] }),
    event(2, "step/start", { step: 6 }),
    event(3, "tool/call", {
      name: "bash",
      callId: "shell",
      arguments: { command: "pwd" },
    }),
    event(4, "tool/result", {
      message: { source: { callId: "shell" }, content: [] },
    }),
    event(5, "assistant/message", {
      content: [{ type: "text", text: "**文件已找到**" }],
    }),
    event(6, "step/end"),
    event(7, "turn/end", { reason: { kind: "completed" } }),
  ]);
  const onSelect = vi.fn();
  const props = {
    records,
    hasMore: false,
    live: false,
    onSelect,
    renderDetail: () => <p>工具详细结果</p>,
  };
  const view = render(<SessionTrajectory {...props} selectedId={null} />);
  expect(
    screen.getByRole("button", { name: "展开或收起turn: 17" }),
  ).toHaveAttribute("aria-expanded", "true");
  expect(
    screen.getByRole("button", { name: "展开或收起step: 6" }),
  ).toHaveAttribute("aria-expanded", "true");
  expect(
    screen.queryByRole("button", { name: /查看记录：(turn|step):/ }),
  ).toBeNull();
  expect(screen.queryByText("已记录")).toBeNull();
  expect(screen.queryByText("已结束")).toBeNull();
  expect(
    within(screen.getByRole("article", { name: "user/message" })).getByText(
      "查找文件",
    ),
  ).toBeTruthy();
  expect(
    within(
      screen.getByRole("article", { name: "assistant/message" }),
    ).getByText("文件已找到").tagName,
  ).toBe("STRONG");
  const command = screen.getByRole("button", { name: "查看记录：bash" });
  expect(command).toHaveAttribute("aria-expanded", "false");
  expect(within(command).getByText("pwd")).toBeTruthy();
  fireEvent.click(command);
  expect(onSelect).toHaveBeenLastCalledWith(records[3]);
  view.rerender(<SessionTrajectory {...props} selectedId={records[3].id} />);
  expect(screen.getByText("工具详细结果")).toBeTruthy();
  expect(within(command).queryByText("pwd")).toBeNull();
  expect(command).toHaveAttribute("aria-expanded", "true");
  fireEvent.click(command);
  expect(onSelect).toHaveBeenLastCalledWith(null);
  expect(records[3]).toMatchObject({ name: "bash", parentId: `${scope}:2` });
});

test.each([
  ["error", "执行错误"],
  ["max-tokens", "达到输出上限"],
  ["aborted", "已停止"],
  ["interrupted", "执行中断"],
])("keeps the native %s outcome visible", (kind, label) => {
  render(
    <SessionTrajectory
      records={sessionRecords(scope, [
        event(0, "turn/start", { turn: 8 }),
        event(1, "turn/end", { reason: { kind } }),
      ])}
      selectedId={null}
      hasMore={false}
      live={false}
      onSelect={vi.fn()}
    />,
  );
  expect(screen.getByText(label)).toBeTruthy();
  expect(screen.queryByText("已完成")).toBeNull();
  expect(screen.queryByRole("button", { name: /查看记录/ })).toBeNull();
});

test("unloaded, running and missing endings stay distinct", () => {
  const props = {
    records: sessionRecords(scope, [event(0, "turn/start", { turn: 3 })]),
    selectedId: null,
    onSelect: vi.fn(),
  };
  const view = render(<SessionTrajectory {...props} hasMore live={false} />);
  expect(screen.getByText("还有后续记录")).toBeTruthy();
  view.rerender(<SessionTrajectory {...props} hasMore={false} live />);
  expect(screen.getByText("执行中")).toBeTruthy();
  view.rerender(<SessionTrajectory {...props} hasMore={false} live={false} />);
  expect(screen.getByText("未记录结束")).toBeTruthy();
});

test("omits only redundant assistant content and keeps original records intact", () => {
  const records = sessionRecords(scope, [
    event(0, "assistant/message", { content: [] }),
    event(1, "assistant/message", { message: { content: "" } }),
    event(2, "assistant/message", { content: [{ type: "text", text: " \n" }] }),
    event(3, "user/message", { content: [] }),
    event(4, "custom/record", {}),
    event(5, "tool/call", { name: "bash", callId: "empty" }),
    event(6, "tool/result", {
      message: { source: { callId: "empty" }, content: [] },
    }),
    event(7, "turn/start", { turn: 5 }),
    event(8, "turn/end", { reason: { kind: "completed" } }),
  ]);
  const original = structuredClone(records);
  const view = render(
    <SessionTrajectory
      records={records}
      selectedId={null}
      hasMore={false}
      live={false}
      onSelect={vi.fn()}
    />,
  );
  expect(
    screen.queryByRole("article", { name: "assistant/message" }),
  ).toBeNull();
  expect(screen.getByRole("article", { name: "user/message" })).toBeTruthy();
  expect(screen.getByText("custom/record")).toBeTruthy();
  expect(screen.getByRole("button", { name: "查看记录：bash" })).toBeTruthy();
  expect(screen.getByText("turn: 5")).toBeTruthy();
  expect(view.container.querySelector(".session-record-preview")).toBeNull();
  expect(records).toEqual(original);
});

test("keeps interrupted, failed, non-text and unknown assistant content readable", () => {
  const records = sessionRecords(scope, [
    event(0, "assistant/message", { interrupted: true, content: [] }),
    event(1, "assistant/message", { message: { isError: true, content: [] } }),
    event(2, "assistant/message", {
      content: [
        { type: "text", text: "" },
        { type: "image", url: "image.png" },
      ],
    }),
    event(3, "assistant/message", {
      content: [{ type: "plugin-part", text: "" }],
    }),
    event(4, "assistant/message", {}),
    event(5, "assistant/message", { content: null }),
  ]);
  render(
    <SessionTrajectory
      records={records}
      selectedId={null}
      hasMore={false}
      live={false}
      onSelect={vi.fn()}
    />,
  );
  expect(
    screen.getAllByRole("article", { name: "assistant/message" }),
  ).toHaveLength(records.length);
  expect(screen.getByText("输出中断")).toBeTruthy();
  expect(screen.getByText("执行失败")).toBeTruthy();
});

test.each(["toolCall", "tool-call"])(
  "%s reply parts hide only after exact matching calls load, while explicit targets stay visible",
  (type) => {
    const reply = event(0, "assistant/message", {
      message: {
        content: [
          { type: "text", text: "" },
          { type, id: "shell", name: "bash", arguments: {} },
        ],
      },
    });
    const initial = sessionRecords(scope, [reply]);
    const props = { hasMore: false, live: false, onSelect: vi.fn() };
    const view = render(
      <SessionTrajectory {...props} records={initial} selectedId={null} />,
    );
    expect(
      screen.getByRole("article", { name: "assistant/message" }),
    ).toBeTruthy();
    const loaded = sessionRecords(scope, [
      reply,
      event(1, "tool/call", { name: "bash", callId: "shell" }),
    ]);
    view.rerender(
      <SessionTrajectory {...props} records={loaded} selectedId={null} />,
    );
    expect(
      screen.queryByRole("article", { name: "assistant/message" }),
    ).toBeNull();
    view.rerender(
      <SessionTrajectory
        {...props}
        records={loaded}
        selectedId={initial[0].id}
      />,
    );
    expect(
      screen.getByRole("article", { name: "assistant/message" }),
    ).toHaveAttribute("aria-current", "true");
    expect(loaded[0].id).toBe(initial[0].id);
  },
);

test.each([
  { content: [{ type: "tool-call", name: "bash" }] },
  { content: [{ type: "tool-call", id: "different", name: "bash" }] },
  {
    content: [
      { type: "tool-call", id: "shell", name: "bash" },
      { type: "tool-call", id: "not-loaded", name: "read" },
    ],
  },
  {
    content: [
      { type: "tool-call", id: "shell", name: "bash" },
      { type: "text", text: "保留这段说明" },
    ],
  },
  { interrupted: true, content: [{ type: "tool-call", id: "shell" }] },
  { isError: true, content: [{ type: "tool-call", id: "shell" }] },
])(
  "retains tool-call replies with missing identity, content or failures %#",
  (message) => {
    const records = sessionRecords(scope, [
      event(0, "assistant/message", { message }),
      event(1, "tool/call", { name: "bash", callId: "shell" }),
    ]);
    render(
      <SessionTrajectory
        records={records}
        selectedId={null}
        hasMore={false}
        live={false}
        onSelect={vi.fn()}
      />,
    );
    expect(
      screen.getByRole("article", { name: "assistant/message" }),
    ).toBeTruthy();
  },
);

test("deep selection opens old native ancestors and only focuses again for a new navigation action", () => {
  const events = [
    event(0, "turn/start", { turn: 3 }),
    event(1, "step/start", { step: 8 }),
    event(2, "tool/call", { name: "bash", callId: "a" }),
    event(3, "tool/result", { message: { source: { callId: "a" } } }),
    event(4, "step/end"),
    event(5, "turn/end", { reason: { kind: "completed" } }),
    event(6, "turn/start", { turn: 9 }),
    event(7, "step/start", { step: 1 }),
  ];
  const records = sessionRecords(scope, events);
  const props = {
    hasMore: false,
    live: false,
    onSelect: vi.fn(),
    selectedId: `${scope}:2`,
  };
  const view = render(
    <SessionTrajectory {...props} records={records} navigationVersion={1} />,
  );
  const tool = screen.getByRole("button", { name: "查看记录：bash" });
  expect(
    screen.getByRole("button", { name: "展开或收起turn: 3" }),
  ).toHaveAttribute("aria-expanded", "true");
  expect(tool).toHaveFocus();
  const focus = vi.spyOn(tool, "focus");
  view.rerender(
    <SessionTrajectory
      {...props}
      records={sessionRecords(scope, [
        ...events,
        event(8, "assistant/message", { content: "新内容" }),
      ])}
      navigationVersion={1}
    />,
  );
  expect(focus).not.toHaveBeenCalled();
  view.rerender(
    <SessionTrajectory {...props} records={records} navigationVersion={2} />,
  );
  expect(focus).toHaveBeenCalledOnce();
  expect(document.getElementById(recordElementId(`${scope}:2`))).toBe(tool);
});
