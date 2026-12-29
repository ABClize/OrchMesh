// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import {
  AssistantRuntimeProvider,
  useExternalStoreRuntime,
  type ThreadAssistantMessagePart,
  type ThreadMessage,
} from "@assistant-ui/react";
import { TooltipProvider } from "@/components/ui/tooltip";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { CapabilityContext } from "./capabilities";
import { Thread } from "@/components/assistant-ui/elements/thread.aui";
import { useDetails } from "@/features/observation/detailsStore";
import { ChatTool, ChatToolUIs } from "./AffectTool";
import { ChatRunIndicator } from "./ChatQuestions";
import { ChatToolGroup } from "./ChatToolGroup";
import {
  RequestAuthor,
  RequestTiming,
  RequestTimingProvider,
} from "./RequestTiming";
import type { Call } from "@/features/observation/model";
import { useSessionTrace } from "@/features/observation/useSessionTrace";
import { useAgentGraph } from "@/features/observation/hooks";

const trace = vi.hoisted((): { calls: Call[] } => ({ calls: [] }));
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
vi.mock("@/features/observation/hooks", () => ({
  useAgentGraph: vi.fn(() => ({
    data: { nodes: [], edges: [], calls: trace.calls },
    connection: "live",
    retry: vi.fn(),
  })),
}));
vi.mock("@/features/observation/useSessionTrace", () => ({
  useSessionTrace: vi.fn((taskId: string) => ({ taskId })),
}));
vi.mock("@/features/observation/RequestProcess", () => ({
  RequestProcess: ({
    call,
    onSelectTask,
  }: {
    call: Call;
    onSelectTask: (id: string) => void;
  }) => (
    <section aria-label="展开的请求记录">
      <p>{call.id}</p>
      <button onClick={() => onSelectTask("child-old")}>查看协作结果</button>
    </section>
  ),
}));

const components = {
  ToolFallback: ChatTool,
  ToolGroup: ChatToolGroup,
  AssistantMessageHeader: RequestAuthor,
  AssistantMessageFooter: RequestTiming,
  AssistantMessageIndicator: ChatRunIndicator,
};
function message(id: string, taskId?: string, running = false): ThreadMessage {
  return {
    id,
    role: "assistant",
    createdAt: new Date("2026-11-03T00:00:00Z"),
    content: [
      { type: "text", text: "同样的回复和任务提示" },
      {
        type: "tool-call",
        toolCallId: "same-raw-call",
        toolName: "bash",
        args: { command: "echo safe" },
        argsText: '{"command":"echo safe"}',
        result: running ? undefined : "safe",
      },
    ],
    status: running
      ? { type: "running" }
      : { type: "complete", reason: "stop" },
    metadata: {
      unstable_state: null,
      unstable_annotations: [],
      unstable_data: [],
      steps: [],
      custom: taskId ? { orchmeshTaskId: taskId } : {},
    },
  };
}

function groupedMessage(names: string[], failed = false): ThreadMessage {
  const base = message("grouped");
  if (base.role !== "assistant") throw new Error("Expected assistant fixture");
  return {
    ...base,
    content: names.map((toolName, index) => ({
      type: "tool-call",
      toolName,
      toolCallId: `call-${index}`,
      args: {},
      argsText: "{}",
      result: "result",
      isError: failed && index === 0,
    })),
  };
}

test("plain and tool replies use the same icon-free timing component", () => {
  trace.calls = [timedCall("plain", 9), timedCall("tools", 12)];
  const plain = message("plain-message", "plain");
  const view = render(
    <Harness
      messages={[
        { ...plain, content: [{ type: "text", text: "普通回答" }] },
        message("tool-message", "tools"),
      ]}
    />,
  );
  const timings = view.container.querySelectorAll(
    '[data-slot="message-timing"]',
  );
  expect(timings).toHaveLength(2);
  expect(timings[0].className).toBe(timings[1].className);
  timings.forEach((timing) => expect(timing.querySelector("svg")).toBeNull());
});

test("starting a reply uses the upstream pulse without an extra processing label", () => {
  const waiting = message("waiting", "new-task", true);
  if (waiting.role !== "assistant")
    throw new Error("Expected assistant fixture");
  const view = render(<Harness messages={[{ ...waiting, content: [] }]} />);
  expect(screen.queryByText("正在处理")).toBeNull();
  expect(
    view.container.querySelector(
      '[data-slot="aui_assistant-message-indicator"]',
    ),
  ).toHaveTextContent("●");
});

test("a growing reply follows the bottom until the reader scrolls up less than one composer height", async () => {
  // Supply only the layout metrics missing in jsdom. The real thread handles
  // the message updates, scroll events, and the return-to-bottom button.
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(
    function (this: HTMLElement) {
      return this.classList.contains("aui-thread-viewport-footer") ? 158 : 0;
    },
  );
  const reply = (text: string) => (
    <Harness
      messages={[
        {
          ...message("stream", "task", true),
          content: [{ type: "text", text }],
        },
      ]}
    />
  );
  const view = render(reply("正在复核"));
  const viewport = view.container.querySelector<HTMLElement>(
    '[data-slot="aui_thread-viewport"]',
  )!;
  let height = 900;
  Object.defineProperties(viewport, {
    scrollHeight: { get: () => height },
    clientHeight: { value: 600 },
  });
  viewport.scrollTo = () => {
    viewport.scrollTop = height - 600;
  };
  await waitFor(() => expect(viewport.scrollTop).toBe(300));
  fireEvent.scroll(viewport);
  height += 120;
  view.rerender(reply("已核对金额"));
  await waitFor(() => expect(viewport.scrollTop).toBe(420));
  viewport.scrollTop -= 88;
  fireEvent.scroll(viewport);
  const back = screen.getByRole("button", { name: "回到底部" });
  expect(back).toBeEnabled();
  height += 120;
  view.rerender(reply("已核对金额和订单"));
  await screen.findByText("已核对金额和订单");
  expect(viewport.scrollTop).toBe(332);
  fireEvent.click(back);
  expect(viewport.scrollTop).toBe(540);
});

test("a delivery identifies each download by its filename", () => {
  const base = groupedMessage(["present"]);
  if (base.role !== "assistant") throw new Error("Expected assistant fixture");
  const names = ["明细_修订版.csv", "简报.html"];
  const result = JSON.stringify({
    kind: "orchmesh.files.v1",
    files: names.map((name) => ({ name, path: name, size: 50 })),
  });
  const content = base.content.map((part) =>
    part.type === "tool-call" ? { ...part, result } : part,
  );
  render(<Harness messages={[{ ...base, content }]} />);
  for (const name of names)
    expect(screen.getByRole("button", { name: `下载 ${name}` })).toBeVisible();
});

test("ordinary consecutive operations use the existing expandable tool group", () => {
  render(<Harness messages={[groupedMessage(["bash", "web_fetch"])]} />);
  const group = screen.getByRole("button", {
    name: "执行过程 · 2 项操作",
  });
  expect(group).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(group);
  expect(group).toHaveAttribute("aria-expanded", "true");
  expect(screen.getAllByRole("button", { name: /执行结束/ })).toHaveLength(2);
});

test("ongoing operations expand and fold back when finished", () => {
  const base = groupedMessage(["bash"]);
  if (base.role !== "assistant") throw new Error("Expected assistant fixture");
  const running: ThreadMessage = {
    ...base,
    status: { type: "running" },
    content: base.content.map((part) =>
      part.type === "tool-call" ? { ...part, result: undefined } : part,
    ),
  };
  const view = render(<Harness messages={[running]} />);
  expect(
    screen.getByRole("button", { name: "正在执行 · 1 项操作" }),
  ).toHaveAttribute("aria-expanded", "true");
  view.rerender(<Harness messages={[base]} />);
  expect(
    screen.getByRole("button", { name: "执行过程 · 1 项操作" }),
  ).toHaveAttribute("aria-expanded", "false");
});

test("collapsed tool details do no result serialization until opened", () => {
  const toJSON = vi.fn(() => ({ output: "large-result ".repeat(10000) }));
  const base = groupedMessage(["bash"]);
  if (base.role !== "assistant") throw new Error("Expected assistant fixture");
  const withResult = {
    ...base,
    content: base.content.map((part) =>
      part.type === "tool-call" ? { ...part, result: { toJSON } } : part,
    ),
  };
  render(<Harness messages={[withResult]} />);
  expect(toJSON).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "执行过程 · 1 项操作" }));
  expect(toJSON).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: /运行命令/ }));
  expect(toJSON).toHaveBeenCalled();
});

test("draft results and errors remain visible instead of being hidden in a tool group", () => {
  const view = render(
    <Harness
      messages={[
        groupedMessage([
          "bash",
          "web_fetch",
          "search_skills",
          "save_agent_draft",
        ]),
      ]}
    />,
  );
  expect(
    screen.getByRole("button", { name: "执行过程 · 3 项操作" }),
  ).toHaveAttribute("aria-expanded", "false");
  expect(screen.getAllByRole("button", { name: /执行结束/ })).toHaveLength(1);
  view.rerender(
    <Harness messages={[groupedMessage(["bash", "web_fetch"], true)]} />,
  );
  expect(
    screen.getByRole("button", { name: "执行过程 · 2 项操作" }),
  ).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByText("执行失败")).toBeVisible();
});

test("failed tool groups can be collapsed and reopened after completion", () => {
  const view = render(
    <Harness messages={[groupedMessage(["bash", "web_fetch"], true)]} />,
  );
  const group = screen.getByRole("button", { name: "执行过程 · 2 项操作" });
  expect(group).toHaveAttribute("aria-expanded", "true");

  fireEvent.click(group);
  expect(group).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByRole("button", { name: /运行命令/ })).toBeNull();

  view.rerender(
    <Harness messages={[groupedMessage(["bash", "web_fetch"], true)]} />,
  );
  expect(group).toHaveAttribute("aria-expanded", "false");

  fireEvent.click(group);
  expect(group).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByText("执行失败")).toBeVisible();
});

test("a new tool error still opens a group before any manual toggle", () => {
  const view = render(
    <Harness messages={[groupedMessage(["bash", "web_fetch"])]} />,
  );
  const group = screen.getByRole("button", { name: "执行过程 · 2 项操作" });
  expect(group).toHaveAttribute("aria-expanded", "false");

  view.rerender(
    <Harness messages={[groupedMessage(["bash", "web_fetch"], true)]} />,
  );
  expect(group).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByText("执行失败")).toBeVisible();
});

test("tools requiring action open automatically but can still be collapsed", () => {
  const base = groupedMessage(["bash"]);
  if (base.role !== "assistant") throw new Error("Expected assistant fixture");
  const pending: ThreadMessage = {
    ...base,
    status: { type: "requires-action", reason: "interrupt" },
    content: base.content.map((part): ThreadAssistantMessagePart =>
      part.type === "tool-call"
        ? {
            ...part,
            result: undefined,
            interrupt: { type: "human", payload: { question: "继续执行？" } },
          }
        : part,
    ),
  };
  render(<Harness messages={[pending]} />);
  const group = screen.getByRole("button", { name: "执行过程 · 1 项操作" });
  expect(group).toHaveAttribute("aria-expanded", "true");

  fireEvent.click(group);
  expect(group).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(group);
  expect(group).toHaveAttribute("aria-expanded", "true");
});

test("a persisted quote is readable and copying a user message retains its full context", async () => {
  const copy = vi.fn().mockResolvedValue(undefined);
  const clipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: copy },
  });
  const text = "解释这句话\n\n引用内容：\n> 先核对日期\n> 再检查金额";
  const base = message("base");
  try {
    render(
      <Harness
        messages={[
          {
            id: "question",
            role: "user",
            createdAt: base.createdAt,
            attachments: [],
            metadata: { custom: { quote: { text: "先核对日期\n再检查金额" } } },
            content: [{ type: "text", text: "解释这句话" }],
          },
        ]}
      />,
    );
    expect(screen.getByText("解释这句话")).toBeVisible();
    expect(screen.getByText(/先核对日期/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "复制消息" }));
    await waitFor(() => expect(copy).toHaveBeenCalledWith(text));
  } finally {
    if (clipboard) Object.defineProperty(navigator, "clipboard", clipboard);
    else Reflect.deleteProperty(navigator, "clipboard");
  }
});
function Harness({
  messages,
  latestTaskId,
}: {
  messages: ThreadMessage[];
  latestTaskId?: string | null;
}) {
  const source = messages.at(-1)?.metadata.custom.orchmeshTaskId;
  const latest =
    latestTaskId === undefined
      ? typeof source === "string"
        ? source
        : null
      : latestTaskId;
  const runtime = useExternalStoreRuntime({
    messages,
    convertMessage: (value) => value,
    isRunning: messages.at(-1)?.status?.type === "running",
    onNew: async () => {},
  });
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <ChatToolUIs />
      <RequestTimingProvider conversationId="conversation">
        <TooltipProvider>
          <div data-latest-task={latest}>
            <Thread components={components} readOnly />
          </div>
        </TooltipProvider>
      </RequestTimingProvider>
    </AssistantRuntimeProvider>
  );
}
beforeEach(() => {
  trace.calls = [];
  vi.clearAllMocks();
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  HTMLElement.prototype.scrollTo = vi.fn();
});

function timedCall(
  id: string,
  seconds: number,
  changes: Partial<Call> = {},
): Call {
  const start = new Date("2026-11-05T00:00:00Z");
  return {
    id,
    conversation_id: "conversation",
    root_id: id,
    kind: changes.parent_id ? "child" : "chat",
    parent_id: null,
    session_id: "native-session",
    session_legacy: false,
    agent_id: null,
    version_id: null,
    name: "OrchMesh",
    prompt: "同样的请求",
    status: "succeeded",
    activity: "succeeded",
    worker_attached: false,
    created_at: start.toISOString(),
    finished_at: new Date(start.getTime() + seconds * 1000).toISOString(),
    error: null,
    sandbox_requested: false,
    revision: 1,
    ...changes,
  };
}

test("each response shows its own trace duration without loading execution records", () => {
  trace.calls = [timedCall("task-old", 341), timedCall("task-current", 3723)];
  render(
    <Harness
      messages={[
        message("legacy"),
        message("older", "task-old"),
        message("current", "task-current"),
      ]}
    />,
  );
  expect(screen.getByText("用时 5分钟41秒")).toBeVisible();
  expect(screen.getByText("用时 1小时2分钟3秒")).toBeVisible();
  expect(screen.getAllByText(/^用时/)).toHaveLength(2);
  expect(useSessionTrace).not.toHaveBeenCalled();
});

test("long conversations index timing through one shared graph reader", () => {
  trace.calls = Array.from({ length: 40 }, (_, i) =>
    timedCall(`task-${i}`, i + 1),
  );
  render(
    <Harness messages={trace.calls.map((call) => message(call.id, call.id))} />,
  );
  expect(screen.getAllByText(/^用时/)).toHaveLength(40);
  expect(vi.mocked(useAgentGraph).mock.calls.length).toBeLessThan(3);
  expect(useSessionTrace).not.toHaveBeenCalled();
});

test("text-only replies show duration without an empty process disclosure", () => {
  trace.calls = [timedCall("plain-task", 9)];
  const base = message("plain", "plain-task");
  render(
    <Harness
      messages={[{ ...base, content: [{ type: "text", text: "回答" }] }]}
    />,
  );
  expect(screen.getByText("用时 9秒")).toBeVisible();
  expect(screen.queryByRole("button", { name: /^用时/ })).toBeNull();
});

test("timing stays independent of the native tool group without another history reader", () => {
  trace.calls = [timedCall("task-old", 341), timedCall("task-current", 7)];
  render(
    <Harness
      messages={[
        message("older", "task-old"),
        message("current", "task-current"),
      ]}
    />,
  );
  const timing = screen.getByText("用时 5分钟41秒");
  expect(timing).not.toHaveAttribute("aria-expanded");
  const earlier = screen.getAllByRole("button", {
    name: "执行过程 · 1 项操作",
  })[0];
  fireEvent.click(earlier);
  expect(earlier).toHaveAttribute("aria-expanded", "true");
  expect(
    screen.getByRole("button", { name: /执行结束.*运行命令/ }),
  ).toBeVisible();
  expect(useSessionTrace).not.toHaveBeenCalled();
  expect(screen.queryByRole("region", { name: "展开的请求记录" })).toBeNull();
  fireEvent.click(earlier);
  expect(
    screen.queryByRole("button", { name: /执行结束.*运行命令/ }),
  ).toBeNull();
  expect(useDetails.getState().open).toBe(false);
});

test("missing, invalid, unfinished and foreign trace times are never replaced with guessed durations", () => {
  trace.calls = [
    timedCall("no-end", 2, { finished_at: null }),
    timedCall("invalid", 2, { created_at: "unknown" }),
    timedCall("reversed", -1),
    timedCall("running", 2, { status: "running" }),
    timedCall("foreign", 2, { conversation_id: "another-conversation" }),
  ];
  render(
    <Harness messages={trace.calls.map((call) => message(call.id, call.id))} />,
  );
  expect(screen.queryByText(/^用时/)).toBeNull();
  expect(useSessionTrace).not.toHaveBeenCalled();
});

test("the first reply identifies the root agent even while running, without guessing for other messages", () => {
  trace.calls = [
    timedCall("main", 2, { name: "采购助手", status: "running" }),
    timedCall("child", 2, { name: "子任务", parent_id: "main" }),
    timedCall("foreign", 2, { name: "其他对话", conversation_id: "other" }),
  ];
  render(
    <Harness
      messages={[
        message("legacy"),
        message("first", "main"),
        message("last", "main"),
        message("sub", "child"),
        message("other", "foreign"),
      ]}
    />,
  );
  expect(screen.getAllByText("采购助手")).toHaveLength(1);
  expect(screen.queryByText("其他对话")).toBeNull();
  expect(screen.queryByText("子任务")).toBeNull();
  expect(useSessionTrace).not.toHaveBeenCalled();
});

test("a request split across several assistant bubbles gets one duration on its last response", () => {
  trace.calls = [timedCall("same-task", 0.4)];
  render(
    <Harness
      messages={[
        message("intermediate", "same-task"),
        message("last", "same-task"),
      ]}
    />,
  );
  expect(screen.getAllByText("用时 不到1秒")).toHaveLength(1);
});
afterEach(() => {
  cleanup();
  useDetails.getState().reset();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test.each(["save_agent_draft", "list_agent_drafts"])(
  "only a local Task can activate a %s card, even for the same author",
  async (toolName) => {
    const query = new QueryClient();
    const draft = {
      name: "差额助手",
      description: "",
      instructions: "只报差额",
    };
    const card = (taskId?: string): ThreadMessage => {
      const base = message("receipt", taskId);
      if (base.role !== "assistant")
        throw new Error("Expected assistant message");
      return {
        ...base,
        content: [
          {
            type: "tool-call",
            toolName,
            toolCallId: "save",
            args: {},
            argsText: "{}",
            result: JSON.stringify({
              kind: "orchmesh.agent-draft",
              status: "draft",
              draft_id: "agent",
              card_id: "original-card",
              example: "总额 100，付款 90",
              revision: 1,
              changed_fields: [],
              definition: draft,
            }),
          },
        ],
      };
    };
    vi.mocked(platformRequest).mockImplementation(async (path) =>
      path === "/conversations"
        ? []
        : {
            id: "agent",
            owner_id: "owner",
            revision: 1,
            draft,
            mcp_names: [],
            successful_trials: [],
          },
    );
    const authorChat = (taskId?: string) => (
      <QueryClientProvider client={query}>
        <CapabilityContext.Provider
          value={{
            authorId: "owner",
            loading: false,
            failed: false,
            selectSkill: vi.fn(),
          }}
        >
          <Harness messages={[card(taskId)]} />
        </CapabilityContext.Provider>
      </QueryClientProvider>
    );
    const view = render(authorChat());
    expect(await screen.findByText("来自原对话，仅供查看。")).toBeVisible();
    expect(screen.getByText("差额助手")).toBeVisible();
    expect(
      screen.queryByRole("button", { name: /查看配置|试运行|发布|对话修改/ }),
    ).toBeNull();
    expect(platformRequest).not.toHaveBeenCalled();
    view.unmount();
    render(authorChat("original-task"));
    expect(await screen.findByRole("button", { name: "试运行" })).toBeEnabled();
    query.clear();
  },
);

test("tools retain their provenance without duplicate detail buttons", () => {
  render(
    <Harness
      messages={[
        message("legacy"),
        message("older", "task-old"),
        message("current", "task-current", true),
      ]}
    />,
  );
  expect(screen.queryByRole("button", { name: "查看详情" })).toBeNull();
  expect(screen.queryByRole("button", { name: "查看本次详情" })).toBeNull();
  expect(useDetails.getState().open).toBe(false);
});

test("admitting a new request hides prior detail actions before its first reply arrives", () => {
  const messages = [message("old", "task-old")];
  const view = render(<Harness messages={messages} latestTaskId="task-old" />);
  expect(screen.queryByRole("button", { name: "查看本次详情" })).toBeNull();
  view.rerender(<Harness messages={messages} latestTaskId="task-new" />);
  expect(screen.queryByRole("button", { name: "查看本次详情" })).toBeNull();
  expect(screen.queryByRole("button", { name: "查看详情" })).toBeNull();
  expect(
    screen.getByRole("button", { name: "执行过程 · 1 项操作" }),
  ).toBeTruthy();
});

test("legacy tools retain expansion and copying without offering a guessed Task jump", async () => {
  const copy = vi.fn().mockResolvedValue(undefined);
  const clipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: copy },
  });
  try {
    render(<Harness messages={[message("legacy-task-looking-id")]} />);
    expect(screen.queryByRole("button", { name: "查看本次详情" })).toBeNull();
    expect(screen.queryByRole("button", { name: "查看详情" })).toBeNull();
    fireEvent.click(
      screen.getByRole("button", { name: "执行过程 · 1 项操作" }),
    );
    const header = screen.getByRole("button", { name: /执行结束.*运行命令/ });
    expect(header).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(header);
    expect(header).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(screen.getByRole("button", { name: "复制执行结果" }));
    await waitFor(() => expect(copy).toHaveBeenCalledWith("safe"));
    expect(useDetails.getState().open).toBe(false);
  } finally {
    if (clipboard) Object.defineProperty(navigator, "clipboard", clipboard);
    else Reflect.deleteProperty(navigator, "clipboard");
  }
});

test.each(["running", "waiting"] as const)(
  "a %s collaboration shows who is still working, without internal task IDs",
  (phase) => {
    trace.calls = [
      timedCall("root", 2, { status: phase }),
      timedCall("private-id", 2, {
        parent_id: "root",
        root_id: "root",
        name: "交期核算员",
        status: "running",
      }),
      timedCall("done", 1, {
        parent_id: "root",
        root_id: "root",
        name: "质检员",
      }),
    ];
    const base = message("pending", "root", true);
    if (base.role !== "assistant")
      throw new Error("Expected assistant fixture");
    const args = { mode: "all", task_ids: ["done", "private-id"] };
    render(
      <Harness
        messages={[
          {
            ...base,
            status:
              phase === "running"
                ? base.status
                : { type: "requires-action", reason: "tool-calls" },
            content: [
              {
                type: "tool-call",
                toolName: "wait_for_tasks",
                toolCallId: "wait",
                args,
                argsText: JSON.stringify(args),
              },
            ],
          },
        ]}
      />,
    );
    expect(screen.getByRole("status", { name: "协作进度" })).toHaveTextContent(
      "正在等待交期核算员",
    );
    expect(screen.getByRole("status", { name: "协作进度" })).toHaveTextContent(
      "1 / 2",
    );
    expect(screen.queryByText(/private-id/)).toBeNull();
  },
);

test("invalid draft actions keep the original error behind recovery guidance", () => {
  const base = groupedMessage(["list_agent_drafts"], true);
  if (base.role !== "assistant") throw new Error("Expected assistant fixture");
  const result = "INVALID_DRAFT_ACTION: Supply id for an action.";
  const content = base.content.map((part) =>
    part.type === "tool-call" ? { ...part, result } : part,
  );
  render(<Harness messages={[{ ...base, content }]} />);
  expect(screen.getByText(/我的智能体/)).toBeVisible();
  expect(screen.getByText(result)).not.toBeVisible();
  fireEvent.click(screen.getByText("查看错误详情"));
  expect(screen.getByText(result)).toBeVisible();
});

test("a saved draft keeps one editable example when the same reply requests publication too early", async () => {
  const query = new QueryClient();
  const draft = {
    name: "质检员",
    description: "质检",
    instructions: "核算合格率",
  };
  const base = message("create", "create");
  if (base.role !== "assistant") throw new Error("Expected assistant fixture");
  const receipt = {
    kind: "orchmesh.agent-draft",
    status: "draft",
    draft_id: "agent",
    revision: 1,
    definition: draft,
    changed_fields: [],
  };
  const call = (toolName: string, card_id: string, data: object) => ({
    type: "tool-call" as const,
    toolName,
    toolCallId: card_id,
    args: {},
    argsText: "{}",
    result: JSON.stringify({ ...receipt, card_id, ...data }),
  });
  vi.mocked(platformRequest).mockImplementation(async (path) =>
    path === "/conversations"
      ? []
      : {
          id: "agent",
          owner_id: "owner",
          revision: 1,
          draft,
          mcp_names: [],
          successful_trials: [],
        },
  );
  const show = (example?: string) => (
    <QueryClientProvider client={query}>
      <CapabilityContext.Provider
        value={{
          authorId: "owner",
          loading: false,
          failed: false,
          selectSkill: vi.fn(),
        }}
      >
        <Harness
          messages={[
            {
              ...base,
              content: [
                call("save_agent_draft", "save", { example: "合格96件" }),
                { type: "text", text: "请试运行" },
                call("list_agent_drafts", "trial", {
                  action: "trial",
                  example,
                }),
              ],
            },
          ]}
        />
      </CapabilityContext.Provider>
    </QueryClientProvider>
  );
  const view = render(show());
  const sample = await screen.findByDisplayValue("合格96件");
  expect(screen.getAllByRole("button", { name: "查看配置" })).toHaveLength(1);
  fireEvent.change(sample, { target: { value: "合格98件" } });
  view.rerender(show("合格88件"));
  expect(await screen.findByDisplayValue("合格88件")).toBeVisible();
  expect(sample).toHaveValue("合格98件");
  query.clear();
});

test("follow-up badges require a matching receipt, not just an assistant claim", () => {
  const base = message("follow", "caller");
  if (base.role !== "assistant") throw Error();
  const answer = {
    type: "tool-call" as const,
    toolName: "answer_background_question",
    toolCallId: "relay",
    args: { request_id: "pa" },
    argsText: '{"request_id":"pa"}',
    result: JSON.stringify({
      status: "accepted",
      request_id: "pa",
      task_id: "a",
      title: "松果店",
    }),
  };
  const update = {
    type: "tool-call" as const,
    toolName: "send_background_message",
    toolCallId: "change",
    args: { task_id: "b" },
    argsText: '{"task_id":"b"}',
    result: JSON.stringify({
      status: "recorded",
      task_id: "b",
      title: "红叶店",
    }),
  };
  render(
    <Harness
      messages={[
        {
          ...base,
          content: [
            { type: "text", text: "已经转交" },
            answer,
            update,
            { ...answer, toolCallId: "another", args: { request_id: "other" } },
            { ...update, toolCallId: "wrong", args: { task_id: "another" } },
          ],
        },
      ]}
    />,
  );
  expect(screen.getAllByText(/回答已提交/)).toHaveLength(1);
  expect(screen.getByText(/回答已提交/)).toHaveTextContent("松果店");
  expect(screen.getAllByText(/补充已记录/)).toHaveLength(1);
  expect(screen.getByText(/补充已记录/)).toHaveTextContent("红叶店");
});
