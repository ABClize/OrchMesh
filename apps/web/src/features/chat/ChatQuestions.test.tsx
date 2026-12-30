// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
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
import { Chat } from "./Chat";
import { useChat, type Snapshot } from "./store";
import { useDetails } from "@/features/observation/detailsStore";
import { connectEvents } from "@/lib/events";
import { api } from "@/lib/api";
import { platformRequest } from "@/lib/platform";

const source = vi.hoisted(() => ({
  snapshot: {} as Snapshot,
  writeComposer: (text: string) => {
    void text;
  },
}));
vi.mock("./SkillInput", async (importOriginal) => {
  const original = await importOriginal<typeof import("./SkillInput")>();
  const { useAui } = await import("@assistant-ui/react");
  return {
    ...original,
    SkillInput: (props: React.ComponentProps<typeof original.SkillInput>) => {
      const aui = useAui();
      source.writeComposer = (text: string) => aui.composer.setText(text);
      return <original.SkillInput {...props} />;
    },
  };
});
vi.mock("@/lib/api", () => ({
  api: {
    POST: vi.fn(async () => ({})),
  },
}));
vi.mock("@/lib/events", () => ({
  connectEvents: vi.fn(
    (_url: string, callbacks: Parameters<typeof connectEvents>[1]) => {
      callbacks.update(
        JSON.stringify({ type: "snapshot", ...source.snapshot }),
      );
      return new AbortController();
    },
  ),
}));
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
vi.mock("./ReasoningSettings", () => ({ ReasoningSettings: () => null }));
vi.mock("@/features/observation/hooks", () => ({
  useAgentGraph: () => ({
    data: {
      nodes: [],
      edges: [],
      calls: [
        {
          id: "task-current",
          root_id: "task-current",
          parent_id: null,
          name: "OrchMesh",
          status: "waiting",
          activity: "waiting_user",
        },
      ],
    },
    connection: "live",
    retry: vi.fn(),
  }),
}));

const questions = [
  {
    id: "language",
    question: "希望使用哪种语言？",
    multi_select: false,
    options: [{ label: "中文" }, { label: "英文" }],
  },
];
const approval = {
  kind: "approval" as const,
  deadline: Date.now() + 60000,
  pause_id: "batch-a",
  call_id: "publish",
  connection: "工作区",
  host: "docs.example.org",
  tool: "mcp__docs__publish",
  arguments: '{"title":"<img src=x>"}',
};
const notice = {
  task_id: "task-current",
  name: "OrchMesh",
  operation_id: "cmd-1",
  tool: "run_command",
  registered_at: Date.now(),
  acknowledged: false,
  receipt_recorded: false,
};
let query: QueryClient;
beforeEach(() => {
  query = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  query.setQueryData(["model"], {
    default_model: "fast",
    models: [{ id: "fast", name: "Fast", efforts: [] }],
  });
  source.snapshot = {
    pending_actions: [
      {
        task_id: "task-current",
        parent_id: null,
        name: "OrchMesh",
        actions: [
          {
            kind: "question" as const,
            shared: false,
            deadline: Date.now() + 60000,
            pause_id: "batch-a",
            call_id: "question-call",
            questions,
          },
        ],
      },
    ],
    status: "waiting",
    task_id: "task-current",
    read_only: false,
    messages: [
      {
        id: "task-current:0",
        timestamp: 1,
        role: "user",
        content: "请确认语言",
        task_id: "task-current",
      },
      {
        id: "task-current:1",
        timestamp: 2,
        role: "assistant",
        status: "waiting",
        task_id: "task-current",
        content: [
          { type: "text", text: "请先选择语言。" },
          {
            type: "tool-call",
            toolCallId: "question-call",
            toolName: "ask_user_question",
            args: { questions },
            isError: false,
          },
        ],
      },
    ],
  };
  vi.mocked(platformRequest).mockImplementation(async (path) =>
    path.startsWith("/capabilities") ? { skills: [] } : {},
  );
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
  // jsdom has no selection geometry; the rich composer still uses real runtime
  // text and DOM updates. Browser acceptance covers selection and chip deletion.
  Object.defineProperty(Range.prototype, "getBoundingClientRect", {
    configurable: true,
    value: () => new DOMRect(),
  });
  Object.defineProperty(Range.prototype, "getClientRects", {
    configurable: true,
    value: () => [],
  });
});
afterEach(() => {
  cleanup();
  query.clear();
  useChat.getState().reset();
  useDetails.getState().reset();
  localStorage.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
function page(archived = false) {
  return render(
    <QueryClientProvider client={query}>
      <Chat
        id="conversation"
        ownerId="owner"
        archived={archived}
        onUnauthorized={vi.fn()}
      />
    </QueryClientProvider>,
  );
}

test("a pending question is answerable inside the real chat without opening details", async () => {
  page();
  fireEvent.click(await screen.findByRole("radio", { name: "中文" }));
  expect(screen.getByRole("button", { name: "提交回答" })).toBeEnabled();
  expect(screen.queryByText("正在处理")).not.toBeInTheDocument();
  expect(screen.queryByText("执行内容")).not.toBeInTheDocument();
  expect(useDetails.getState().open).toBe(false);
  expect(
    screen.queryByRole("button", { name: "查看详情" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "查看本次详情" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "选择技能（/）" }),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "提交回答" }));
  await waitFor(() =>
    expect(platformRequest).toHaveBeenCalledWith(
      "/tasks/task-current/answers",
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
    ),
  );
  expect(useDetails.getState().open).toBe(false);
});

test("a failed answer preserves input across live snapshots and allows retry without duplicate submission", async () => {
  page();
  const input = await screen.findByRole("textbox", { name: /补充回答/ });
  fireEvent.change(input, { target: { value: "中文，保留英文术语" } });
  vi.mocked(platformRequest).mockRejectedValueOnce(new Error("提交暂时失败"));
  fireEvent.click(screen.getByRole("button", { name: "提交回答" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("提交暂时失败");
  act(() => useChat.getState().snapshot(structuredClone(source.snapshot)));
  expect(screen.getByRole("textbox", { name: /补充回答/ })).toHaveValue(
    "中文，保留英文术语",
  );
  fireEvent.click(screen.getByRole("button", { name: "提交回答" }));
  await screen.findByText("回答已提交，等待任务更新。");
  expect(screen.getByRole("button", { name: "提交回答" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "提交回答" }));
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.filter(([, method]) => method === "POST"),
  ).toHaveLength(2);
});

test("child questions with reused call IDs are separately answerable in chat", async () => {
  source.snapshot.pending_actions!.push({
    task_id: "child-task",
    parent_id: "task-current",
    name: "协作者",
    actions: [
      {
        kind: "question",
        shared: false,
        deadline: Date.now() + 60000,
        pause_id: "batch-a",
        call_id: "question-call",
        questions: [
          {
            id: "scope",
            question: "协作者需要什么范围？",
            multi_select: false,
            options: [],
          },
        ],
      },
    ],
  });
  page();
  await screen.findByText("协作者需要什么范围？");
  const cards = screen.getAllByLabelText("等待你的回答");
  expect(cards).toHaveLength(2);
  const child = cards.find((card) =>
    within(card).queryByText("协作者需要什么范围？"),
  )!;
  fireEvent.change(within(child).getByRole("textbox"), {
    target: { value: "全部" },
  });
  fireEvent.click(within(child).getByRole("button", { name: "提交回答" }));
  await waitFor(() =>
    expect(platformRequest).toHaveBeenCalledWith(
      "/tasks/child-task/answers",
      "POST",
      {
        pause_id: "batch-a",
        call_id: "question-call",
        answer: {
          kind: "question",
          share_answer: false,
          answers: [{ id: "scope", selected: [], custom: "全部" }],
        },
      },
    ),
  );
  expect(screen.getByRole("radio", { name: "中文" })).toBeEnabled();
});

test("live questions appear before their tool message and stay answerable without duplication", async () => {
  const message = source.snapshot.messages.pop()!;
  source.snapshot.pending_actions = [];
  page();
  await screen.findByText("请确认语言");
  act(() => source.writeComposer("尚未发送的草稿"));
  const live = {
    ...source.snapshot,
    pending_actions: [
      {
        task_id: "task-current",
        parent_id: null,
        name: "OrchMesh",
        actions: [
          {
            kind: "question" as const,
            shared: false,
            deadline: Date.now() + 60000,
            pause_id: "batch-a",
            call_id: "question-call",
            questions,
          },
        ],
      },
    ],
  };
  act(() => useChat.getState().snapshot(live));
  await screen.findByRole("radio", { name: "中文" });
  fireEvent.change(screen.getByRole("textbox", { name: /补充回答/ }), {
    target: { value: "尚未提交的答案" },
  });
  act(() =>
    useChat
      .getState()
      .snapshot({ ...live, messages: [...live.messages, message] }),
  );
  expect(screen.getAllByRole("radio", { name: "中文" })).toHaveLength(1);
  expect(screen.getByRole("textbox", { name: /补充回答/ })).toHaveValue(
    "尚未提交的答案",
  );
  await waitFor(() =>
    expect(screen.getByRole("textbox", { name: "消息内容" })).toHaveTextContent(
      "尚未发送的草稿",
    ),
  );
  expect(useDetails.getState().open).toBe(false);
});

test("model arguments alone never enable answers, and stopped questions disappear", async () => {
  source.snapshot.pending_actions = [];
  page();
  await screen.findByText("希望使用哪种语言？");
  expect(screen.queryByRole("radio")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "提交回答" }),
  ).not.toBeInTheDocument();
  act(() =>
    useChat.getState().snapshot({
      ...source.snapshot,
      status: "cancelled",
      messages: source.snapshot.messages.map((m) =>
        m.role === "assistant" ? { ...m, status: "cancelled" } : m,
      ),
    }),
  );
  expect(screen.getByText("提问已结束")).toBeInTheDocument();
  expect(screen.queryByText("已回答")).not.toBeInTheDocument();
});

test.each(["archived", "legacy"])(
  "%s chats display questions with disabled controls",
  async (mode) => {
    source.snapshot.read_only = mode === "legacy";
    page(mode === "archived");
    expect(await screen.findByRole("radio", { name: "中文" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "提交回答" })).toBeDisabled();
    expect(
      screen.queryByRole("textbox", { name: "消息内容" }),
    ).not.toBeInTheDocument();
  },
);

test("an expired question is not an answer and normal chat input is available", async () => {
  source.snapshot = {
    ...source.snapshot,
    status: "expired",
    pending_actions: [],
  };
  page();
  await screen.findByText(/等待已超时/);
  expect(
    screen.queryByRole("button", { name: "提交回答" }),
  ).not.toBeInTheDocument();
  expect(screen.queryByText("已回答")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "停止生成" }),
  ).not.toBeInTheDocument();
  act(() => source.writeComposer("现在回复：中文"));
  expect(screen.getByRole("button", { name: "发送消息" })).toBeEnabled();
});

test("a new pause with the same provider call id never inherits an old draft or submission", async () => {
  page();
  const input = await screen.findByRole("textbox", { name: /补充回答/ });
  fireEvent.change(input, { target: { value: "只回答第一批" } });
  fireEvent.click(screen.getByRole("button", { name: "提交回答" }));
  await screen.findByText("回答已提交，等待任务更新。");
  const next = structuredClone(source.snapshot);
  next.pending_actions![0].actions[0].pause_id = "batch-b";
  act(() => useChat.getState().snapshot(next));
  expect(screen.getByRole("textbox", { name: /补充回答/ })).toHaveValue("");
  fireEvent.click(screen.getByRole("radio", { name: "英文" }));
  fireEvent.click(screen.getByRole("button", { name: "提交回答" }));
  await waitFor(() =>
    expect(platformRequest).toHaveBeenCalledWith(
      "/tasks/task-current/answers",
      "POST",
      expect.objectContaining({ pause_id: "batch-b" }),
    ),
  );
});

test("unconfirmed external effects are acknowledged separately without requesting another execution", async () => {
  source.snapshot.notices = [notice];
  source.snapshot.pending_actions![0].actions = [
    {
      call_id: "effect",
      pause_id: "check",
      kind: "review",
      tool: "run_command",
      operation_id: "cmd-1",
    },
  ];
  page();
  const button = await screen.findByRole("button", {
    name: "我已知晓，继续任务",
  });
  expect(screen.getByText(/无法确认/)).toHaveTextContent(/运行命令/);
  fireEvent.click(button);
  await waitFor(() =>
    expect(platformRequest).toHaveBeenCalledWith(
      "/tasks/task-current/answers",
      "POST",
      {
        call_id: "effect",
        pause_id: "check",
        answer: { kind: "review", acknowledge: true },
      },
    ),
  );
  await waitFor(() => expect(button).toBeDisabled());
  act(() =>
    useChat.getState().snapshot({
      ...source.snapshot,
      pending_actions: [],
      notices: [{ ...notice, acknowledged: true }],
    }),
  );
  expect(
    screen.queryByRole("button", { name: "我已知晓，继续任务" }),
  ).not.toBeInTheDocument();
  expect(screen.getByText(/你已知晓，结果仍未知/)).toBeInTheDocument();
  act(() =>
    useChat.getState().snapshot({
      ...source.snapshot,
      pending_actions: [],
      notices: [],
    }),
  );
  expect(screen.queryByText(/无法确认/)).not.toBeInTheDocument();
});

test("one approval is scoped to its immutable invocation and cannot clear the next pause", async () => {
  source.snapshot.pending_actions![0].actions.push(approval);
  page();
  const allow = await screen.findByRole("button", { name: "允许这一次" });
  const card = within(screen.getByLabelText("审批本次操作"));
  expect(card.getByText(approval.host)).toBeVisible();
  expect(card.getByText(approval.tool)).toBeVisible();
  expect(card.getByText(approval.connection)).toBeVisible();
  expect(card.getByLabelText("本次调用参数").textContent).toBe(
    approval.arguments,
  );
  expect(card.queryByRole("img")).not.toBeInTheDocument();
  let finish!: () => void;
  vi.mocked(platformRequest).mockReturnValueOnce(
    new Promise<void>((done) => {
      finish = done;
    }),
  );
  fireEvent.click(allow);
  fireEvent.click(allow);
  expect(allow).toBeDisabled();
  expect(card.getByRole("button", { name: "拒绝" })).toBeDisabled();
  expect(screen.getByRole("radio", { name: "中文" })).toBeEnabled();
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.filter(([, method]) => method === "POST"),
  ).toEqual([
    [
      "/tasks/task-current/answers",
      "POST",
      {
        pause_id: "batch-a",
        call_id: "publish",
        answer: { kind: "approval", approved: true },
      },
    ],
  ]);
  const next = structuredClone(source.snapshot);
  next.pending_actions![0].actions = [
    { ...approval, pause_id: "batch-b", arguments: '{"title":"new"}' },
  ];
  act(() => useChat.getState().snapshot(next));
  await act(async () => finish());
  expect(screen.getByLabelText("本次调用参数")).toHaveTextContent("new");
  expect(screen.getByRole("button", { name: "允许这一次" })).toBeEnabled();
  expect(screen.queryByText(/决定已提交/)).not.toBeInTheDocument();
});

test("reconnection requires fresh authority, preserves local input and handles revocation", async () => {
  source.snapshot.pending_actions![0].actions = [approval];
  page();
  const reason = await screen.findByRole("textbox", { name: /拒绝原因/ });
  const reject = screen.getByRole("button", { name: "拒绝" });
  const stream = vi.mocked(connectEvents).mock.calls.at(-1)![1];
  fireEvent.change(reason, { target: { value: "先修订" } });
  act(() => stream.disconnected());
  expect(reject).toBeDisabled();
  expect(reason).toBeDisabled();
  act(() => {
    stream.update(JSON.stringify({ type: "snapshot", ...source.snapshot }));
  });
  expect(reason).toHaveValue("先修订");
  expect(reject).toBeEnabled();
  act(() => {
    stream.update(
      JSON.stringify({ type: "snapshot", ...source.snapshot, read_only: true }),
    );
  });
  expect(reject).toBeDisabled();
  expect(reason).toBeDisabled();
  fireEvent.click(reject);
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([, method]) => method === "POST"),
  ).toBe(false);
});

test.each(["expired", "cancelled"] as const)(
  "%s drops actions even with stale cards and retains unconfirmed operations",
  async (status) => {
    source.snapshot.pending_actions![0].actions.push(approval);
    source.snapshot.notices = [notice];
    page();
    await screen.findByRole("button", { name: "允许这一次" });
    act(() => useChat.getState().snapshot({ ...source.snapshot, status }));
    expect(
      screen.queryByRole("button", { name: "允许这一次" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.getByText(/无法确认/)).toBeVisible();
    expect(screen.getByText("cmd-1")).toBeVisible();
    expect(
      screen.queryByRole("button", { name: "我已知晓，继续任务" }),
    ).not.toBeInTheDocument();
  },
);

test("a stopped approved call with a receipt stays visible without a retry or an unknown status", async () => {
  page();
  await screen.findByRole("radio", { name: "中文" });
  const recorded = {
    ...notice,
    tool: approval.tool,
    receipt_recorded: true,
  };
  act(() =>
    useChat.getState().snapshot({
      ...source.snapshot,
      notices: [recorded],
      status: "cancelled",
    }),
  );
  expect(screen.getByText(/已收到.*回执/)).toBeVisible();
  expect(screen.getByText(/停止任务不会撤回/)).toBeVisible();
  expect(screen.getByText("cmd-1")).toBeVisible();
  expect(screen.queryByText(/无法确认/)).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: /允许这一次|我已知晓/ }),
  ).not.toBeInTheDocument();
});

test("stop waits for cleanup across reconnect and never revives pending decisions", async () => {
  source.snapshot.notices = [notice];
  page();
  await screen.findByRole("radio", { name: "中文" });
  vi.mocked(api.POST).mockResolvedValueOnce({
    data: { status: "cancelling" },
    response: new Response(),
  });
  fireEvent.click(screen.getByRole("button", { name: "停止生成" }));
  await screen.findByText(/正在停止/);
  const stream = vi.mocked(connectEvents).mock.calls.at(-1)![1];
  act(() => stream.disconnected());
  act(() => {
    stream.update(
      JSON.stringify({
        type: "snapshot",
        ...source.snapshot,
        status: "waiting",
      }),
    );
  });
  expect(screen.getByText(/正在停止/)).toBeVisible();
  expect(screen.queryByRole("radio")).not.toBeInTheDocument();
  expect(screen.queryByText(/^已停止/)).not.toBeInTheDocument();
  expect(screen.getByText("cmd-1")).toBeVisible();
  act(() => {
    stream.update(
      JSON.stringify({
        type: "snapshot",
        ...source.snapshot,
        status: "cancelled",
        pending_actions: [],
      }),
    );
  });
  expect(screen.getByText(/^已停止/)).toBeVisible();
  expect(screen.queryByText(/正在停止/)).not.toBeInTheDocument();
  expect(screen.getByText("cmd-1")).toBeVisible();
});

test("a historical unknown receipt is read-only and never described as a failure", async () => {
  source.snapshot = {
    ...source.snapshot,
    status: "succeeded",
    pending_actions: [],
    messages: [
      {
        id: "task-current:1",
        timestamp: 1,
        role: "assistant",
        status: "succeeded",
        task_id: "task-current",
        content: [
          {
            type: "tool-call",
            toolName: approval.tool,
            toolCallId: "publish",
            args: {},
            isError: true,
            result: JSON.stringify({
              kind: "orchmesh.unknown.v1",
              unknown: true,
            }),
          },
        ],
      },
    ],
  };
  page();
  expect(await screen.findByText(/当时结果未知/)).toBeVisible();
  expect(screen.queryByText("执行失败")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "允许这一次" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "我已知晓，继续任务" }),
  ).not.toBeInTheDocument();
});
