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
import { draftKey } from "./localDrafts";
import type { connectEvents } from "@/lib/events";
import { platformRequest } from "@/lib/platform";

const { get, post, connect, send, mounts, graph } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  connect: vi.fn(),
  send: vi.fn(),
  mounts: { current: 0 },
  graph: { root: "" },
}));
vi.mock("@/lib/api", () => ({ api: { GET: get, POST: post } }));
vi.mock("@/lib/events", () => ({ connectEvents: connect }));
vi.mock("./commands", () => ({ sendPrompt: send }));
vi.mock("./ReasoningSettings", () => ({ ReasoningSettings: () => null }));
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
vi.mock("@/features/observation/hooks", () => ({
  useAgentGraph: () => ({
    data: {
      nodes: [],
      edges: [],
      calls: graph.root
        ? [{ id: graph.root, parent_id: null, conversation_id: "conversation" }]
        : [],
    },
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
            .setQuote({ text: "引用原文", messageId: "task-old:1" })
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
      composerHeader,
      readOnly,
    }: {
      components: { AssistantMessageFooter?: Footer };
      composerActions: React.ReactNode;
      composerHeader: React.ReactNode;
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
              {composerHeader}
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
let autoSnapshot: boolean;
let subscription: Parameters<typeof connectEvents>[1];
let controller: AbortController;
const clients: QueryClient[] = [];
beforeEach(() => {
  mounts.current = 0;
  graph.root = "";
  autoSnapshot = true;
  snapshot = {
    status: "running",
    task_id: "task-current",
    read_only: false,
    messages: [
      {
        role: "user",
        content: "重复的问题",
        id: "task-old:0",
        timestamp: 1,
        task_id: "task-old",
      },
      {
        role: "assistant",
        content: [{ type: "text", text: "历史回复" }],
        id: "task-old:1",
        timestamp: 2,
        status: "succeeded",
        task_id: "task-old",
      },
      {
        role: "user",
        content: "重复的问题",
        id: "task-current:0",
        timestamp: 3,
        task_id: "task-current",
      },
      {
        role: "assistant",
        content: [{ type: "text", text: "当前回复" }],
        id: "task-current:1",
        timestamp: 4,
        status: "running",
        task_id: "task-current",
      },
    ],
  };
  post.mockReset().mockResolvedValue({});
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
      if (autoSnapshot && useChat.getState().status !== "accepted") {
        callbacks.update(JSON.stringify({ type: "snapshot", ...snapshot }));
      }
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
function page(
  archived = false,
  expectedVersion?: string,
  canDelegate = true,
  id = "conversation",
) {
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  query.setQueryData(["model"], {
    default_model: "fast",
    models: [{ id: "fast", name: "Fast", efforts: [] }],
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
          id={id}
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
        type: "task",
        ...snapshot,
        messages: [
          snapshot.messages[2],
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
  expect(get).not.toHaveBeenCalled();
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
  snapshot = { ...snapshot, status: "succeeded" };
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
      expect.any(Function),
    ),
  );
  expect(useDetails.getState().target?.conversationId).toBe("conversation");
  expect(useDetails.getState().open).toBe(true);
  expect(mounts.current).toBe(1);
  expect(connect).toHaveBeenCalledTimes(2);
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
      expect.any(Function),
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
      expect.any(Function),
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
  snapshot = { ...snapshot, status: "succeeded", task_id: "task-previous" };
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
  snapshot = { ...snapshot, status: "succeeded" };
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
  expect(connect).toHaveBeenCalledOnce();
  expect(send).toHaveBeenCalledWith(
    "conversation",
    "旧窗口发起下一项",
    { skills: [] },
    undefined,
    "v1",
    [],
    expect.any(Function),
  );
  expect(send).toHaveBeenCalledOnce();
});

test("a file grant survives a rejected send and resets on task admission", async () => {
  snapshot = { ...snapshot, status: "succeeded" };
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

test("the picker waits for fresh results and identifies same-name files by source and time", async () => {
  snapshot = { ...snapshot, status: "succeeded" };
  const original = {
    name: "采购.csv",
    size: 20,
    id: "original",
    source: "upload",
    created_at: new Date(2026, 11, 23, 9).toISOString(),
    path: "@artifacts/original/采购.csv",
  };
  const revised = {
    ...original,
    id: "revised",
    source: "delivery",
    created_at: new Date(2026, 11, 24, 9).toISOString(),
    path: "@artifacts/revised/采购.csv",
  };
  let finish!: () => void;
  const refresh = new Promise((resolve) => {
    finish = () => resolve([revised, original]);
  });
  let requests = 0;
  vi.mocked(platformRequest).mockImplementation(async (path) => {
    if (!path.includes("/inputs")) return { skills: [] };
    return ++requests === 1 ? [original] : refresh;
  });
  page();
  await screen.findByText("历史回复");
  const open = () =>
    fireEvent.click(screen.getByRole("button", { name: "添加附件" }));
  open();
  fireEvent.keyDown(await screen.findByRole("checkbox"), { key: "Escape" });
  open();
  expect(screen.queryByRole("checkbox")).toBeNull();
  finish();
  const files = await screen.findAllByRole("checkbox");
  expect(files[0]).toHaveAccessibleName(/采购.csv.*助手交付.*12\/24/);
  expect(files[1]).toHaveAccessibleName(/采购.csv.*上传.*12\/23/);
  for (const file of files) expect(file).not.toBeChecked();
  expect(
    screen.getByRole("button", { name: /下载核对 采购.csv.*助手交付/ }),
  ).toBeVisible();
});

test("upload refreshes the list without granting access and selections stay in this chat only", async () => {
  snapshot = { ...snapshot, status: "succeeded" };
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

test("closing the attachment menu cannot submit a draft by button or Enter during upload", async () => {
  snapshot = { ...snapshot, status: "succeeded" };
  let finish!: () => void;
  const upload = new Promise((resolve) => {
    finish = () => resolve({ id: "invoice", name: "发票.pdf" });
  });
  vi.mocked(platformRequest).mockImplementation(async (path, method) => {
    if (method === "POST") return upload;
    return path.includes("/inputs") ? [] : { skills: [] };
  });
  page();
  await screen.findByText("历史回复");
  const input = screen.getByRole("textbox", { name: "草稿" });
  const button = screen.getByRole("button", { name: "发送测试" });
  fireEvent.change(input, { target: { value: "分析发票" } });
  expect(button).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "添加附件" }));
  const picker = await screen.findByLabelText(/上传任务附件/);
  fireEvent.change(picker, {
    target: { files: [new File(["42"], "发票.pdf")] },
  });
  expect(screen.getByLabelText("任务附件")).toHaveTextContent(/正在上传/);
  fireEvent.keyDown(picker, { key: "Escape" });
  expect(screen.queryByLabelText("任务附件")).toBeNull();
  expect(button).toBeDisabled();
  expect(screen.getByText("发票.pdf")).toBeVisible();
  expect(screen.getByText(/正在上传/)).toBeVisible();
  fireEvent.click(button);
  fireEvent.keyDown(input, { key: "Enter" });
  expect(send).not.toHaveBeenCalled();
  expect(input).toHaveValue("分析发票");
  await act(async () => finish());
  expect(screen.getByText(/已上传/)).toBeVisible();
  expect(button).toBeEnabled();
  expect(send).not.toHaveBeenCalled();
  fireEvent.keyDown(input, { key: "Enter" });
  await waitFor(() => expect(send).toHaveBeenCalledOnce());
  expect(send.mock.calls[0][5]).toEqual([]);
  expect(screen.queryByText("发票.pdf")).toBeNull();
});

test("new uploads with the same name remain distinguishable and unselected for delegation", async () => {
  snapshot = { ...snapshot, status: "succeeded" };
  const uploaded: { id: string; name: string; size: number }[] = [];
  vi.mocked(platformRequest).mockImplementation(async (path, method) => {
    if (method === "POST") {
      const file = { id: `file-${uploaded.length}`, name: "报价.csv", size: 2 };
      uploaded.push(file);
      return file;
    }
    return path.includes("/inputs") ? [...uploaded] : { skills: [] };
  });
  page();
  await screen.findByText("历史回复");
  fireEvent.click(screen.getByRole("button", { name: "添加附件" }));
  fireEvent.change(await screen.findByLabelText(/上传任务附件/), {
    target: {
      files: [new File(["10"], "报价.csv"), new File(["20"], "报价.csv")],
    },
  });
  await waitFor(() => expect(screen.getAllByRole("checkbox")).toHaveLength(2));
  for (const id of ["file-0", "file-1"]) {
    expect(
      screen.getByRole("checkbox", { name: new RegExp(`报价.csv.*#${id}`) }),
    ).not.toBeChecked();
  }
});

test.each(["retry", "remove"])(
  "an upload error keeps the prompt blocked until the user chooses to %s",
  async (action) => {
    snapshot = { ...snapshot, status: "succeeded" };
    let attempts = 0;
    vi.mocked(platformRequest).mockImplementation(async (path, method) => {
      if (method === "POST") {
        if (++attempts === 1) throw new Error("连接中断");
        return { id: "invoice", name: "发票.pdf" };
      }
      return path.includes("/inputs") ? [] : { skills: [] };
    });
    page();
    await screen.findByText("历史回复");
    const input = screen.getByRole("textbox", { name: "草稿" });
    const button = screen.getByRole("button", { name: "发送测试" });
    fireEvent.change(input, { target: { value: "分析发票" } });
    fireEvent.click(screen.getByRole("button", { name: "添加附件" }));
    const picker = await screen.findByLabelText(/上传任务附件/);
    fireEvent.change(picker, {
      target: { files: [new File(["42"], "发票.pdf")] },
    });
    fireEvent.keyDown(picker, { key: "Escape" });
    expect(await screen.findByText(/连接中断/)).toBeVisible();
    expect(button).toBeDisabled();
    fireEvent.keyDown(input, { key: "Enter" });
    expect(input).toHaveValue("分析发票");
    fireEvent.click(
      screen.getByRole("button", {
        name: action === "retry" ? "重试上传 发票.pdf" : "移除 发票.pdf",
      }),
    );
    await waitFor(() => expect(button).toBeEnabled());
    expect(screen.queryByText(/连接中断/)).toBeNull();
    expect(attempts).toBe(action === "retry" ? 2 : 1);
    expect(send).not.toHaveBeenCalled();
  },
);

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

test("send waits for an authoritative snapshot, including after a failed connection", async () => {
  autoSnapshot = false;
  page();
  const input = await screen.findByRole("textbox", { name: "草稿" });
  const button = screen.getByRole("button", { name: "发送测试" });
  fireEvent.change(input, { target: { value: "别丢草稿" } });
  expect(button).toBeDisabled();
  const first = subscription;
  act(() => first.disconnected());
  expect(button).toBeDisabled();
  expect(() =>
    first.update(JSON.stringify({ type: "task", ...snapshot })),
  ).toThrow(/缺少对话快照/);
  act(() => first.failed("加载失败"));
  fireEvent.click(await screen.findByRole("button", { name: "重新连接" }));
  expect(connect).toHaveBeenCalledTimes(2);
  act(() => {
    first.update(JSON.stringify({ type: "snapshot", ...snapshot }));
  });
  expect(screen.queryByText("历史回复")).not.toBeInTheDocument();
  expect(button).toBeDisabled();
  act(() => {
    subscription.update(
      JSON.stringify({ type: "snapshot", ...snapshot, status: "succeeded" }),
    );
  });
  expect(input).toHaveValue("别丢草稿");
  expect(button).toBeEnabled();
  expect(send).not.toHaveBeenCalled();
  expect(get).not.toHaveBeenCalled();
});

test("changing conversations discards late updates and errors from the old subscription", async () => {
  page();
  await screen.findByText("当前回复");
  const previous = subscription;
  const oldController = controller;
  cleanup();
  expect(oldController.signal.aborted).toBe(true);
  const prior = snapshot;
  snapshot = { status: "idle", task_id: null, read_only: false, messages: [] };
  page(false, undefined, true, "another");
  expect(connect).toHaveBeenLastCalledWith(
    "/api/conversations/another/events",
    expect.any(Object),
  );
  act(() => {
    previous.update(JSON.stringify({ type: "snapshot", ...prior }));
    previous.failed("旧连接错误");
    previous.disconnected();
  });
  expect(screen.queryByText("历史回复")).not.toBeInTheDocument();
  expect(screen.queryByText("旧连接错误")).not.toBeInTheDocument();
  expect(useChat.getState().status).toBe("idle");
});

test("the shared graph discovers another window's task without replaying earlier roots", async () => {
  snapshot = { ...snapshot, status: "succeeded" };
  graph.root = "task-old";
  page();
  await screen.findByText("当前回复");
  expect(connect).toHaveBeenCalledOnce();
  graph.root = "remote";
  snapshot = {
    ...snapshot,
    status: "waiting",
    task_id: "remote",
    messages: [
      ...snapshot.messages,
      {
        id: "remote:0",
        role: "user",
        task_id: "remote",
        content: "其他窗口的问题",
        timestamp: 5,
      },
    ],
  };
  fireEvent.click(screen.getByRole("button", { name: "详情" }));
  await screen.findByText("其他窗口的问题");
  expect(useChat.getState().status).toBe("waiting");
  graph.root = "task-current";
  act(() => {
    subscription.update(
      JSON.stringify({
        type: "task",
        ...snapshot,
        status: "succeeded",
        messages: snapshot.messages.slice(-1),
      }),
    );
  });
  expect(screen.getByText("当前回复")).toBeVisible();
  expect(connect).toHaveBeenCalledTimes(2);
});

test("a delayed stop response cannot cancel a newer submission in the same conversation", async () => {
  let finish!: () => void;
  post.mockReturnValueOnce(
    new Promise((resolve) => {
      finish = () => resolve({ data: { status: "cancelling" } });
    }),
  );
  page();
  await screen.findByText("当前回复");
  const stop = screen.getByRole("button", { name: "停止测试" });
  fireEvent.click(stop);
  fireEvent.click(stop);
  expect(post).toHaveBeenCalledOnce();
  act(() => {
    subscription.update(
      JSON.stringify({ type: "snapshot", ...snapshot, status: "succeeded" }),
    );
  });
  fireEvent.change(screen.getByRole("textbox", { name: "草稿" }), {
    target: { value: "新请求" },
  });
  fireEvent.click(screen.getByRole("button", { name: "发送测试" }));
  await waitFor(() => expect(useChat.getState().task_id).toBe("task-new"));
  await act(async () => finish());
  expect(useChat.getState().status).toBe("accepted");
  expect(screen.queryByText(/正在停止/)).not.toBeInTheDocument();
});

test.each(["", "稍后输入的内容"])(
  "a lost receipt is recovered by request id without replay or restoring the old quote (new input %s)",
  async (newText) => {
    const actual =
      await vi.importActual<typeof import("./commands")>("./commands");
    send.mockImplementationOnce(actual.sendPrompt);
    snapshot = { ...snapshot, status: "succeeded" };
    page();
    await screen.findByText("当前回复");
    let reject!: () => void;
    post.mockReturnValueOnce(
      new Promise((_, fail) => {
        reject = () => fail(new Error("发送回执丢失"));
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "引用历史回复" }));
    const input = screen.getByRole("textbox", { name: "草稿" });
    fireEvent.change(input, { target: { value: "核对进度" } });
    fireEvent.click(screen.getByRole("button", { name: "发送测试" }));
    await waitFor(() => expect(post).toHaveBeenCalledOnce());
    const submitted = post.mock.calls[0][1].body;
    expect(submitted.quote).toBe("引用原文");
    if (newText) fireEvent.change(input, { target: { value: newText } });
    snapshot = {
      ...snapshot,
      status: "running",
      task_id: "recovered",
      messages: [
        ...snapshot.messages,
        {
          id: "recovered:0",
          role: "user",
          task_id: "recovered",
          request_id: submitted.request_id,
          content: "核对进度",
          timestamp: 5,
        },
      ],
    };
    await act(async () => reject());
    expect(useChat.getState().status).toBe("running");
    expect(useChat.getState().task_id).toBe("recovered");
    expect(screen.queryByText("发送回执丢失")).not.toBeInTheDocument();
    expect(screen.queryByText("引用原文")).not.toBeInTheDocument();
    expect(input).toHaveValue(newText);
    expect(localStorage.getItem(draftKey("owner", "conversation"))).toBe(
      newText || null,
    );
    expect(post).toHaveBeenCalledOnce();
    expect(connect).toHaveBeenCalledTimes(2);
  },
);

test("a different window's identical prompt does not consume this draft, quote or retry id", async () => {
  const actual =
    await vi.importActual<typeof import("./commands")>("./commands");
  send
    .mockImplementationOnce(actual.sendPrompt)
    .mockImplementationOnce(actual.sendPrompt);
  snapshot = { ...snapshot, status: "succeeded" };
  page();
  await screen.findByText("当前回复");
  snapshot = {
    ...snapshot,
    task_id: "another-window",
    messages: [
      ...snapshot.messages,
      {
        id: "another-window:0",
        role: "user",
        task_id: "another-window",
        request_id: "different",
        content: "核对进度",
        timestamp: 5,
      },
    ],
  };
  post.mockRejectedValueOnce(new Error("未确认发送")).mockResolvedValueOnce({
    data: { id: "accepted-retry" },
    response: new Response(),
  });
  fireEvent.click(screen.getByRole("button", { name: "引用历史回复" }));
  const input = screen.getByRole("textbox", { name: "草稿" });
  fireEvent.change(input, { target: { value: "核对进度" } });
  fireEvent.click(screen.getByRole("button", { name: "发送测试" }));
  await screen.findByText("未确认发送");
  expect(useChat.getState().task_id).toBe("another-window");
  expect(input).toHaveValue("核对进度");
  expect(screen.getByText("引用原文")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "发送测试" }));
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
  expect(post.mock.calls[1][1].body).toEqual(post.mock.calls[0][1].body);
  expect(useChat.getState().task_id).toBe("accepted-retry");
});

test("a late admission cannot subscribe over another conversation", async () => {
  let finish!: (id: string) => void;
  send.mockReturnValueOnce(
    new Promise<string>((resolve) => {
      finish = resolve;
    }),
  );
  snapshot = { ...snapshot, status: "succeeded" };
  page();
  await screen.findByText("当前回复");
  fireEvent.change(screen.getByRole("textbox", { name: "草稿" }), {
    target: { value: "别串到新对话" },
  });
  fireEvent.click(screen.getByRole("button", { name: "发送测试" }));
  await waitFor(() => expect(send).toHaveBeenCalledOnce());
  cleanup();
  snapshot = { messages: [], status: "idle", task_id: null, read_only: false };
  page(false, undefined, true, "another");
  await act(async () => finish("late-task"));
  expect(useChat.getState().task_id).toBeNull();
  expect(useChat.getState().submitting).toBe(false);
  expect(connect).toHaveBeenCalledTimes(2);
});

test.each([true, false])(
  "a stop during admission follows only the captured task and login after navigation (same session %s)",
  async (sameSession) => {
    localStorage.setItem("access_token", "first-session");
    let finish!: (id: string) => void;
    send.mockReturnValueOnce(
      new Promise<string>((resolve) => {
        finish = resolve;
      }),
    );
    snapshot = { ...snapshot, status: "succeeded" };
    page();
    await screen.findByText("当前回复");
    fireEvent.change(screen.getByRole("textbox", { name: "草稿" }), {
      target: { value: "原对话任务" },
    });
    fireEvent.click(screen.getByRole("button", { name: "发送测试" }));
    await waitFor(() => expect(send).toHaveBeenCalledOnce());
    fireEvent.click(screen.getByRole("button", { name: "停止测试" }));
    cleanup();
    if (!sameSession) localStorage.setItem("access_token", "second-session");
    snapshot = {
      messages: [],
      status: "idle",
      task_id: null,
      read_only: false,
    };
    page(false, undefined, true, "another");
    post.mockResolvedValueOnce({ data: { status: "cancelling" } });
    await act(async () => finish("original-task"));
    if (sameSession) {
      expect(post).toHaveBeenCalledExactlyOnceWith(
        "/api/conversations/{conversation_id}/stop",
        {
          params: { path: { conversation_id: "conversation" } },
          body: { task_id: "original-task" },
        },
      );
    } else expect(post).not.toHaveBeenCalled();
    expect(useChat.getState().status).toBe("idle");
    expect(useChat.getState().task_id).toBeNull();
  },
);

test("an unavailable read-back cannot hold a failed send indefinitely", async () => {
  const actual =
    await vi.importActual<typeof import("./commands")>("./commands");
  send.mockImplementationOnce(actual.sendPrompt);
  post.mockRejectedValueOnce(new Error("回执丢失"));
  snapshot = { ...snapshot, status: "succeeded" };
  page();
  await screen.findByText("当前回复");
  autoSnapshot = false;
  fireEvent.click(screen.getByRole("button", { name: "引用历史回复" }));
  const input = screen.getByRole("textbox", { name: "草稿" });
  fireEvent.change(input, { target: { value: "保留内容" } });
  vi.useFakeTimers();
  try {
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "发送测试" }));
    });
    expect(useChat.getState().submitting).toBe(true);
    await act(async () => vi.advanceTimersByTimeAsync(10_001));
    expect(useChat.getState().submitting).toBe(false);
    expect(input).toHaveValue("保留内容");
    expect(screen.getByText("引用原文")).toBeVisible();
    expect(screen.getByRole("button", { name: "重新连接" })).toBeVisible();
    expect(post).toHaveBeenCalledOnce();
  } finally {
    vi.useRealTimers();
  }
});
