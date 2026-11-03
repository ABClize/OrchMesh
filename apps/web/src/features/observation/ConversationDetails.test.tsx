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
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { ConversationDetails } from "./ConversationDetails";
import { ConversationDetailsProvider } from "./ConversationDetailsContext";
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
vi.mock("./useSessionTrace", () => ({ useSessionTrace: vi.fn() }));
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
let admin = false;
vi.mock("@/features/auth/useAuth", () => ({
  useAuth: () => ({ me: { data: { is_superuser: admin } } }),
}));
const first: Call = {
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
  status: "completed",
  activity: "completed",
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
    context: [],
    contextLoading: false,
    contextMore: false,
    contextLoaded: false,
    loadMore: () => {
      more(taskId);
      if (taskId) setLoaded((previous) => [...previous, taskId]);
    },
    loadContext: vi.fn(),
    retry: vi.fn(),
  };
}
beforeEach(() => {
  admin = false;
  paged = false;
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
      questions: [],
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
          boundary: "dsh-llm-stream",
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

test("opens the canonical latest root once, then preserves a manual older request across live admissions", async () => {
  const view = mount();
  await waitFor(() =>
    expect(
      screen.getByRole("combobox", { name: "当前请求" }),
    ).toHaveTextContent("请求 8"),
  );
  expect(screen.getAllByRole("tab").map((item) => item.textContent)).toEqual([
    "执行过程",
    "提示词",
    "甘特图",
    "协作关系",
  ]);
  fireEvent.click(screen.getByRole("button", { name: "上一个请求" }));
  expect(screen.getByRole("combobox", { name: "当前请求" })).toHaveTextContent(
    "请求 4",
  );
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
  pages[third.id] = { ...pages[second.id] };
  view.refresh();
  await waitFor(() =>
    expect(
      screen.getByRole("combobox", { name: "当前请求" }),
    ).toHaveTextContent("请求 4"),
  );
  expect(screen.queryByRole("navigation", { name: "对话请求" })).toBeNull();
  expect(screen.queryByRole("region", { name: "请求结果" })).toBeNull();
  act(() => useDetails.getState().show({ conversationId: "conversation" }));
  await waitFor(() =>
    expect(
      screen.getByRole("combobox", { name: "当前请求" }),
    ).toHaveTextContent("请求 9"),
  );
});

test("seeks the exact paged tool ID, expands inputs and results, and repeated navigation focuses again", async () => {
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
  expect(selected).toHaveFocus();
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

test("a child has its own Session and returns to the selected parent tool record", async () => {
  mount({
    conversationId: "conversation",
    taskId: first.id,
    toolCallId: "delegate",
  });
  fireEvent.click(await screen.findByRole("button", { name: "查看关联任务" }));
  expect(
    await screen.findByRole("button", { name: "返回上级请求" }),
  ).toBeTruthy();
  expect(screen.getByRole("button", { name: "上一个请求" })).toBeDisabled();
  expect(screen.queryByText("EXACT_RESULT")).toBeNull();
  expect(screen.getByRole("button", { name: "查看记录：read" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "返回上级请求" }));
  const parent = await screen.findByRole("button", {
    name: "查看记录：start_agent_task",
  });
  expect(parent).toHaveAttribute("aria-expanded", "true");
  expect(parent).toHaveFocus();
  expect(
    screen.getByRole("region", { name: "所选记录详情" }),
  ).toHaveTextContent("协作核对");
});

test("all views retain the chosen request and prompt contents are never queried for a nonadmin", async () => {
  const view = mount({ conversationId: "conversation", taskId: first.id });
  await screen.findByRole("tab", { name: "提示词" });
  tab("提示词");
  expect(screen.getByText("仅管理员可查看提示词。")).toBeTruthy();
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([path]) => path.includes("effective-prompt")),
  ).toBe(false);
  admin = true;
  view.refresh();
  fireEvent.click(await screen.findByRole("button", { name: "全部展开" }));
  expect(await screen.findByText('"ADMIN_INSTRUCTION"')).toBeTruthy();
  expect(screen.getByText(/最近一次 DSH llm\/stream 输入/)).toBeTruthy();
  expect(platformRequest).toHaveBeenCalledWith(
    `/tasks/${first.id}/effective-prompt`,
    "GET",
    undefined,
    expect.any(AbortSignal),
  );
  fireEvent.click(screen.getByRole("button", { name: "下一个请求" }));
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
  expect(screen.getByRole("combobox", { name: "当前请求" })).toHaveTextContent(
    "请求 8",
  );
});

test("request Select shows native order and can explicitly choose a child", async () => {
  mount({ conversationId: "conversation", taskId: first.id });
  const select = await screen.findByRole("combobox", { name: "当前请求" });
  await waitFor(() => expect(select).toHaveTextContent("请求 4"));
  fireEvent.keyDown(select, { key: "ArrowDown" });
  const options = await screen.findAllByRole("option");
  expect(options[0]).toHaveTextContent("请求 4");
  expect(options[1]).toHaveTextContent("请求 8");
  fireEvent.click(screen.getByRole("option", { name: "审阅者 · 协作核对" }));
  expect(
    await screen.findByRole("button", { name: "返回上级请求" }),
  ).toBeTruthy();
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
  callId: "question-call",
  questions: [
    {
      id: "language",
      question: "使用哪种语言？",
      options: [{ label: "中文" }, { label: "英文" }],
    },
  ],
};
test("the owner can answer the selected child Task question through its authoritative feed", async () => {
  taskOverrides[child.id] = {
    status: "waiting",
    activity: "waiting_user",
    questions: [question],
  };
  mount({ conversationId: "conversation", taskId: child.id }, false);
  fireEvent.click(await screen.findByRole("radio", { name: "中文" }));
  fireEvent.click(screen.getByRole("button", { name: "提交回答" }));
  expect(await screen.findByText("回答已提交，等待任务更新。")).toBeTruthy();
  expect(platformRequest).toHaveBeenCalledWith(
    `/tasks/${child.id}/answers`,
    "POST",
    {
      call_id: "question-call",
      answer: {
        answers: [{ id: "language", selected: ["中文"], custom: undefined }],
      },
    },
  );
});

test("read-only questions stay disabled and switching Tasks cannot retain the prior question", async () => {
  taskOverrides[child.id] = {
    status: "waiting",
    activity: "waiting_user",
    questions: [question],
  };
  mount({ conversationId: "conversation", taskId: child.id }, true);
  expect(
    await screen.findByRole("button", { name: "提交回答" }),
  ).toBeDisabled();
  expect(screen.getByRole("radio", { name: "中文" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "返回上级请求" }));
  await waitFor(() => expect(screen.queryByText("使用哪种语言？")).toBeNull());
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([, method]) => method === "POST"),
  ).toBe(false);
});

test("task-feed errors and pending collaboration links survive independently of graph status", async () => {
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
    await screen.findByRole("button", { name: "返回上级请求" }),
  ).toBeTruthy();
  expect(screen.queryByText("AUTHORITATIVE_TASK_ERROR")).toBeNull();
});

test("responsive consumer remounts retain the chosen request, tab, record and one native data owner", async () => {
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
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "下一个请求" }),
    ).not.toBeDisabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "下一个请求" }));
  tab("协作关系");
  fireEvent.click(screen.getByRole("button", { name: "切换布局" }));
  expect(screen.getByRole("combobox", { name: "当前请求" })).toHaveTextContent(
    "请求 8",
  );
  expect(screen.getByRole("tab", { name: "协作关系" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  fireEvent.click(screen.getByRole("button", { name: "上一个请求" }));
  tab("执行过程");
  expect(await screen.findByText("EXACT_RESULT")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "切换布局" }));
  expect(screen.getByRole("combobox", { name: "当前请求" })).toHaveTextContent(
    "请求 4",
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
  act(() =>
    useDetails.getState().show({
      conversationId: "conversation",
      taskId: second.id,
      tab: "relations",
    }),
  );
  expect(vi.mocked(useSessionTrace).mock.calls.at(-1)?.slice(0, 3)).toEqual([
    first.id,
    false,
    false,
  ]);
  expect(more).not.toHaveBeenCalled();
  view.rerender(content(true));
  await waitFor(() =>
    expect(
      screen.getByRole("combobox", { name: "当前请求" }),
    ).toHaveTextContent("请求 8"),
  );
  expect(screen.getByRole("tab", { name: "协作关系" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(owners.mount).toHaveBeenCalledOnce();
});
