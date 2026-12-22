// @vitest-environment jsdom
import {
  fireEvent,
  render,
  screen,
  cleanup,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  traceCategory,
  TraceWaterfall,
  type TraceSpan,
} from "./TraceWaterfall";
beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
});
afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
  vi.useRealTimers();
});
const spans: TraceSpan[] = [
  {
    id: "root",
    parentId: null,
    name: "轮次 1",
    kind: "turn",
    start: 1000,
    end: null,
    state: "open",
  },
  {
    id: "tool",
    parentId: "root",
    name: "bash",
    kind: "tool",
    start: 1100,
    end: null,
    state: "open",
  },
];
it("splits recorded model time and renders unfinished output as a start marker", () => {
  const { container } = render(
    <TraceWaterfall
      spans={[
        {
          id: "done",
          parentId: null,
          name: "Model",
          kind: "model",
          start: 100,
          end: 500,
          firstTokenTime: 200,
          state: "complete",
        },
        {
          id: "live",
          parentId: null,
          name: "Pending",
          kind: "model",
          start: 600,
          end: null,
          state: "open",
        },
      ]}
      live
      running
    />,
  );
  expect(container.querySelector<HTMLElement>(".trace-ttft")?.style.width).toBe(
    "25%",
  );
  const modelTitle = screen
    .getByRole("button", { name: /^Model ·/ })
    .getAttribute("title");
  expect(modelTitle).toContain("TTFT（等待首个 token）：100 ms");
  expect(modelTitle).toContain("decoding（生成内容）：300 ms");
  const marker = container.querySelector<HTMLElement>(
    '[data-kind="model"][data-state="open"] .trace-bar',
  );
  expect(marker?.dataset.marker).toBe("true");
  expect(marker?.style.width).toBe("0%");
});
it("preserves collapse across streamed arrivals and selects original data", () => {
  const props = {
    live: false,
    running: false,
    renderDetail: (s: TraceSpan) => <p>详情 {s.id}</p>,
  };
  const view = render(<TraceWaterfall {...props} spans={spans} />);
  fireEvent.click(screen.getByRole("button", { name: "查看记录：bash" }));
  expect(screen.getByText("详情 tool")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "折叠轮次 1" }));
  view.rerender(
    <TraceWaterfall
      {...props}
      spans={[...spans, { ...spans[1], id: "next", name: "另一个工具" }]}
    />,
  );
  expect(
    screen.queryByRole("button", { name: "查看记录：另一个工具" }),
  ).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "展开轮次 1" }));
  expect(
    screen.getByRole("button", { name: "查看记录：另一个工具" }),
  ).toBeTruthy();
});
it("cleans its clock and stops execution animation while waiting", () => {
  vi.useFakeTimers();
  const view = render(
    <TraceWaterfall spans={spans} live running renderDetail={() => null} />,
  );
  expect(view.container.querySelectorAll("[data-running=true]")).toHaveLength(
    2,
  );
  view.rerender(
    <TraceWaterfall
      spans={spans}
      live
      running={false}
      renderDetail={() => null}
    />,
  );
  expect(view.container.querySelectorAll("[data-running=true]")).toHaveLength(
    0,
  );
  view.unmount();
  expect(vi.getTimerCount()).toBe(0);
});
it("uses display labels while selecting the original span", () => {
  const onSelectSpan = vi.fn();
  render(
    <TraceWaterfall
      spans={spans}
      live={false}
      running={false}
      labelForSpan={(span) => (span.kind === "tool" ? "运行命令" : span.name)}
      onSelectSpan={onSelectSpan}
    />,
  );
  expect(screen.getByText("运行命令")).toBeTruthy();
  expect(screen.getByRole("button", { name: /运行命令 ·/ })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "查看记录：bash" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "查看记录：运行命令" }));
  expect(onSelectSpan).toHaveBeenCalledWith(spans[1]);
  expect(onSelectSpan.mock.calls[0][0]).toBe(spans[1]);
  expect(spans[1].name).toBe("bash");
});
it("selects a record from its whole row exactly once while disclosure stays independent", () => {
  const onSelectSpan = vi.fn();
  render(
    <TraceWaterfall
      spans={spans}
      live={false}
      running={false}
      onSelectSpan={onSelectSpan}
    />,
  );
  const tool = screen.getByRole("button", { name: "查看记录：bash" });
  fireEvent.click(tool.closest(".trace-row")!);
  expect(onSelectSpan).toHaveBeenCalledExactlyOnceWith(spans[1]);
  expect(document.activeElement).toBe(tool);
  onSelectSpan.mockClear();
  fireEvent.click(tool);
  expect(onSelectSpan).toHaveBeenCalledExactlyOnceWith(spans[1]);
  onSelectSpan.mockClear();
  fireEvent.click(screen.getByRole("button", { name: /^bash ·/ }));
  expect(onSelectSpan).toHaveBeenCalledExactlyOnceWith(spans[1]);
  onSelectSpan.mockClear();
  fireEvent.click(screen.getByRole("button", { name: "折叠轮次 1" }));
  expect(onSelectSpan).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "查看记录：bash" })).toBeNull();
});

it("shows task waiting even when question tool has already returned", () => {
  render(
    <TraceWaterfall
      spans={spans.map((s) => ({ ...s, state: "complete", end: 1200 }))}
      live
      running={false}
      statusLabel="等待你的回答"
      renderDetail={() => null}
    />,
  );
  expect(screen.getByText("等待你的回答")).toBeTruthy();
});

it("uses independent running and waiting states on the same time axis", () => {
  const { container } = render(
    <TraceWaterfall
      spans={[
        { ...spans[0], running: false, label: "等待其他智能体" },
        { ...spans[1], running: true },
      ]}
      live
      running={false}
    />,
  );
  expect(container.querySelectorAll('[data-running="true"]')).toHaveLength(1);
  expect(screen.getByRole("button", { name: /bash · 执行中/ })).toBeTruthy();
});

it("classifies source records without inferring types from translated labels", () => {
  const base: TraceSpan = {
    id: "source",
    parentId: null,
    name: "显示名称",
    kind: "event",
    start: 1000,
    end: 1200,
    state: "complete",
  };
  expect(traceCategory({ ...base, kind: "agent" })).toBe("agent");
  expect(traceCategory({ ...base, kind: "tool", name: "skill" })).toBe("skill");
  expect(
    traceCategory({ ...base, kind: "tool", name: "search_knowledge" }),
  ).toBe("knowledge");
  expect(traceCategory({ ...base, kind: "turn" })).toBe("structure");
  expect(traceCategory({ ...base, kind: "step" })).toBe("structure");
  expect(
    traceCategory({ ...base, events: [{ type: "assistant/message" }] }),
  ).toBe("model");
  expect(traceCategory({ ...base, events: [{ type: "llm/retry" }] })).toBe(
    "model",
  );
  expect(traceCategory({ ...base, kind: "tool", name: "plugin_tool" })).toBe(
    "tool",
  );
  expect(
    traceCategory({
      ...base,
      kind: "tool",
      name: "分派任务",
      record: { kind: "tool", name: "start_agent_task" },
    }),
  ).toBe("delegation");
  for (const name of [
    "discover_agents",
    "reuse_agent_task",
    "list_agent_tasks",
    "wait_for_tasks",
    "get_task_result",
  ])
    expect(traceCategory({ ...base, kind: "tool", name })).toBe("delegation");
  expect(
    traceCategory({ ...base, kind: "plugin_record", name: "start_agent_task" }),
  ).toBe("other");
  expect(traceCategory({ ...base, name: "助手回复" })).toBe("other");
});

it("explains only present categories and keeps their selection identities unchanged", () => {
  const onSelectSpan = vi.fn();
  const input: (TraceSpan & { record?: Pick<TraceSpan, "kind" | "name"> })[] = [
    { ...spans[0], kind: "agent", name: "主任务" },
    { ...spans[1], name: "plugin_tool" },
    {
      ...spans[1],
      id: "delegate",
      name: "显示委派名称",
      record: { kind: "tool", name: "start_agent_task" },
    },
    {
      ...spans[1],
      id: "unknown",
      name: "未知扩展记录",
      kind: "extension",
    },
  ];
  render(
    <TraceWaterfall
      spans={input}
      live={false}
      running={false}
      onSelectSpan={onSelectSpan}
    />,
  );
  const legend = screen.getByRole("list", { name: "记录类型" });
  expect(
    within(legend)
      .getAllByRole("listitem")
      .map((item) => item.textContent),
  ).toEqual(["智能体", "工具", "协作", "其他记录"]);
  expect(within(legend).queryByText("模型")).toBeNull();
  const target = screen.getByRole("button", { name: "查看记录：显示委派名称" });
  expect(target.closest("[data-category]")?.getAttribute("data-category")).toBe(
    "delegation",
  );
  fireEvent.click(target);
  expect(onSelectSpan.mock.calls[0][0]).toBe(input[2]);
  expect(input[2].id).toBe("delegate");
  expect(input[2].record?.name).toBe("start_agent_task");
});

it("keeps running, waiting and failure distinct from a tool's category", () => {
  const input: TraceSpan[] = [
    {
      ...spans[1],
      id: "running",
      parentId: null,
      name: "执行工具",
      running: true,
    },
    {
      ...spans[1],
      id: "waiting",
      parentId: null,
      name: "等待工具",
      running: false,
    },
    {
      ...spans[1],
      id: "error",
      parentId: null,
      name: "失败工具",
      state: "error",
      running: true,
      end: 1200,
    },
    {
      ...spans[1],
      id: "incomplete",
      parentId: null,
      name: "中断工具",
      state: "incomplete",
    },
  ];
  const view = render(<TraceWaterfall spans={input} live running={false} />);
  for (const [name, activity] of [
    ["执行工具", "running"],
    ["等待工具", "waiting"],
    ["失败工具", "error"],
    ["中断工具", "incomplete"],
  ]) {
    const row = screen
      .getByRole("button", { name: `查看记录：${name}` })
      .closest(".trace-row");
    expect(row?.getAttribute("data-category")).toBe("tool");
    expect(row?.getAttribute("data-activity")).toBe(activity);
  }
  expect(
    within(screen.getByRole("list", { name: "记录状态" }))
      .getAllByRole("listitem")
      .map((item) => item.textContent),
  ).toEqual(["执行中", "等待中", "失败", "记录不完整"]);
  expect(view.container.querySelectorAll('[data-running="true"]')).toHaveLength(
    1,
  );
  view.rerender(<TraceWaterfall spans={input} live={false} running={false} />);
  expect(
    screen
      .getByRole("button", { name: "查看记录：执行工具" })
      .closest(".trace-row")
      ?.getAttribute("data-activity"),
  ).toBe("incomplete");
  expect(view.container.querySelectorAll('[data-running="true"]')).toHaveLength(
    0,
  );
});
