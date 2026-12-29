// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { useEffect, useState } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { ConversationDetails } from "./ConversationDetails";
import {
  ConversationDetailsProvider,
  useConversationDetailsContext,
} from "./ConversationDetailsContext";
import { ChartScopeControl } from "./ChartScopeControl";
import { useDetails } from "./detailsStore";
import { useAgentGraph, useTaskObservation } from "./hooks";
import { useSessionTrace } from "./useSessionTrace";
import type { AgentGraph, Call, TaskDetail } from "./model";
import type {
  NativeEvent,
  SessionHistory,
  SessionTask,
} from "./sessionTraceModel";

vi.mock("./hooks", () => ({
  useAgentGraph: vi.fn(),
  useTaskObservation: vi.fn(),
}));
vi.mock("./useSessionTrace", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./useSessionTrace")>()),
  useSessionTrace: vi.fn(),
}));
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
let admin = false;
vi.mock("@/features/auth/useAuth", () => ({
  useAuth: () => ({ me: { data: { is_superuser: admin } } }),
}));
const first: Call = {
  kind: "chat",
  id: "z-first",
  root_id: "z-first",
  parent_id: null,
  conversation_id: "conversation",
  session_id: "main",
  session_legacy: false,
  agent_id: null,
  version_id: "v1",
  name: "规划者",
  prompt: "第一项请求",
  status: "succeeded",
  activity: "succeeded",
  worker_attached: false,
  created_at: "2026-11-03T01:00:00Z",
  finished_at: "2026-11-03T01:00:10Z",
  error: null,
  sandbox_requested: false,
  revision: 1,
};
const second: Call = {
  ...first,
  id: "a-second",
  root_id: "a-second",
  prompt: "第二项请求",
};
const child: Call = {
  ...first,
  kind: "child",
  id: "child",
  root_id: first.id,
  parent_id: first.id,
  session_id: "child-session",
  name: "审阅者",
  prompt: "协作核对",
};
function event(
  seq: number,
  type: string,
  data: NativeEvent["data"],
  taskId = first.id,
): NativeEvent {
  return {
    seq,
    type,
    data,
    task_id: taskId,
    ownership: "task",
    time: Date.parse(first.created_at) + seq * 100,
  };
}
const rootEvents = [
  event(100, "turn/start", { turn: 17 }),
  event(101, "step/start", { step: 1 }),
  event(102, "tool/call", {
    name: "bash",
    callId: "unrelated-shell",
    arguments: { command: "WRONG_COMMAND" },
  }),
  event(103, "tool/result", {
    message: {
      source: { callId: "unrelated-shell" },
      content: [{ type: "text", text: "WRONG_RESULT" }],
    },
  }),
  event(350, "tool/call", {
    name: "bash",
    callId: "target-shell",
    arguments: { command: "EXACT_COMMAND" },
  }),
  event(351, "tool/result", {
    message: {
      source: { callId: "target-shell" },
      content: [{ type: "text", text: "EXACT_RESULT" }],
    },
  }),
  event(352, "tool/call", {
    name: "start_agent_task",
    callId: "delegate",
    arguments: { task: "协作核对" },
  }),
  event(353, "tool/result", {
    message: {
      source: { callId: "delegate" },
      content: [{ type: "text", text: '{"task_id":"child"}' }],
    },
  }),
  event(354, "step/end", {}),
  event(355, "turn/end", { reason: { kind: "completed" } }),
];
function metadata(call: Call, ordinal: number): SessionTask {
  return {
    id: call.id,
    ordinal,
    prompt: call.prompt,
    status: call.status,
    start_seq: call.parent_id ? 0 : 100,
    end_seq: 900,
    parent_id: call.parent_id,
    root_id: call.root_id,
    created_at: call.created_at,
    finished_at: call.finished_at ?? null,
    management_hidden: false,
  };
}
let graph: AgentGraph;
let pages: Record<string, SessionHistory>;
let paged = false;
let priorEvents: NativeEvent[] = [];
let taskOverrides: Record<string, Partial<TaskDetail>>;
const more = vi.fn();
const owners = { mount: vi.fn(), unmount: vi.fn() };
const clients: QueryClient[] = [];
const originalScrollIntoView = HTMLElement.prototype.scrollIntoView;
function useMockSessionTrace(taskId: string | null) {
  useEffect(() => {
    owners.mount();
    return () => {
      owners.unmount();
    };
  }, []);
  const [loaded, setLoaded] = useState<string[]>([]);
  const [contextTasks, setContextTasks] = useState<string[]>([]);
  const page = taskId ? (pages[taskId] ?? null) : null;
  const partial = paged && taskId === first.id && !loaded.includes(first.id);
  return {
    taskId,
    data: page
      ? { ...page, events: partial ? page.events.slice(0, 4) : page.events }
      : null,
    loading: false,
    error: undefined,
    hasMore: partial,
    context: taskId && contextTasks.includes(taskId) ? priorEvents : [],
    contextLoading: false,
    contextMore: false,
    contextLoaded: !!taskId && contextTasks.includes(taskId),
    loadMore: () => {
      more(taskId);
      if (taskId) setLoaded((previous) => [...previous, taskId]);
    },
    loadContext: () => {
      if (taskId) setContextTasks((previous) => [...previous, taskId]);
    },
    retry: vi.fn(),
  };
}
beforeEach(() => {
  admin = false;
  paged = false;
  priorEvents = [];
  taskOverrides = {};
  HTMLElement.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: true })),
  );
  graph = { calls: [second, child, first], nodes: [], edges: [] };
  const tasks = [metadata(first, 4), metadata(second, 8)];
  const base = {
    legacy: false,
    conversation_id: "conversation",
    tasks,
    next_after: 899,
    has_more: false,
    available: true,
  };
  pages = {
    [first.id]: { ...base, session_id: "main", events: rootEvents },
    [second.id]: {
      ...base,
      session_id: "main",
      events: [
        event(800, "turn/start", { turn: 20 }, second.id),
        event(801, "step/start", { step: 1 }, second.id),
        event(
          802,
          "assistant/message",
          { content: [{ type: "text", text: "第二项原生记录" }] },
          second.id,
        ),
      ],
    },
    [child.id]: {
      ...base,
      session_id: "child-session",
      tasks: [metadata(child, 1)],
      events: [
        event(0, "turn/start", { turn: 1 }, child.id),
        event(1, "step/start", { step: 1 }, child.id),
        event(
          2,
          "tool/call",
          {
            name: "read",
            callId: "target-shell",
            arguments: { path: "/child-only" },
          },
          child.id,
        ),
      ],
    },
  };
  vi.mocked(useAgentGraph).mockImplementation(() => ({
    data: graph,
    connection: "live",
    retry: vi.fn(),
  }));
  vi.mocked(useTaskObservation).mockImplementation((id) => ({
    data: {
      ...graph.calls.find((call) => call.id === id)!,
      messages: [],
      actions: [],
      notices: [],
      artifacts: [],
      waiting_for: [],
      ...taskOverrides[id],
    },
    connection: "done",
    history: [],
    available: true,
    retry: vi.fn(),
  }));
  vi.mocked(useSessionTrace).mockImplementation(useMockSessionTrace);
  vi.mocked(platformRequest).mockImplementation(async (path) => {
    if (path.includes("effective-prompt"))
      return {
        available: true,
        snapshot: {
          captured_at: first.created_at,
          task_id: path.split("/")[2],
          session_id: "session",
          model: "model",
          boundary: "pydantic-ai-request",
          input: {
            system: null,
            messages: [
              {
                role: "system",
                content: [{ type: "text", text: "ADMIN_INSTRUCTION" }],
              },
            ],
            tools: [],
          },
        },
      };
    if (path.includes("session-history")) return pages[first.id];
    const id = path.split("/")[2];
    return {
      events: pages[id].events.map((item) => ({
        ...item,
        id: `${id}:${item.seq}`,
      })),
      next_after: 899,
      has_more: false,
      log_available: true,
    };
  });
  useDetails.getState().reset();
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.resetAllMocks();
  vi.unstubAllGlobals();
  useDetails.getState().reset();
  HTMLElement.prototype.scrollIntoView = originalScrollIntoView;
});
function mount(
  target: Parameters<ReturnType<typeof useDetails.getState>["show"]>[0] = {
    conversationId: "conversation",
  },
  readOnly = true,
) {
  useDetails.getState().show(target);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  const content = () => (
    <QueryClientProvider client={client}>
      <ConversationDetailsProvider conversationId="conversation" enabled>
        <ConversationDetails
          conversationId="conversation"
          readOnly={readOnly}
        />
      </ConversationDetailsProvider>
    </QueryClientProvider>
  );
  const view = render(content());
  return { ...view, refresh: () => view.rerender(content()) };
}
function tab(name: string) {
  fireEvent.mouseDown(screen.getByRole("tab", { name }), {
    button: 0,
    ctrlKey: false,
  });
}
function onlyFirstRoot() {
  graph = {
    ...graph,
    calls: graph.calls.filter((call) => call.root_id === first.id),
  };
}
function setChartScope(label: string, value: string) {
  fireEvent.click(
    within(screen.getByRole("radiogroup", { name: label })).getByRole("radio", {
      name: value,
    }),
  );
}
function addGraphIdentities() {
  graph = {
    ...graph,
    nodes: [
      {
        id: "main-agent",
        name: first.name,
        agent_id: null,
        task_ids: [second.id, first.id],
        version_ids: ["v1"],
        call_count: 2,
        active_count: 0,
        status_counts: { succeeded: 2 },
        activity_counts: { succeeded: 2 },
      },
      {
        id: "child-agent",
        name: child.name,
        agent_id: null,
        task_ids: [child.id],
        version_ids: ["v1"],
        call_count: 1,
        active_count: 0,
        status_counts: { succeeded: 1 },
        activity_counts: { succeeded: 1 },
      },
    ],
    edges: [
      {
        id: "delegation",
        source: "main-agent",
        target: "child-agent",
        kind: "call",
        task_ids: [child.id],
        call_count: 1,
        active_count: 0,
        status_counts: { succeeded: 1 },
      },
    ],
  };
}

test("all current Gantt rows show inline details and closing them keeps the chart and request in place", async () => {
  onlyFirstRoot();
  graph = { ...graph, calls: [first] };
  const entries: [string, NativeEvent["data"]][] = [
    ["turn/start", { turn: 1 }],
    ["step/start", { turn: 1, step: 1 }],
    ["user/message", { content: [{ type: "text", text: "INLINE_INPUT" }] }],
    [
      "assistant/message",
      {
        turn: 1,
        step: 1,
        message: { content: [{ type: "text", text: "INLINE_REPLY" }] },
      },
    ],
    [
      "tool/call",
      {
        callId: "inline-tool",
        name: "bash",
        arguments: { command: "INLINE_COMMAND" },
      },
    ],
    [
      "tool/result",
      {
        message: {
          source: { callId: "inline-tool" },
          content: [{ type: "text", text: "INLINE_RESULT" }],
        },
      },
    ],
    ["step/end", { turn: 1, step: 1 }],
    ["step/start", { turn: 1, step: 2 }],
    ["user/message", { content: [{ type: "text", text: "LATER_INPUT" }] }],
    [
      "assistant/message",
      {
        turn: 1,
        step: 2,
        message: { content: [{ type: "text", text: "LATER_REPLY" }] },
      },
    ],
    ["step/end", { turn: 1, step: 2 }],
    ["turn/end", { turn: 1, reason: { kind: "completed" } }],
  ];
  pages[first.id] = {
    ...pages[first.id],
    events: entries.map(([type, data], index) => ({
      ...event(100 + index, type, data),
      time: Date.parse(first.created_at) + (index + 1) * 100,
    })),
  };
  mount();
  await screen.findByRole("group", { name: "当前请求" });
  tab("甘特图");
  expect(screen.queryByRole("region", { name: "执行记录详情" })).toBeNull();
  await screen.findByRole("button", { name: "查看记录：创建任务" });
  const chart = screen.getByRole("region", { name: "请求 4 甘特图" });
  for (const [name, content] of [
    ["创建任务", "INLINE_INPUT"],
    ["Model", "Duration"],
    ["bash", "INLINE_RESULT"],
    ["Input", "LATER_INPUT"],
    ["结束处理", "结束处理"],
  ]) {
    const button = within(chart).getAllByRole("button", {
      name: `查看记录：${name}`,
    })[0];
    fireEvent.click(button.closest(".trace-row")!);
    const detail = await screen.findByRole("region", { name: "执行记录详情" });
    expect(detail).toHaveTextContent(content);
    if (name === "Input")
      expect(within(detail).getByText(/^记录时间/)).toBeTruthy();
    expect(screen.getByRole("tab", { name: "甘特图" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
      "第一项请求",
    );
    fireEvent.click(screen.getByRole("button", { name: "关闭执行记录详情" }));
    expect(screen.queryByRole("region", { name: "执行记录详情" })).toBeNull();
    expect(button).toHaveFocus();
  }
  fireEvent.click(screen.getByRole("button", { name: "收起执行记录：规划者" }));
  expect(
    screen.queryByRole("button", { name: "查看记录：创建任务" }),
  ).toBeNull();
  tab("执行过程");
  tab("甘特图");
  expect(
    await screen.findByRole("button", { name: "查看记录：创建任务" }),
  ).toBeTruthy();
});

test("whole-conversation Gantt groups native requests in order, lazily reads exact historical tools and leaves the latest process in place", async () => {
  mount();
  await screen.findByText("第二项原生记录");
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([path]) => path.includes("/history?")),
  ).toBe(false);
  tab("甘特图");
  expect(screen.queryByRole("region", { name: "请求 4 甘特图" })).toBeNull();
  setChartScope("甘特图范围", "整个会话");
  const chart = screen.getByRole("region", { name: "会话甘特图" });
  expect(
    within(chart)
      .getAllByRole("region")
      .filter((item) =>
        /请求 \d+ 甘特图/.test(item.getAttribute("aria-label") ?? ""),
      )
      .map((item) => item.getAttribute("aria-label")),
  ).toEqual(["请求 4 甘特图", "请求 8 甘特图"]);
  const historical = screen.getByRole("region", { name: "请求 4 甘特图" });
  await within(historical).findAllByRole("button", { name: "查看记录：bash" });
  const sourceTool = within(historical).getAllByRole("button", {
    name: "查看记录：bash",
  })[1];
  sourceTool.focus();
  fireEvent.click(sourceTool);
  const detail = await screen.findByRole("region", { name: "历史任务详情" });
  expect(detail).toHaveTextContent("EXACT_COMMAND");
  expect(detail).toHaveTextContent("EXACT_RESULT");
  expect(detail).not.toHaveTextContent("WRONG_RESULT");
  expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
    "第二项请求",
  );
  expect(screen.getByRole("tab", { name: "甘特图" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(
    vi
      .mocked(useSessionTrace)
      .mock.calls.some(([id]) => id === first.id || id === child.id),
  ).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "关闭历史任务详情" }));
  expect(sourceTool).toHaveFocus();
  setChartScope("甘特图范围", "当前请求");
  expect(screen.queryByRole("region", { name: "历史任务详情" })).toBeNull();
  expect(screen.queryByRole("region", { name: "请求 4 甘特图" })).toBeNull();
  tab("执行过程");
  expect(screen.getByText("第二项原生记录")).toBeTruthy();
});

test("Gantt and relation ranges remain independent and historical associations never replace the latest request", async () => {
  addGraphIdentities();
  mount();
  await screen.findByText("第二项原生记录");
  tab("甘特图");
  setChartScope("甘特图范围", "整个会话");
  tab("协作关系");
  expect(
    within(screen.getByRole("radiogroup", { name: "协作关系范围" })).getByRole(
      "radio",
      { name: "当前请求" },
    ),
  ).toHaveAttribute("aria-checked", "true");
  expect(
    screen.getByRole("button", { name: /^规划者，1 个任务/ }),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: /^审阅者，/ })).toBeNull();
  setChartScope("协作关系范围", "整个会话");
  expect(
    screen.getByRole("button", { name: /^审阅者，1 个任务/ }),
  ).toBeTruthy();
  const sourceNode = screen.getByRole("button", { name: /^规划者，2 个任务/ });
  sourceNode.focus();
  fireEvent.click(sourceNode);
  expect(
    screen
      .getByRole("region", { name: "关系详情" })
      .contains(document.activeElement),
  ).toBe(true);
  const tasks = screen.getByRole("region", { name: "任务内容" });
  expect(
    within(tasks)
      .getAllByText(/请求 [48] · 规划者/)
      .map((item) => item.textContent),
  ).toEqual([
    expect.stringContaining("请求 4"),
    expect.stringContaining("请求 8"),
  ]);
  fireEvent.click(within(tasks).getByText("请求 4 · 规划者"));
  expect(
    within(
      within(tasks).getByText("请求 4 · 规划者").closest("details")!,
    ).getByRole("region", { name: "任务输入" }),
  ).toHaveTextContent("第一项请求");
  expect(screen.queryByRole("region", { name: "历史任务详情" })).toBeNull();
  expect(screen.getByRole("tab", { name: "协作关系" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
    "第二项请求",
  );
  fireEvent.click(screen.getByRole("button", { name: "关闭关系详情" }));
  expect(sourceNode).toHaveFocus();
  tab("甘特图");
  expect(
    within(screen.getByRole("radiogroup", { name: "甘特图范围" })).getByRole(
      "radio",
      { name: "整个会话" },
    ),
  ).toHaveAttribute("aria-checked", "true");
  setChartScope("甘特图范围", "当前请求");
  // Clicking the selected option cannot clear a required range.
  setChartScope("甘特图范围", "当前请求");
  expect(
    within(screen.getByRole("radiogroup", { name: "甘特图范围" })).getByRole(
      "radio",
      { name: "当前请求" },
    ),
  ).toHaveAttribute("aria-checked", "true");
  tab("协作关系");
  expect(
    within(screen.getByRole("radiogroup", { name: "协作关系范围" })).getByRole(
      "radio",
      { name: "整个会话" },
    ),
  ).toHaveAttribute("aria-checked", "true");
  expect(
    screen.getByRole("button", { name: /^规划者，2 个任务/ }),
  ).toBeTruthy();
  tab("执行过程");
  expect(screen.getByText("第二项原生记录")).toBeTruthy();
});

test("switching conversations resets chart ranges without starting closed-pane reads", () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  function ScopeProbe({ id }: { id: string }) {
    const details = useConversationDetailsContext(id);
    return (
      <>
        <ChartScopeControl
          label="甘特图范围"
          value={details.chartScopes.waterfall}
          onChange={(scope) => details.changeChartScope("waterfall", scope)}
        />
        <ChartScopeControl
          label="协作关系范围"
          value={details.chartScopes.relations}
          onChange={(scope) => details.changeChartScope("relations", scope)}
        />
      </>
    );
  }
  const content = (id: string) => (
    <QueryClientProvider client={client}>
      <ConversationDetailsProvider conversationId={id} enabled={false}>
        <ScopeProbe id={id} />
      </ConversationDetailsProvider>
    </QueryClientProvider>
  );
  const view = render(content("conversation"));
  setChartScope("甘特图范围", "整个会话");
  setChartScope("协作关系范围", "整个会话");
  view.rerender(content("another-conversation"));
  for (const label of ["甘特图范围", "协作关系范围"]) {
    expect(
      within(screen.getByRole("radiogroup", { name: label })).getByRole(
        "radio",
        { name: "当前请求" },
      ),
    ).toHaveAttribute("aria-checked", "true");
  }
  setChartScope("协作关系范围", "整个会话");
  view.rerender(content("conversation"));
  for (const label of ["甘特图范围", "协作关系范围"]) {
    expect(
      within(screen.getByRole("radiogroup", { name: label })).getByRole(
        "radio",
        { name: "当前请求" },
      ),
    ).toHaveAttribute("aria-checked", "true");
  }
  expect(platformRequest).not.toHaveBeenCalled();
});

test("shows only the canonical latest request and follows new admissions without request navigation", async () => {
  const view = mount();
  await waitFor(() =>
    expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
      "第二项请求",
    ),
  );
  expect(screen.queryByRole("combobox", { name: "当前请求" })).toBeNull();
  expect(screen.queryByRole("button", { name: "上一个请求" })).toBeNull();
  expect(screen.queryByRole("button", { name: "下一个请求" })).toBeNull();
  expect(screen.getAllByRole("tab").map((item) => item.textContent)).toEqual([
    "执行过程",
    "提示词",
    "甘特图",
    "协作关系",
  ]);
  tab("甘特图");
  setChartScope("甘特图范围", "整个会话");
  const third = {
    ...second,
    id: "third",
    root_id: "third",
    prompt: "第三项请求",
    created_at: "2026-11-03T02:00:00Z",
  };
  graph = { ...graph, calls: [...graph.calls, third] };
  pages[first.id] = {
    ...pages[first.id],
    tasks: [...pages[first.id].tasks, metadata(third, 9)],
  };
  pages[third.id] = { ...pages[second.id], tasks: pages[first.id].tasks };
  view.refresh();
  await waitFor(() =>
    expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
      "第三项请求",
    ),
  );
  expect(screen.queryByRole("navigation", { name: "对话请求" })).toBeNull();
  expect(screen.queryByRole("region", { name: "请求结果" })).toBeNull();
  expect(screen.getByRole("region", { name: "请求 9 甘特图" })).toBeTruthy();
  expect(
    within(screen.getByRole("radiogroup", { name: "甘特图范围" })).getByRole(
      "radio",
      { name: "整个会话" },
    ),
  ).toHaveAttribute("aria-checked", "true");
});

test("prior execution is revealed separately without switching away from the latest request", async () => {
  priorEvents = rootEvents;
  pages[second.id] = {
    ...pages[second.id],
    tasks: [metadata(first, 4), { ...metadata(second, 8), start_seq: 800 }],
  };
  mount();
  expect(await screen.findByText("第二项原生记录")).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: "查看记录：start_agent_task" }),
  ).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "之前的记录" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "查看记录：start_agent_task" }),
  );
  expect(await screen.findByText('{"task_id":"child"}')).toBeTruthy();
  expect(screen.queryByRole("button", { name: "查看关联任务" })).toBeNull();
  expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
    "第二项请求",
  );
  const current = screen.getByRole("region", { name: "当前请求的执行记录" });
  expect(within(current).getByText("第二项原生记录")).toBeTruthy();
  expect(
    within(current).queryByRole("button", {
      name: "查看记录：start_agent_task",
    }),
  ).toBeNull();
});

test.each([
  { start: 3, stale: false },
  { start: 100, stale: false },
  { start: 3, stale: true },
])(
  "the latest trace reuses only a current order page (start $start, stale $stale)",
  async ({ start, stale }) => {
    const trace =
      await vi.importActual<typeof import("./useSessionTrace")>(
        "./useSessionTrace",
      );
    vi.mocked(useSessionTrace).mockImplementation(trace.useSessionTrace);
    const history = pages[second.id];
    const tasks = [
      { ...metadata(first, 1), start_seq: 0, end_seq: start },
      { ...metadata(second, 2), start_seq: start, end_seq: start + 3 },
    ];
    const events = history.events.map((item, i) => ({
      ...item,
      seq: start + i,
    }));
    vi.mocked(platformRequest).mockImplementation(async (path) => {
      if (stale && path.startsWith(`/tasks/${first.id}/`))
        return {
          ...history,
          tasks: [tasks[0], { ...tasks[1], status: "running", end_seq: null }],
          events: [],
          next_after: start - 1,
        };
      const params = new URL(path, "http://localhost").searchParams;
      const after = Number(params.get("after"));
      const end = Math.min(after + Number(params.get("limit")), start + 2);
      return {
        ...history,
        tasks,
        events: events.filter((e) => e.seq > after && e.seq <= end),
        next_after: end,
        has_more: end < start + 2,
      };
    });
    mount();
    await screen.findByText("第二项原生记录");
    expect(vi.mocked(platformRequest).mock.calls.map(([path]) => path)).toEqual(
      [
        `/tasks/${first.id}/session-history?after=-1&limit=100`,
        ...(stale
          ? [`/tasks/${second.id}/session-history?after=-1&limit=100`]
          : []),
        ...(start === 100
          ? [`/tasks/${second.id}/session-history?after=99&limit=200`]
          : []),
      ],
    );
  },
);

test("a failed order read never guesses the latest request and can recover explicitly", async () => {
  const request = vi.mocked(platformRequest).getMockImplementation()!;
  vi.mocked(platformRequest).mockRejectedValue(new Error("ORDER_UNAVAILABLE"));
  mount();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "ORDER_UNAVAILABLE",
  );
  expect(screen.queryByRole("group", { name: "当前请求" })).toBeNull();
  expect(screen.queryByText("EXACT_RESULT")).toBeNull();
  vi.mocked(platformRequest).mockImplementation(request);
  fireEvent.click(screen.getByRole("button", { name: "重新读取最新请求" }));
  await waitFor(() =>
    expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
      "第二项请求",
    ),
  );
});

test("seeks the exact paged tool ID, expands inputs and results, and repeated navigation focuses again", async () => {
  onlyFirstRoot();
  paged = true;
  mount({
    conversationId: "conversation",
    taskId: first.id,
    toolCallId: "target-shell",
  });
  expect(await screen.findByText("EXACT_RESULT")).toBeTruthy();
  expect(more).toHaveBeenCalledWith(first.id);
  const selected = screen
    .getAllByRole("button", { name: "查看记录：bash" })
    .find((item) => item.getAttribute("aria-expanded") === "true")!;
  await waitFor(() => expect(selected).toHaveFocus());
  expect(
    screen.getByRole("region", { name: "所选记录详情" }),
  ).toHaveTextContent("EXACT_COMMAND");
  expect(screen.queryByText("WRONG_RESULT")).toBeNull();
  const focus = vi.spyOn(selected, "focus");
  act(() =>
    useDetails.getState().show({
      conversationId: "conversation",
      taskId: first.id,
      toolCallId: "target-shell",
    }),
  );
  await waitFor(() => expect(focus).toHaveBeenCalled());
  expect(screen.getByRole("tab", { name: "执行过程" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
});

test("stopping a branch follows active descendants, not reuse or wait links", async () => {
  const active = {
    ...child,
    status: "running",
    activity: "executing",
    finished_at: null,
  };
  graph = {
    ...graph,
    calls: [
      { ...first, status: "running" },
      { ...active, reused_tasks: ["stock"], waiting_for: ["freight"] },
      { ...active, id: "stock", name: "库存" },
      { ...active, id: "freight", name: "运费" },
      { ...active, id: "price", name: "核价", parent_id: child.id },
      { ...active, id: "tax", name: "税额", parent_id: "price" },
      {
        ...active,
        id: "quote",
        name: "报价",
        status: "waiting",
        waiting_for: ["tax"],
        reused_tasks: ["tax"],
      },
      { ...active, id: "budget", name: "预算", reused_tasks: ["price"] },
      { ...child, id: "done", name: "已交付", parent_id: child.id },
      { ...child, id: "past", name: "已结束", reused_tasks: ["price"] },
    ],
  };
  const view = mount(
    { conversationId: "conversation", taskId: child.id },
    false,
  );
  const trigger = await screen.findByRole("button", { name: "停止分支" });
  fireEvent.click(trigger);
  const dialog = screen.getByRole("alertdialog");
  expect(dialog).toHaveTextContent("将停止审阅者、核价、税额");
  expect(dialog).toHaveTextContent("库存、运费不受此次停止影响");
  expect(dialog).toHaveTextContent("报价（正在等待）、预算（已申请复用）");
  expect(dialog).not.toHaveTextContent(/已交付|已结束|报价（已申请复用）/);
  graph = {
    ...graph,
    calls: [
      ...graph.calls,
      { ...active, id: "new", name: "采购", parent_id: child.id },
    ],
  };
  view.refresh();
  expect(dialog).toHaveTextContent("将停止审阅者、核价、采购、税额");
  fireEvent.click(screen.getByRole("button", { name: "继续执行" }));
  expect(platformRequest).not.toHaveBeenCalledWith(
    expect.any(String),
    "POST",
    expect.anything(),
  );
  fireEvent.click(trigger);
  vi.mocked(platformRequest).mockResolvedValueOnce({ status: "cancelling" });
  fireEvent.click(screen.getByRole("button", { name: "确认停止" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(platformRequest).toHaveBeenCalledWith(
    "/conversations/conversation/stop",
    "POST",
    { task_id: child.id },
  );
  expect(trigger).toBeDisabled();
});

test("a failed stop keeps the confirmation open and distinguishes tasks of the same agent", async () => {
  const active = {
    ...child,
    status: "running",
    activity: "executing",
    finished_at: null,
  };
  graph = {
    ...graph,
    calls: [
      { ...first, status: "running" },
      { ...active, reused_tasks: ["other"] },
      { ...active, id: "other", prompt: "核对库存" },
    ],
  };
  const view = mount(
    { conversationId: "conversation", taskId: child.id },
    false,
  );
  fireEvent.click(await screen.findByRole("button", { name: "停止分支" }));
  const dialog = screen.getByRole("alertdialog");
  expect(dialog).toHaveTextContent("将停止审阅者「协作核对」。");
  expect(dialog).toHaveTextContent("审阅者「核对库存」不受此次停止影响。");
  vi.mocked(platformRequest).mockRejectedValueOnce(new Error("暂时无法停止"));
  fireEvent.click(screen.getByRole("button", { name: "确认停止" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(
    "暂时无法停止",
  );
  expect(screen.getByRole("button", { name: "确认停止" })).toBeEnabled();
  graph = { ...graph, calls: [{ ...first, status: "running" }, child] };
  view.refresh();
  expect(screen.queryByRole("alertdialog")).toBeNull();
  expect(screen.queryByRole("button", { name: "停止分支" })).toBeNull();
});

test("read-only viewers cannot stop a live branch", async () => {
  graph = {
    ...graph,
    calls: [
      { ...first, status: "running" },
      { ...child, status: "running" },
    ],
  };
  mount({ conversationId: "conversation", taskId: child.id });
  await screen.findByText("协作核对");
  expect(screen.queryByRole("button", { name: "停止分支" })).toBeNull();
});

test("agent tabs select their own process and prompt while preserving the active view", async () => {
  onlyFirstRoot();
  addGraphIdentities();
  mount();
  await screen.findByRole("button", { name: "查看记录：start_agent_task" });
  const selectAgent = (name: string) =>
    fireEvent.click(
      within(screen.getByRole("radiogroup", { name: "查看智能体" })).getByRole(
        "radio",
        { name },
      ),
    );
  selectAgent("审阅者");
  expect(
    await screen.findByRole("button", { name: "查看记录：read" }),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: "返回上级请求" })).toBeNull();
  expect(screen.queryByRole("button", { name: "查看记录：bash" })).toBeNull();
  tab("提示词");
  await waitFor(() =>
    expect(platformRequest).toHaveBeenCalledWith(
      `/tasks/${child.id}/effective-prompt`,
      "GET",
      undefined,
      expect.any(AbortSignal),
    ),
  );
  selectAgent("规划者");
  expect(screen.getByRole("tab", { name: "提示词" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await waitFor(() =>
    expect(platformRequest).toHaveBeenCalledWith(
      `/tasks/${first.id}/effective-prompt`,
      "GET",
      undefined,
      expect.any(AbortSignal),
    ),
  );
  selectAgent("审阅者");
  expect(screen.getByRole("tab", { name: "提示词" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
    "协作核对",
  );
});

test("a child has its own Session and agent tabs restore the selected parent tool record", async () => {
  onlyFirstRoot();
  addGraphIdentities();
  mount({
    conversationId: "conversation",
    taskId: first.id,
    toolCallId: "delegate",
  });
  fireEvent.click(await screen.findByRole("button", { name: "查看关联任务" }));
  await screen.findByRole("button", { name: "查看记录：read" });
  expect(screen.queryByRole("button", { name: "返回上级请求" })).toBeNull();
  expect(screen.queryByRole("button", { name: "上一个请求" })).toBeNull();
  expect(screen.queryByText("EXACT_RESULT")).toBeNull();
  expect(screen.getByRole("button", { name: "查看记录：read" })).toBeTruthy();
  fireEvent.click(
    within(screen.getByRole("radiogroup", { name: "查看智能体" })).getByRole(
      "radio",
      { name: "规划者" },
    ),
  );
  const parent = await screen.findByRole("button", {
    name: "查看记录：start_agent_task",
  });
  expect(parent).toHaveAttribute("aria-expanded", "true");
  expect(parent).toHaveFocus();
  expect(
    screen.getByRole("region", { name: "所选记录详情" }),
  ).toHaveTextContent("协作核对");
});

test("all views follow the latest request and nonadmins can read their prompt contents", async () => {
  onlyFirstRoot();
  const view = mount({ conversationId: "conversation", taskId: first.id });
  await screen.findByRole("tab", { name: "提示词" });
  tab("提示词");
  expect(screen.queryByText("仅管理员可查看提示词。")).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: "全部展开" }));
  expect(await screen.findByText('"ADMIN_INSTRUCTION"')).toBeTruthy();
  expect(screen.queryByText(/最近一次 DSH llm\/stream 输入/)).toBeNull();
  expect(platformRequest).toHaveBeenCalledWith(
    `/tasks/${first.id}/effective-prompt`,
    "GET",
    undefined,
    expect.any(AbortSignal),
  );
  graph = { ...graph, calls: [...graph.calls, second] };
  view.refresh();
  await waitFor(() =>
    expect(platformRequest).toHaveBeenCalledWith(
      `/tasks/${second.id}/effective-prompt`,
      "GET",
      undefined,
      expect.any(AbortSignal),
    ),
  );
  expect(screen.getByRole("tab", { name: "提示词" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  tab("协作关系");
  expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
    "第二项请求",
  );
});

test("the open prompt view automatically reads final input when the graph reports completion", async () => {
  admin = true;
  onlyFirstRoot();
  graph = {
    ...graph,
    calls: graph.calls.map((call) => ({
      ...call,
      status: "running",
      activity: "executing",
    })),
  };
  const read = vi.mocked(platformRequest).getMockImplementation()!;
  vi.mocked(platformRequest).mockImplementation(async (...args) => {
    const value = await read(...args);
    if (!args[0].includes("effective-prompt")) return value;
    const content =
      graph.calls[0].status === "running" ? "EARLY_INPUT" : "FINAL_INPUT";
    return {
      available: true,
      snapshot: {
        captured_at: first.created_at,
        task_id: first.id,
        session_id: "session",
        model: "model",
        boundary: "pydantic-ai-request",
        input: {
          system: null,
          messages: [{ role: "user", content }],
          tools: [],
        },
      },
    };
  });
  const view = mount();
  await screen.findByRole("tab", { name: "提示词" });
  tab("提示词");
  fireEvent.click(await screen.findByRole("button", { name: "全部展开" }));
  const tree = screen.getByRole("tree");
  expect(tree).toHaveTextContent("EARLY_INPUT");
  graph = {
    ...graph,
    calls: graph.calls.map((call) => ({
      ...call,
      status: "succeeded",
      activity: "succeeded",
    })),
  };
  view.refresh();
  await waitFor(() => expect(tree).toHaveTextContent("FINAL_INPUT"));
  expect(screen.getByRole("tree")).toBe(tree);
  expect(screen.queryByText("正在读取模型输入…")).toBeNull();
});

test("a stale historical request or child target cannot replace the latest request", async () => {
  mount({ conversationId: "conversation", taskId: first.id });
  await waitFor(() =>
    expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
      "第二项请求",
    ),
  );
  act(() =>
    useDetails
      .getState()
      .show({ conversationId: "conversation", taskId: child.id }),
  );
  await waitFor(() =>
    expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
      "第二项请求",
    ),
  );
  expect(screen.queryByRole("button", { name: "返回上级请求" })).toBeNull();
  expect(
    vi
      .mocked(useSessionTrace)
      .mock.calls.some(([id]) => id === first.id || id === child.id),
  ).toBe(false);
});

test("an unavailable explicit Task stays unavailable rather than selecting a different request", async () => {
  mount({
    conversationId: "conversation",
    taskId: "foreign-task",
    toolCallId: "target-shell",
  });
  expect(await screen.findByText("所选请求不在当前对话中")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "查看记录：bash" })).toBeNull();
  expect(vi.mocked(useSessionTrace).mock.calls.at(-1)?.[0]).toBeNull();
});

test("header actions control only the details pane and content has keyboard scroll access", async () => {
  mount({ conversationId: "conversation", taskId: first.id });
  await screen.findByRole("tab", { name: "执行过程" });
  expect(screen.getByRole("region", { name: "详情" })).toHaveAttribute(
    "id",
    "conversation-details",
  );
  const content = screen.getByRole("region", { name: "详情内容" });
  content.focus();
  expect(content).toHaveFocus();
  fireEvent.click(screen.getByRole("button", { name: "展开详情面板" }));
  expect(useDetails.getState().expanded).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "关闭详情" }));
  expect(useDetails.getState().open).toBe(false);
});

const question = {
  pause_id: "batch-a",
  kind: "question" as const,
  shared: false,
  deadline: Date.now() + 60000,
  call_id: "question-call",
  questions: [
    {
      id: "language",
      question: "使用哪种语言？",
      multi_select: false,
      options: [{ label: "中文" }, { label: "英文" }],
    },
  ],
};
test("the owner can answer the selected child Task question through its authoritative feed", async () => {
  onlyFirstRoot();
  taskOverrides[child.id] = {
    status: "waiting",
    activity: "waiting_user",
    actions: [question],
  };
  mount({ conversationId: "conversation", taskId: child.id }, false);
  fireEvent.click(await screen.findByRole("radio", { name: "中文" }));
  fireEvent.click(screen.getByRole("button", { name: "提交回答" }));
  expect(await screen.findByText("回答已提交，等待任务更新。")).toBeTruthy();
  expect(platformRequest).toHaveBeenCalledWith(
    `/tasks/${child.id}/answers`,
    "POST",
    {
      pause_id: "batch-a",
      call_id: "question-call",
      answer: {
        kind: "question",
        share_answer: false,
        answers: [{ id: "language", selected: ["中文"], custom: undefined }],
      },
    },
  );
});

test("a denial is addressed to the selected child and a failed decision preserves the reason", async () => {
  onlyFirstRoot();
  taskOverrides[child.id] = {
    status: "waiting",
    activity: "waiting_approval",
    actions: [
      {
        kind: "approval",
        deadline: Date.now() + 60000,
        pause_id: "batch-action",
        call_id: "approval-call",
        tool: "publish",
        host: "docs.example.org",
        connection: "文档",
        arguments: '{"title":"示例"}',
      },
    ],
  };
  mount({ conversationId: "conversation", taskId: child.id }, false);
  const input = await screen.findByRole("textbox", { name: /拒绝原因/ });
  expect(input).toHaveAttribute("maxlength", "1000");
  fireEvent.change(input, { target: { value: " 先复核内容 " } });
  expect(screen.getByText(/附上拒绝原因会停止/)).toBeVisible();
  expect(screen.getByRole("button", { name: "允许这一次" })).toBeDisabled();
  vi.mocked(platformRequest).mockRejectedValueOnce(new Error("操作已过期"));
  fireEvent.click(screen.getByRole("button", { name: "拒绝" }));
  expect(await screen.findByText("操作已过期")).toBeVisible();
  expect(input).toHaveValue(" 先复核内容 ");
  expect(platformRequest).toHaveBeenCalledWith(
    `/tasks/${child.id}/answers`,
    "POST",
    {
      pause_id: "batch-action",
      call_id: "approval-call",
      answer: { kind: "approval", approved: false, reason: "先复核内容" },
    },
  );
});

test("read-only questions stay disabled and switching Tasks cannot retain the prior question", async () => {
  onlyFirstRoot();
  addGraphIdentities();
  taskOverrides[child.id] = {
    status: "waiting",
    activity: "waiting_user",
    actions: [question],
  };
  mount({ conversationId: "conversation", taskId: child.id }, true);
  expect(
    await screen.findByRole("button", { name: "提交回答" }),
  ).toBeDisabled();
  expect(screen.getByRole("radio", { name: "中文" })).toBeDisabled();
  fireEvent.click(
    within(screen.getByRole("radiogroup", { name: "查看智能体" })).getByRole(
      "radio",
      { name: "规划者" },
    ),
  );
  await waitFor(() => expect(screen.queryByText("使用哪种语言？")).toBeNull());
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([, method]) => method === "POST"),
  ).toBe(false);
});

test("task-feed errors and pending collaboration links survive independently of graph status", async () => {
  onlyFirstRoot();
  taskOverrides[first.id] = {
    error: "AUTHORITATIVE_TASK_ERROR",
    activity: "waiting_dependency",
    waiting_for: [child.id],
  };
  graph = {
    ...graph,
    calls: graph.calls.map((call) =>
      call.id === child.id
        ? { ...call, status: "running", activity: "executing" }
        : call,
    ),
  };
  mount({ conversationId: "conversation", taskId: first.id });
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "AUTHORITATIVE_TASK_ERROR",
  );
  fireEvent.click(screen.getByRole("button", { name: "审阅者" }));
  expect(
    await screen.findByRole("button", { name: "查看记录：read" }),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: "返回上级请求" })).toBeNull();
  expect(screen.queryByText("AUTHORITATIVE_TASK_ERROR")).toBeNull();
});

test("responsive consumer remounts retain the chosen request, tab, record and one native data owner", async () => {
  onlyFirstRoot();
  paged = true;
  useDetails.getState().show({
    conversationId: "conversation",
    taskId: first.id,
    toolCallId: "target-shell",
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  function Surfaces() {
    const [surface, setSurface] = useState("desktop");
    return (
      <ConversationDetailsProvider conversationId="conversation" enabled>
        <button
          onClick={() =>
            setSurface((value) => (value === "desktop" ? "mobile" : "desktop"))
          }
        >
          切换布局
        </button>
        <ConversationDetails
          key={surface}
          conversationId="conversation"
          readOnly
        />
      </ConversationDetailsProvider>
    );
  }
  render(
    <QueryClientProvider client={client}>
      <Surfaces />
    </QueryClientProvider>,
  );
  expect(await screen.findByText("EXACT_RESULT")).toBeTruthy();
  tab("协作关系");
  setChartScope("协作关系范围", "整个会话");
  fireEvent.click(screen.getByRole("button", { name: "切换布局" }));
  expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
    "第一项请求",
  );
  expect(screen.getByRole("tab", { name: "协作关系" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(
    within(screen.getByRole("radiogroup", { name: "协作关系范围" })).getByRole(
      "radio",
      { name: "整个会话" },
    ),
  ).toHaveAttribute("aria-checked", "true");
  tab("执行过程");
  expect(await screen.findByText("EXACT_RESULT")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "切换布局" }));
  expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
    "第一项请求",
  );
  expect(screen.getByRole("tab", { name: "执行过程" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  const selected = screen
    .getAllByRole("button", { name: "查看记录：bash" })
    .find((item) => item.getAttribute("aria-expanded") === "true")!;
  expect(selected).toHaveFocus();
  expect(screen.getByText("EXACT_RESULT")).toBeTruthy();
  expect(more).toHaveBeenCalledOnce();
  expect(owners.mount).toHaveBeenCalledOnce();
  expect(owners.unmount).not.toHaveBeenCalled();
});

test("the stable owner suspends metadata, native reads and pending navigation while the pane is closed", async () => {
  onlyFirstRoot();
  useDetails.getState().show({
    conversationId: "conversation",
    taskId: first.id,
    toolCallId: "target-shell",
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  const content = (enabled: boolean) => (
    <QueryClientProvider client={client}>
      <ConversationDetailsProvider
        conversationId="conversation"
        enabled={enabled}
      >
        {enabled && (
          <ConversationDetails conversationId="conversation" readOnly />
        )}
      </ConversationDetailsProvider>
    </QueryClientProvider>
  );
  const view = render(content(false));
  expect(platformRequest).not.toHaveBeenCalled();
  expect(vi.mocked(useSessionTrace).mock.calls.at(-1)?.slice(0, 3)).toEqual([
    null,
    false,
    false,
  ]);
  view.rerender(content(true));
  expect(await screen.findByText("EXACT_RESULT")).toBeTruthy();
  view.rerender(content(false));
  graph = { ...graph, calls: [...graph.calls, second] };
  act(() =>
    useDetails.getState().show({
      conversationId: "conversation",
      taskId: second.id,
      tab: "relations",
    }),
  );
  expect(vi.mocked(useSessionTrace).mock.calls.at(-1)?.slice(1, 3)).toEqual([
    false,
    false,
  ]);
  expect(more).not.toHaveBeenCalled();
  view.rerender(content(true));
  await waitFor(() =>
    expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
      "第二项请求",
    ),
  );
  expect(screen.getByRole("tab", { name: "协作关系" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(owners.mount).toHaveBeenCalledOnce();
});

test("timeline follows the latest root and leaves older tasks and context out", async () => {
  mount();
  const trigger = await screen.findByRole("button", { name: "任务时间线" });
  await waitFor(() =>
    expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
      "第二项请求",
    ),
  );
  expect(trigger).toHaveTextContent("已完成 1 / 1");
  fireEvent.click(trigger);
  const list = within(screen.getByRole("list", { name: "当前任务时间线" }));
  expect(list.getByText("模型回复")).toBeInTheDocument();
  expect(list.queryByText("bash")).toBeNull();
  expect(screen.queryByRole("list", { name: "本次请求的任务" })).toBeNull();
});

test("timeline opens the correct tool across pages and orders an interrupted turn after its tools", async () => {
  onlyFirstRoot();
  paged = true;
  pages[first.id].events = [
    ...rootEvents.slice(0, -1),
    event(355, "turn/end", { reason: { kind: "interrupted" } }),
  ];
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "任务时间线" }));
  const list = within(screen.getByRole("list", { name: "当前任务时间线" }));
  expect(list.getByText(/仅显示已加载/)).toBeInTheDocument();
  expect(list.getAllByRole("button", { name: /bash/ })).toHaveLength(1);
  expect(more).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "加载更多" }));
  expect(list.queryByText(/仅显示已加载/)).toBeNull();
  expect(list.getAllByRole("button").at(-1)).toHaveTextContent("执行中断");
  const target = list.getAllByRole("button", { name: /bash/ })[1];
  fireEvent.click(target);
  expect(await screen.findByText("EXACT_RESULT")).toBeInTheDocument();
  expect(screen.queryByText("WRONG_RESULT")).toBeNull();
  const selected = screen.getAllByRole("button", { name: "查看记录：bash" })[1];
  await waitFor(() => expect(selected).toHaveFocus());
  const focus = vi.spyOn(selected, "focus");
  fireEvent.click(target);
  await waitFor(() => expect(focus).toHaveBeenCalled());
});

test("timeline prioritizes a question over a failure and keeps task selection scoped", async () => {
  const failed = {
    ...child,
    id: "failed",
    name: "校对者",
    activity: "failed",
    status: "failed",
  } as Call;
  graph = {
    ...graph,
    calls: [
      first,
      failed,
      {
        ...child,
        status: "waiting",
        activity: "waiting_user",
        finished_at: null,
      },
    ],
  };
  mount();
  const trigger = await screen.findByRole("button", { name: "任务时间线" });
  expect(trigger).toHaveTextContent("已完成 1 / 3");
  fireEvent.click(
    screen.getByRole("button", { name: "审阅者 · 等待你的回答" }),
  );
  await waitFor(() =>
    expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
      "协作核对",
    ),
  );
  expect(
    screen.getByRole("button", { name: "校对者 · 失败" }),
  ).toBeInTheDocument();
  fireEvent.click(trigger);
  const tree = within(screen.getByRole("list", { name: "本次请求的任务" }));
  expect(tree.getByRole("button", { name: /审阅者/ })).toHaveAttribute(
    "aria-current",
    "true",
  );
  expect(
    within(screen.getByRole("list", { name: "当前任务时间线" })).getByText(
      "read",
    ),
  ).toBeInTheDocument();
  fireEvent.click(tree.getByRole("button", { name: /规划者/ }));
  expect(trigger).toHaveAttribute("aria-expanded", "true");
  expect(
    within(screen.getByRole("list", { name: "当前任务时间线" })).queryByText(
      "read",
    ),
  ).toBeNull();
  expect(owners.mount).toHaveBeenCalledTimes(1);
});

test("timeline expands older milestones without mixing in inherited or unrelated events", async () => {
  onlyFirstRoot();
  const replies = Array.from({ length: 8 }, (_, i) =>
    event(120 + i, "assistant/message", { content: "reply" }),
  );
  pages[first.id].events = [
    ...replies,
    {
      ...event(140, "tool/call", { name: "inherited-tool", callId: "old" }),
      task_id: null,
      ownership: "inherited",
    },
    event(141, "tool/call", { name: "other-tool", callId: "other" }, second.id),
  ];
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "任务时间线" }));
  const list = within(screen.getByRole("list", { name: "当前任务时间线" }));
  expect(list.getAllByText("模型回复")).toHaveLength(6);
  fireEvent.click(list.getByRole("button", { name: "查看更早的 2 条记录" }));
  expect(list.getAllByText("模型回复")).toHaveLength(8);
  expect(list.queryByText(/inherited-tool|other-tool/)).toBeNull();
  expect(more).not.toHaveBeenCalled();
});

test("a reused delegation keeps its original owner and links to the existing task", async () => {
  onlyFirstRoot();
  taskOverrides[first.id] = { reused_tasks: [child.id] };
  mount({ conversationId: "conversation", taskId: first.id });
  const link = await screen.findByRole("button", {
    name: "查看复用任务 审阅者",
  });
  fireEvent.click(link);
  expect(
    await screen.findByRole("button", { name: "查看记录：read" }),
  ).toBeTruthy();
});

test("an automatic report keeps its assistant version and has its own label", async () => {
  graph.calls = [
    first,
    { ...second, kind: "report", version_id: first.version_id },
  ];
  mount({ conversationId: "conversation", taskId: second.id });
  await waitFor(() =>
    expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
      "后台回报",
    ),
  );
});

test("an explicit background assignment opens its own history even after a newer chat", async () => {
  graph.calls = [
    first,
    {
      ...child,
      kind: "background",
      parent_id: null,
      root_id: child.id,
      background_for: first.id,
    },
    second,
  ];
  mount({ conversationId: "conversation", taskId: child.id });
  await waitFor(() =>
    expect(screen.getByRole("group", { name: "当前请求" })).toHaveTextContent(
      "协作核对",
    ),
  );
});

test("workflow shows the exact version and node outputs without a fake model turn", async () => {
  graph.calls = [
    first,
    {
      ...child,
      kind: "background",
      workflow_id: "packing",
      version_id: "packing-v1",
      parent_id: null,
      root_id: child.id,
      background_for: first.id,
      name: "装箱复核",
      status: "succeeded",
    },
    second,
  ];
  taskOverrides[child.id] = {
    result: "5 箱，尾箱 2 杯，空 7 位。",
    workflow_steps: [
      {
        id: "input",
        name: "校验订单",
        status: "succeeded",
        private_to_caller: false,
        output: { cups: 38, capacity: 9 },
      },
      {
        id: "packing",
        name: "计算装箱",
        status: "succeeded",
        private_to_caller: false,
        output: { boxes: 5 },
      },
    ],
  };
  mount({ conversationId: "conversation", taskId: child.id });
  const steps = await screen.findByRole("region", { name: "工作流执行记录" });
  expect(steps).toHaveTextContent("packing-v1");
  expect(steps).toHaveTextContent("计算装箱");
  expect(steps).toHaveTextContent("尾箱 2 杯");
  expect(steps).toHaveTextContent("38");
});
