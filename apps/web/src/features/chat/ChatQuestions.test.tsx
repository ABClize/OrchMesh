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
    GET: vi.fn(async () => ({
      data: source.snapshot,
      response: new Response(null, { status: 200 }),
    })),
    POST: vi.fn(async () => ({})),
  },
}));
vi.mock("@/lib/events", () => ({ connectEvents: () => new AbortController() }));
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
vi.mock("./ReasoningSettings", () => ({ ReasoningSettings: () => null }));
vi.mock("../platform/TaskInputs", () => ({ TaskInputs: () => null }));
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
    options: [{ label: "中文" }, { label: "英文" }],
  },
];
let query: QueryClient;
beforeEach(() => {
  query = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  source.snapshot = {
    pending_questions: [
      {
        task_id: "task-current",
        parent_id: null,
        name: "OrchMesh",
        questions: [{ pauseId: "batch-a", callId: "question-call", questions }],
      },
    ],
    status: "running",
    run_id: "task-current",
    cursor: 0,
    messages: [
      { role: "user", content: "请确认语言", task_id: "task-current" },
      {
        role: "assistant",
        task_id: "task-current",
        content: [
          { type: "text", text: "请先选择语言。" },
          {
            type: "toolCall",
            id: "question-call",
            name: "ask_user_question",
            arguments: { questions },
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
  source.snapshot.pending_questions!.push({
    task_id: "child-task",
    parent_id: "task-current",
    name: "协作者",
    questions: [
      {
        pauseId: "batch-a",
        callId: "question-call",
        questions: [{ id: "scope", question: "协作者需要什么范围？" }],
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
        answer: { answers: [{ id: "scope", selected: [], custom: "全部" }] },
      },
    ),
  );
  expect(screen.getByRole("radio", { name: "中文" })).toBeEnabled();
});

test("live questions appear in chat before the tool message arrives and move there without duplication", async () => {
  const message = source.snapshot.messages.pop()!;
  source.snapshot.pending_questions = [];
  page();
  await screen.findByText("请确认语言");
  act(() => source.writeComposer("尚未发送的草稿"));
  const live = {
    ...source.snapshot,
    pending_questions: [
      {
        task_id: "task-current",
        parent_id: null,
        name: "OrchMesh",
        questions: [{ pauseId: "batch-a", callId: "question-call", questions }],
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
  source.snapshot.pending_questions = [];
  page();
  await screen.findByText("希望使用哪种语言？");
  expect(screen.queryByRole("radio")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "提交回答" }),
  ).not.toBeInTheDocument();
  act(() =>
    useChat
      .getState()
      .snapshot({ ...source.snapshot, status: "cancelled", run_id: null }),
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
    pending_questions: [],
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
  next.pending_questions![0].questions[0].pauseId = "batch-b";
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
  source.snapshot.pending_questions![0].questions = [
    {
      callId: "effect",
      pauseId: "check",
      review: true,
      tool: "run_command",
      questions: [],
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
      { call_id: "effect", pause_id: "check", answer: { acknowledge: true } },
    ),
  );
  await waitFor(() => expect(button).toBeDisabled());
});
