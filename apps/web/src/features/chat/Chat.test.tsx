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
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useDetails } from "@/features/observation/detailsStore";
import { useChat, type Snapshot } from "./store";
import { Chat } from "./Chat";
import type { connectEvents } from "@/lib/events";
import { platformRequest } from "@/lib/platform";

const { get, post, connect, send, mounts } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  connect: vi.fn(),
  send: vi.fn(),
  mounts: { current: 0 },
}));
vi.mock("@/lib/api", () => ({ api: { GET: get, POST: post } }));
vi.mock("@/lib/events", () => ({ connectEvents: connect }));
vi.mock("./commands", () => ({ sendPrompt: send }));
vi.mock("./ReasoningSettings", () => ({ ReasoningSettings: () => null }));
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
vi.mock("@/features/observation/hooks", () => ({
  useAgentGraph: () => ({
    data: { nodes: [], edges: [], calls: [] },
    connection: "live",
    retry: vi.fn(),
  }),
}));
vi.mock("@/components/assistant-ui/elements/thread.aui", async () => {
  const {
    ComposerPrimitive,
    ThreadPrimitive,
    MessagePrimitive,
    useAuiState,
    useAui,
  } = await import("@assistant-ui/react");
  const { useEffect } = await import("react");
  type Footer = React.ComponentType | undefined;
  function QuoteForTest() {
    const aui = useAui();
    return (
      <button
        onClick={() =>
          aui.thread
            .composer()
            .setQuote({ text: "引用原文", messageId: "pi-msg:1" })
        }
      >
        引用历史回复
      </button>
    );
  }
  function Message({ Footer }: { Footer: Footer }) {
    const role = useAuiState((state) => state.message.role);
    const content = useAuiState((state) => state.message.content);
    return (
      <MessagePrimitive.Root>
        <p>
          {content
            .filter((part) => part.type === "text")
            .map((part) => part.text)
            .join("")}
        </p>
        {role === "assistant" && Footer && <Footer />}
      </MessagePrimitive.Root>
    );
  }
  return {
    Thread: ({
      components,
      composerActions,
      readOnly,
    }: {
      components: { AssistantMessageFooter?: Footer };
      composerActions: React.ReactNode;
      readOnly: boolean;
    }) => {
      useEffect(() => {
        mounts.current++;
      }, []);
      return (
        <ThreadPrimitive.Root>
          <ThreadPrimitive.Messages>
            {() => <Message Footer={components.AssistantMessageFooter} />}
          </ThreadPrimitive.Messages>
          {!readOnly && (
            <ComposerPrimitive.Root>
              {composerActions}
              <QuoteForTest />
              <ComposerPrimitive.Quote>
                <ComposerPrimitive.QuoteText />
                <ComposerPrimitive.QuoteDismiss>
                  取消引用
                </ComposerPrimitive.QuoteDismiss>
              </ComposerPrimitive.Quote>
              <ComposerPrimitive.Input aria-label="草稿" />
              <ComposerPrimitive.Send>发送测试</ComposerPrimitive.Send>
              <ComposerPrimitive.Cancel>停止测试</ComposerPrimitive.Cancel>
            </ComposerPrimitive.Root>
          )}
        </ThreadPrimitive.Root>
      );
    },
  };
});

let snapshot: Snapshot;
let subscription: Parameters<typeof connectEvents>[1];
let controller: AbortController;
const clients: QueryClient[] = [];
beforeEach(() => {
  mounts.current = 0;
  snapshot = {
    status: "running",
    run_id: "task-current",
    cursor: 0,
    messages: [
      {
        role: "user",
        content: "重复的问题",
        timestamp: 1,
        task_id: "task-old",
      },
      {
        role: "assistant",
        content: [{ type: "text", text: "历史回复" }],
        timestamp: 2,
        task_id: "task-old",
        stopReason: "stop",
      },
      {
        role: "user",
        content: "重复的问题",
        timestamp: 3,
        task_id: "task-current",
      },
      {
        role: "assistant",
        content: [{ type: "text", text: "当前回复" }],
        timestamp: 4,
        task_id: "task-current",
      },
    ],
  };
  get.mockImplementation(async () => ({
    data: snapshot,
    response: new Response(null, { status: 200 }),
  }));
  post.mockResolvedValue({});
  vi.mocked(platformRequest).mockImplementation(async (path) =>
    path.includes("/inputs?delegable=true")
      ? [
          { id: "first", name: "报价.csv", size: 128 },
          { id: "second", name: "报价.csv", size: 17 },
          { id: "private", name: "底价.csv", size: 1024 },
        ]
      : { skills: [] },
  );
  send.mockResolvedValue("task-new");
  connect.mockImplementation(
    (_url: string, callbacks: Parameters<typeof connectEvents>[1]) => {
      subscription = callbacks;
      controller = new AbortController();
      return controller;
    },
  );
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  useChat.getState().reset();
  useDetails.getState().reset();
  localStorage.clear();
  vi.clearAllMocks();
});
function page(archived = false, expectedVersion?: string, canDelegate = true) {
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(query);
  function Layout() {
    const open = useDetails((state) => state.open);
    return (
      <>
        <button
          onClick={() =>
            useDetails.getState().show({ conversationId: "conversation" })
          }
        >
          详情
        </button>
        <Chat
          id="conversation"
          ownerId="owner"
          onUnauthorized={vi.fn()}
          archived={archived}
          expectedVersion={expectedVersion}
          canDelegate={canDelegate}
        />
        {open && <aside aria-label="详情测试">详情已打开</aside>}
      </>
    );
  }
  render(
    <QueryClientProvider client={query}>
      <Layout />
    </QueryClientProvider>,
  );
}

test("opening and closing header details preserves the live chat, draft and stop subscription", async () => {
  page();
  await screen.findByText("历史回复");
  fireEvent.change(screen.getByRole("textbox", { name: "草稿" }), {
    target: { value: "尚未发送的草稿" },
  });
  fireEvent.click(screen.getByRole("button", { name: "详情" }));
  expect(useDetails.getState().target).toEqual({
    conversationId: "conversation",
  });
  expect(screen.getByRole("complementary", { name: "详情测试" })).toBeTruthy();
  expect(screen.getByRole("textbox", { name: "草稿" })).toHaveValue(
    "尚未发送的草稿",
  );
  expect(screen.queryByRole("tablist")).toBeNull();
  act(() =>
    subscription.update(
      JSON.stringify({
        type: "snapshot",
        ...snapshot,
        messages: [
          ...snapshot.messages.slice(0, -1),
          {
            ...snapshot.messages.at(-1),
            content: [{ type: "text", text: "继续收到的当前回复" }],
          },
        ],
      }),
    ),
  );
  await screen.findByText("继续收到的当前回复");
  expect(useDetails.getState().target?.conversationId).toBe("conversation");
  act(() => useDetails.getState().close());
  expect(screen.getByRole("textbox", { name: "草稿" })).toHaveValue(
    "尚未发送的草稿",
  );
  expect(mounts.current).toBe(1);
  expect(get).toHaveBeenCalledOnce();
  expect(connect).toHaveBeenCalledOnce();
  expect(controller.signal.aborted).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "停止测试" }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith(
      "/api/conversations/{conversation_id}/stop",
      {
        params: { path: { conversation_id: "conversation" } },
        body: { task_id: "task-current" },
      },
    ),
  );
  expect(send).not.toHaveBeenCalled();
});

test("sending another request keeps details open and the chat mounted", async () => {
  snapshot = { ...snapshot, status: "succeeded", run_id: null };
  page();
  await screen.findByText("历史回复");
  fireEvent.click(screen.getByRole("button", { name: "详情" }));
  fireEvent.change(screen.getByRole("textbox", { name: "草稿" }), {
    target: { value: "接着处理" },
  });
  fireEvent.click(screen.getByRole("button", { name: "发送测试" }));
  await waitFor(() =>
    expect(send).toHaveBeenCalledWith(
      "conversation",
      "接着处理",
      { skills: [] },
      undefined,
      undefined,
      [],
    ),
  );
  expect(useDetails.getState().target?.conversationId).toBe("conversation");
  expect(useDetails.getState().open).toBe(true);
  expect(mounts.current).toBe(1);
  expect(connect).toHaveBeenCalledOnce();
});

test("the native composer quote is included when asking a follow-up", async () => {
  snapshot = { ...snapshot, status: "succeeded" };
  page();
  await screen.findByText("历史回复");
  fireEvent.click(screen.getByRole("button", { name: "引用历史回复" }));
  expect(screen.getByText("引用原文")).toBeVisible();
  fireEvent.change(screen.getByRole("textbox", { name: "草稿" }), {
    target: { value: "解释一下" },
  });
  fireEvent.click(screen.getByRole("button", { name: "发送测试" }));
  await waitFor(() =>
    expect(send).toHaveBeenCalledWith(
      "conversation",
      "解释一下",
      { skills: [] },
      "引用原文",
      undefined,
      [],
    ),
  );
});

test("dismissing a quote sends the question without the discarded context", async () => {
  snapshot = { ...snapshot, status: "succeeded" };
  page();
  await screen.findByText("历史回复");
  fireEvent.click(screen.getByRole("button", { name: "引用历史回复" }));
  fireEvent.click(screen.getByRole("button", { name: "取消引用" }));
  expect(screen.queryByText("引用原文")).toBeNull();
  fireEvent.change(screen.getByRole("textbox", { name: "草稿" }), {
    target: { value: "继续" },
  });
  fireEvent.click(screen.getByRole("button", { name: "发送测试" }));
  await waitFor(() =>
    expect(send).toHaveBeenCalledWith(
      "conversation",
      "继续",
      { skills: [] },
      undefined,
      undefined,
      [],
    ),
  );
});

test("archived chat can inspect provenanced replies while its composer remains absent", async () => {
  page(true);
  await screen.findByText("历史回复");
  expect(screen.queryByRole("textbox")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "详情" }));
  expect(useDetails.getState().target?.conversationId).toBe("conversation");
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(send).not.toHaveBeenCalled();
  expect(post).not.toHaveBeenCalled();
});

test("stopping during admission waits for this submission's own task id", async () => {
  snapshot = { ...snapshot, status: "succeeded", run_id: "task-previous" };
  let admit!: (value: string) => void;
  send.mockReturnValueOnce(
    new Promise<string>((resolve) => {
      admit = resolve;
    }),
  );
  page();
  await screen.findByText("历史回复");
  fireEvent.change(screen.getByRole("textbox", { name: "草稿" }), {
    target: { value: "新请求" },
  });
  fireEvent.click(screen.getByRole("button", { name: "发送测试" }));
  await waitFor(() => expect(send).toHaveBeenCalledOnce());
  fireEvent.click(await screen.findByRole("button", { name: "停止测试" }));
  expect(post).not.toHaveBeenCalled();
  await act(async () => admit("task-new"));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith(
      "/api/conversations/{conversation_id}/stop",
      {
        params: { path: { conversation_id: "conversation" } },
        body: { task_id: "task-new" },
      },
    ),
  );
});

test("a rejected stale version invalidates the market without replaying the prompt", async () => {
  snapshot = { ...snapshot, status: "succeeded", run_id: null };
  send.mockRejectedValueOnce(new Error("智能体已更新，请确认版本。"));
  page(false, "v1");
  const query = clients[0];
  query.setQueryData(["agents", "market"], [{ published_version: "v1" }]);
  await screen.findByText("历史回复");
  fireEvent.change(screen.getByRole("textbox", { name: "草稿" }), {
    target: { value: "旧窗口发起下一项" },
  });
  fireEvent.click(screen.getByRole("button", { name: "发送测试" }));
  expect(await screen.findByText("智能体已更新，请确认版本。")).toBeVisible();
  expect(query.getQueryState(["agents", "market"])?.isInvalidated).toBe(true);
  expect(send).toHaveBeenCalledWith(
    "conversation",
    "旧窗口发起下一项",
    { skills: [] },
    undefined,
    "v1",
    [],
  );
  expect(send).toHaveBeenCalledOnce();
});

test("a file grant survives a rejected send and resets on task admission", async () => {
  snapshot = { ...snapshot, status: "succeeded", run_id: null };
  send.mockRejectedValueOnce(new Error("请重试"));
  page();
  await screen.findByText("历史回复");
  fireEvent.click(screen.getByRole("button", { name: "添加附件" }));
  const files = await screen.findAllByRole("checkbox", { name: /报价.csv/ });
  expect(files).toHaveLength(2);
  expect(files[0]).toHaveAccessibleName(/#first/);
  expect(files[1]).toHaveAccessibleName(/#second/);
  for (const file of files) expect(file).not.toBeChecked();
  fireEvent.click(files[1]);
  expect(files[0]).not.toBeChecked();
  fireEvent.keyDown(files[1], { key: "Escape" });
  const button = () => screen.getByRole("button", { name: "发送测试" });
  fireEvent.change(screen.getByRole("textbox", { name: "草稿" }), {
    target: { value: "询价" },
  });
  fireEvent.click(button());
  await screen.findByText("请重试");
  expect(
    screen.getByRole("button", { name: /本次可转交 1 个文件/ }),
  ).toBeVisible();
  fireEvent.click(button());
  await waitFor(() => expect(send).toHaveBeenCalledTimes(2));
  expect(send.mock.calls.map((args) => args[5])).toEqual([
    ["second"],
    ["second"],
  ]);
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "添加附件" })).toBeVisible(),
  );
});

test("upload refreshes the list without granting access and selections stay in this chat only", async () => {
  snapshot = { ...snapshot, status: "succeeded", run_id: null };
  const uploaded = {
    id: "quote",
    name: "报价.csv",
    size: 2,
    path: "@artifacts/quote/报价.csv",
  };
  let received = false;
  vi.mocked(platformRequest).mockImplementation(async (path, method, body) => {
    if (path === "/conversations/conversation/inputs" && method === "POST") {
      received = body instanceof FormData && body.has("file");
      return uploaded;
    }
    if (path.endsWith("/inputs?delegable=true"))
      return received ? [uploaded] : [];
    return { skills: [] };
  });
  page();
  await screen.findByText("历史回复");
  fireEvent.click(screen.getByRole("button", { name: "添加附件" }));
  fireEvent.change(await screen.findByLabelText(/上传任务附件/), {
    target: { files: [new File(["42"], uploaded.name)] },
  });
  const file = await screen.findByRole("checkbox", {
    name: /报价.csv.*刚上传/,
  });
  expect(file).not.toBeChecked();
  fireEvent.click(file);
  expect(file).toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "清空" }));
  expect(file).not.toBeChecked();
  fireEvent.click(file);
  cleanup();
  page();
  await screen.findByText("历史回复");
  fireEvent.click(screen.getByRole("button", { name: "添加附件" }));
  expect(
    await screen.findByRole("checkbox", { name: /报价.csv/ }),
  ).not.toBeChecked();
});

test("assistants without collaboration only list uploads", async () => {
  snapshot = { ...snapshot, status: "succeeded" };
  vi.mocked(platformRequest).mockImplementation(async (path) =>
    path.endsWith("/inputs")
      ? [{ id: "upload", name: "私有.csv" }]
      : { skills: [] },
  );
  page(false, "version", false);
  await screen.findByText("历史回复");
  fireEvent.click(screen.getByRole("button", { name: "添加附件" }));
  await screen.findByText(/私有.csv/);
  expect(screen.queryByRole("checkbox")).toBeNull();
});
