// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ComposerPrimitive } from "@assistant-ui/react";
import { afterEach, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import { setToken } from "@/lib/session";
import * as platform from "@/lib/platform";

const { send, createSender } = vi.hoisted(() => {
  const send = vi.fn();
  return { send, createSender: vi.fn(() => send) };
});
vi.mock("./commands", () => ({ createDraftSender: createSender }));
vi.mock("@/components/assistant-ui/elements/thread.aui", () => ({
  Thread: ({
    components: { Welcome },
    composerActions,
    composerHeader,
  }: {
    components: { Welcome: React.ComponentType };
    composerActions: React.ReactNode;
    composerHeader: React.ReactNode;
  }) => (
    <ComposerPrimitive.Root>
      <Welcome />
      {composerHeader}
      <ComposerPrimitive.Input aria-label="草稿" />
      {composerActions}
      <ComposerPrimitive.Send>发送</ComposerPrimitive.Send>
    </ComposerPrimitive.Root>
  ),
}));
import { DraftChat } from "./DraftChat";
import { skillDirective } from "./skillTokens";

afterEach(() => {
  cleanup();
  setToken(null);
  localStorage.clear();
  send.mockReset();
  createSender.mockImplementation(() => send);
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

async function draftWithAttachments() {
  const { createDraftSender } =
    await vi.importActual<typeof import("./commands")>("./commands");
  createSender.mockImplementation(() => vi.fn(createDraftSender()));
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  query.setQueryData(["model"], {
    default_model: "fast",
    models: [
      { id: "fast", name: "Fast", efforts: [] },
      { id: "local", name: "Local", efforts: [{ id: "high", label: "高" }] },
    ],
  });
  query.setQueryData(["capabilities", "new"], { skills: [] });
  const started = vi.fn();
  const post = vi
    .spyOn(api, "POST")
    .mockResolvedValueOnce({
      data: { id: "new-chat" },
      response: new Response(),
    } as never)
    .mockResolvedValue({
      data: { id: "task" },
      response: new Response(),
    } as never);
  vi.spyOn(api, "PUT").mockResolvedValue({
    data: {},
    response: new Response(),
  } as never);
  const upload = vi.spyOn(platform, "platformRequest");
  const view = (owner = "alice", projectId?: string) => (
    <QueryClientProvider client={query}>
      <DraftChat
        key={owner + projectId}
        ownerId={owner}
        projectId={projectId}
        onBusyChange={vi.fn()}
        onStarted={started}
      />
    </QueryClientProvider>
  );
  const rendered = render(view());
  const input = screen.getByLabelText("草稿");
  fireEvent.change(input, { target: { value: "请分析附件" } });
  return {
    started,
    post,
    upload,
    input,
    leave: () => rendered.rerender(<div>智能体库</div>),
    open: (owner?: string, projectId?: string) =>
      rendered.rerender(view(owner, projectId)),
    choose: (...files: File[]) =>
      fireEvent.change(screen.getByLabelText(/上传任务附件/), {
        target: { files },
      }),
    submit: () => fireEvent.click(screen.getByText("发送")),
  };
}

test("returning from the library keeps an unsent attachment only for that account and draft", async () => {
  const { choose, leave, open, submit, post, upload, started } =
    await draftWithAttachments();
  const file = new File(["42"], "报价.csv");
  upload.mockResolvedValueOnce({ id: "a", name: file.name });
  choose(file);
  leave();
  open("bob");
  expect(screen.queryByText(file.name)).toBeNull();
  open("alice", "finance");
  expect(screen.queryByText(file.name)).toBeNull();
  open();
  expect(screen.getByLabelText("草稿")).toHaveValue("请分析附件");
  expect(screen.getByText(file.name)).toBeVisible();
  expect(upload).not.toHaveBeenCalled();
  expect(post).not.toHaveBeenCalled();
  submit();
  await waitFor(() => expect(started).toHaveBeenCalledWith("new-chat"));
  expect(upload).toHaveBeenCalledOnce();
  expect((upload.mock.calls[0][2] as FormData).get("file")).toBe(file);
  leave();
  open();
  expect(screen.queryByText(file.name)).toBeNull();
});

test("returning during a first upload cannot start another task or upload", async () => {
  const { choose, leave, open, submit, upload, post, started } =
    await draftWithAttachments();
  let complete!: () => void;
  upload.mockReturnValueOnce(
    new Promise((resolve) => {
      complete = () => resolve({ id: "a", name: "a.csv" });
    }),
  );
  choose(new File(["42"], "a.csv"));
  submit();
  await screen.findByText("正在上传…");
  leave();
  open();
  expect(screen.getByLabelText("草稿")).toHaveValue("请分析附件");
  expect(screen.getByText("发送")).toBeDisabled();
  expect(screen.getByLabelText(/上传任务附件/)).toBeDisabled();
  submit();
  await act(async () => complete());
  await waitFor(() => expect(screen.queryByText("a.csv")).toBeNull());
  expect(screen.getByLabelText("草稿")).toHaveValue("");
  expect(upload).toHaveBeenCalledOnce();
  expect(post).toHaveBeenCalledTimes(2);
  expect(started).toHaveBeenCalledExactlyOnceWith("new-chat");
});

test("a new login to the same account cannot reuse pending files or the earlier conversation", async () => {
  setToken("session-one");
  const { leave, open, choose, submit, upload, post, started } =
    await draftWithAttachments();
  upload.mockRejectedValueOnce(new Error("文件传输中断"));
  choose(new File(["42"], "原登录.csv"));
  submit();
  await screen.findByText("文件传输中断");
  leave();
  setToken(null);
  setToken("session-two");
  open();
  expect(screen.queryByText("原登录.csv")).toBeNull();
  post.mockResolvedValueOnce({
    data: { id: "second-chat" },
    response: new Response(),
  } as never);
  submit();
  await waitFor(() => expect(started).toHaveBeenCalledWith("second-chat"));
  expect(upload).toHaveBeenCalledOnce();
  expect(post).toHaveBeenCalledTimes(3);
});

test("the selected model and effort stay with the draft until submission", async () => {
  const { leave, open, submit, started } = await draftWithAttachments();
  fireEvent.keyDown(screen.getByLabelText("选择模型"), { key: "Enter" });
  fireEvent.click(await screen.findByRole("menuitem", { name: "Local" }));
  await waitFor(() =>
    expect(screen.getByLabelText("选择模型")).toHaveTextContent("Local"),
  );
  fireEvent.keyDown(screen.getByLabelText("思考强度：自动"), { key: "Enter" });
  fireEvent.click(await screen.findByRole("menuitemradio", { name: /^高/ }));
  await screen.findByLabelText("思考强度：高");
  leave();
  open();
  expect(screen.getByLabelText("选择模型")).toHaveTextContent("Local");
  expect(screen.getByLabelText("思考强度：高")).toBeVisible();
  submit();
  await waitFor(() => expect(started).toHaveBeenCalledWith("new-chat"));
  expect(api.PUT).toHaveBeenCalledWith(
    "/api/conversations/{conversation_id}/reasoning",
    expect.objectContaining({ body: { model_id: "local", reasoning: "high" } }),
  );
});

test("first message uploads only on send, before starting a task, without granting collaboration", async () => {
  const { choose, submit, post, upload, started } =
    await draftWithAttachments();
  const file = new File(["42"], "报价.csv");
  let finish!: () => void;
  upload.mockReturnValueOnce(
    new Promise((resolve) => {
      finish = () => resolve({ id: "input-id", name: file.name });
    }),
  );
  choose(file);
  expect(screen.getByText("报价.csv")).toBeVisible();
  expect(screen.getByText(/待上传/)).toBeVisible();
  expect(post).not.toHaveBeenCalled();
  expect(upload).not.toHaveBeenCalled();
  submit();
  expect(await screen.findByText(/正在上传/)).toBeVisible();
  expect(post).toHaveBeenCalledOnce();
  expect(upload).toHaveBeenCalledWith(
    "/conversations/new-chat/inputs",
    "POST",
    expect.any(FormData),
  );
  expect((upload.mock.calls[0][2] as FormData).get("file")).toBe(file);
  await act(async () => finish());
  await waitFor(() => expect(started).toHaveBeenCalledWith("new-chat"));
  expect(post).toHaveBeenLastCalledWith(
    "/api/conversations/{conversation_id}/runs",
    {
      params: { path: { conversation_id: "new-chat" } },
      body: { text: "请分析附件", request_id: expect.any(String) },
    },
  );
});

test("partial upload failure keeps the draft and retries only the missing file in the same conversation", async () => {
  const { choose, submit, post, upload, started, input, leave, open } =
    await draftWithAttachments();
  const first = new File(["a"], "a.csv");
  const second = new File(["b"], "b.csv");
  upload
    .mockResolvedValueOnce({ id: "a", name: first.name })
    .mockRejectedValueOnce(new Error("上传中断"))
    .mockResolvedValueOnce({ id: "b", name: second.name });
  choose(first, second, new File(["c"], "c.csv"));
  fireEvent.click(screen.getByRole("button", { name: "移除 c.csv" }));
  submit();
  await screen.findByText(/上传中断/);
  expect(input).toHaveValue("请分析附件");
  expect(post).toHaveBeenCalledOnce();
  leave();
  open();
  expect(screen.getByText(/已上传/)).toBeVisible();
  expect(screen.queryByRole("button", { name: "移除 a.csv" })).toBeNull();
  expect(screen.getByRole("button", { name: "移除 b.csv" })).toBeEnabled();
  submit();
  await waitFor(() => expect(started).toHaveBeenCalledWith("new-chat"));
  expect(post).toHaveBeenCalledTimes(2);
  expect(
    upload.mock.calls.map(([path, , body]) => [
      path,
      (body as FormData).get("file"),
    ]),
  ).toEqual([
    ["/conversations/new-chat/inputs", first],
    ["/conversations/new-chat/inputs", second],
    ["/conversations/new-chat/inputs", second],
  ]);
});

test("starting over after a partial upload keeps the text and never sends the old files", async () => {
  const { choose, submit, post, upload, started, leave, open } =
    await draftWithAttachments();
  post.mockResolvedValueOnce({
    data: { id: "fresh-chat" },
    response: new Response(),
  } as never);
  upload
    .mockResolvedValueOnce({ id: "a", name: "a.csv" })
    .mockRejectedValueOnce(new Error("上传中断"))
    .mockResolvedValueOnce({ id: "c", name: "c.csv" });
  choose(new File(["a"], "a.csv"), new File(["b"], "b.csv"));
  submit();
  await screen.findByText(/上传中断/);
  leave();
  open();
  fireEvent.click(screen.getByRole("button", { name: "换新对话，重选附件" }));
  expect(screen.queryByLabelText("本次附件")).toBeNull();
  expect(screen.getByLabelText("草稿")).toHaveValue("请分析附件");
  expect(post).toHaveBeenCalledOnce();
  choose(new File(["c"], "c.csv"));
  submit();
  await waitFor(() => expect(started).toHaveBeenCalledWith("fresh-chat"));
  expect(upload).toHaveBeenCalledTimes(3);
  expect(upload.mock.calls[2][0]).toBe("/conversations/fresh-chat/inputs");
  expect(post).toHaveBeenCalledTimes(3);
});

test("a lost first upload response offers a fresh conversation before any retry", async () => {
  const { choose, submit, upload, post } = await draftWithAttachments();
  upload.mockRejectedValueOnce(new TypeError("Failed to fetch"));
  choose(new File(["a"], "a.csv"));
  submit();
  await screen.findByText(/未确认.*上传/);
  fireEvent.click(screen.getByRole("button", { name: "换新对话，重选附件" }));
  expect(screen.queryByLabelText("本次附件")).toBeNull();
  expect(post).toHaveBeenCalledOnce();
  expect(upload).toHaveBeenCalledOnce();
});

test("an oversized attachment blocks the first send until removed, without creating an empty chat", async () => {
  const { choose, submit, post, upload, started } =
    await draftWithAttachments();
  const large = new File(["x"], "large.zip");
  Object.defineProperty(large, "size", { value: 20 * 1024 * 1024 + 1 });
  choose(large);
  expect(screen.getByText(/超过 20 MiB/)).toBeVisible();
  expect(screen.getByText("发送")).toBeDisabled();
  submit();
  expect(post).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "移除 large.zip" }));
  submit();
  await waitFor(() => expect(started).toHaveBeenCalledWith("new-chat"));
  expect(upload).not.toHaveBeenCalled();
});

test("a rejected first task reuses the uploaded file when the user sends again", async () => {
  const { choose, submit, post, upload, started } =
    await draftWithAttachments();
  post.mockResolvedValueOnce({
    error: { detail: "请稍后再试" },
    response: new Response(null, { status: 409 }),
  } as never);
  upload.mockResolvedValueOnce({ id: "a", name: "报价.csv" });
  choose(new File(["42"], "报价.csv"));
  submit();
  await screen.findByText("请稍后再试");
  expect(screen.getByText("已上传")).toBeVisible();
  submit();
  await waitFor(() => expect(started).toHaveBeenCalledWith("new-chat"));
  expect(upload).toHaveBeenCalledOnce();
  expect(post).toHaveBeenCalledTimes(3);
});

test.each([1, 2])(
  "a login change during the first of %i uploads stops further files and task admission",
  async (count) => {
    localStorage.setItem("access_token", "first-login");
    const { choose, submit, post, upload, started } =
      await draftWithAttachments();
    upload.mockImplementationOnce(async () => {
      localStorage.setItem("access_token", "other-login");
      return { id: "first", name: "a.csv" };
    });
    choose(
      ...[new File(["a"], "a.csv"), new File(["b"], "b.csv")].slice(0, count),
    );
    submit();
    await screen.findByText(/登录状态已改变/);
    expect(upload).toHaveBeenCalledOnce();
    expect(post).toHaveBeenCalledOnce();
    expect(started).not.toHaveBeenCalled();
  },
);

test.each(["agent-creator", "skill-creator"] as const)(
  "%s preselects the skill without sending and preserves the ordinary draft",
  async (name) => {
    const query = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Infinity } },
    });
    query.setQueryData(["model"], {
      default_model: "fast",
      models: [{ id: "fast", name: "Fast", efforts: [] }],
    });
    const skill = {
      id: "creator-id",
      revision: "creator-version",
      name,
      kind: "published" as const,
      description: "Create",
      category: "",
    };
    query.setQueryData(["capabilities", "new"], { skills: [skill] });
    const busy = vi.fn();
    const started = vi.fn();
    function view(agentCreation: boolean) {
      return (
        <QueryClientProvider client={query}>
          <DraftChat
            key={String(agentCreation)}
            ownerId="alice"
            creatorSkill={agentCreation ? name : null}
            onBusyChange={busy}
            onStarted={started}
          />
        </QueryClientProvider>
      );
    }
    const rendered = render(view(false));
    fireEvent.change(screen.getByLabelText("草稿"), {
      target: { value: "未发送的普通任务" },
    });
    rendered.rerender(view(true));
    await waitFor(() =>
      expect(screen.getByLabelText("草稿")).toHaveProperty(
        "value",
        `${skillDirective(skill)} `,
      ),
    );
    expect(send).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("草稿"), {
      target: { value: `${skillDirective(skill)} 创建周报智能体` },
    });
    rendered.rerender(view(false));
    expect(screen.getByLabelText("草稿")).toHaveProperty(
      "value",
      "未发送的普通任务",
    );
    rendered.rerender(view(true));
    await waitFor(() =>
      expect(screen.getByLabelText("草稿")).toHaveProperty(
        "value",
        `${skillDirective(skill)} 创建周报智能体`,
      ),
    );
    expect(send).not.toHaveBeenCalled();
    query.clear();
  },
);

test("leaving during first submission releases busy state and still refreshes its owner's list on success", async () => {
  let accept!: (id: string) => void;
  send.mockReturnValue(
    new Promise<string>((resolve) => {
      accept = resolve;
    }),
  );
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  query.setQueryData(["model"], {
    default_model: "fast",
    models: [{ id: "fast", name: "Fast", efforts: [] }],
  });
  const invalidate = vi.spyOn(query, "invalidateQueries");
  const busy = vi.fn();
  const started = vi.fn();
  const view = render(
    <QueryClientProvider client={query}>
      <DraftChat ownerId="alice" onBusyChange={busy} onStarted={started} />
    </QueryClientProvider>,
  );
  fireEvent.change(screen.getByLabelText("草稿"), {
    target: { value: "测试消息" },
  });
  fireEvent.click(screen.getByText("发送"));
  expect(busy).toHaveBeenLastCalledWith(true);
  view.unmount();
  expect(busy).toHaveBeenLastCalledWith(false);
  await act(async () => accept("accepted-conversation"));
  expect(invalidate).toHaveBeenCalledWith({
    queryKey: ["conversations", "alice"],
  });
  expect(started).not.toHaveBeenCalled();
  query.clear();
});

test("agent inputs retain separate drafts and send only after the user submits", async () => {
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  query.setQueryData(["model"], {
    default_model: "fast",
    models: [{ id: "fast", name: "Fast", efforts: [] }],
  });
  query.setQueryData(["capabilities", "new"], { skills: [] });
  const busy = vi.fn();
  const started = vi.fn();
  function view(agentId: string | null, blank = false) {
    return (
      <QueryClientProvider client={query}>
        <DraftChat
          key={agentId ? agentId + String(blank) : "ordinary"}
          ownerId="alice"
          agent={
            agentId
              ? {
                  id: agentId,
                  name: agentId,
                  description: "",
                  published_version: "version-one",
                  mcp_count: 1,
                  requires_mcp: agentId === "mermaid-agent",
                  blank,
                  tools: [],
                  shareable: false,
                }
              : null
          }
          onBusyChange={busy}
          onStarted={started}
        />
      </QueryClientProvider>
    );
  }
  const rendered = render(view(null));
  fireEvent.change(screen.getByLabelText("草稿"), {
    target: { value: "普通任务草稿" },
  });
  rendered.rerender(view("mermaid-agent"));
  expect(screen.getByLabelText("草稿")).toHaveProperty("value", "");
  fireEvent.change(screen.getByLabelText("草稿"), {
    target: { value: "绘制流程图" },
  });
  rendered.rerender(view("mermaid-agent", true));
  expect(
    screen.queryByRole("button", { name: "管理 MCP 授权" }),
  ).not.toBeNull();
  expect(screen.getByLabelText("草稿")).toHaveProperty("value", "");
  expect(createSender).toHaveBeenLastCalledWith(
    undefined,
    expect.objectContaining({ id: "mermaid-agent", blank: true }),
  );
  fireEvent.change(screen.getByLabelText("草稿"), {
    target: { value: "空白对话专用草稿" },
  });
  rendered.rerender(view("map-agent"));
  expect(screen.queryByRole("button", { name: "管理 MCP 授权" })).toBeNull();
  expect(screen.getByLabelText("草稿")).toHaveProperty("value", "");
  rendered.rerender(view(null));
  expect(screen.getByLabelText("草稿")).toHaveProperty("value", "普通任务草稿");
  rendered.rerender(view("mermaid-agent"));
  expect(screen.getByLabelText("草稿")).toHaveProperty("value", "绘制流程图");
  expect(createSender).toHaveBeenLastCalledWith(
    undefined,
    expect.objectContaining({
      id: "mermaid-agent",
      published_version: "version-one",
    }),
  );
  expect(send).not.toHaveBeenCalled();

  send.mockResolvedValueOnce("mermaid-conversation");
  fireEvent.click(screen.getByText("发送"));
  await waitFor(() =>
    expect(started).toHaveBeenCalledWith("mermaid-conversation"),
  );
  expect(send).toHaveBeenCalledOnce();
  expect(send.mock.calls[0][0]).toBe("绘制流程图");
  query.clear();
});

test("an empty model catalog keeps the draft editable without creating a conversation", async () => {
  const query = new QueryClient();
  query.setQueryData(["model"], { default_model: null, models: [] });
  query.setQueryData(["capabilities", "new"], { skills: [] });
  render(
    <QueryClientProvider client={query}>
      <DraftChat ownerId="alice" onBusyChange={vi.fn()} onStarted={vi.fn()} />
    </QueryClientProvider>,
  );
  const input = screen.getByLabelText("草稿");
  fireEvent.change(input, { target: { value: "先写好，稍后再发" } });
  expect(screen.getByText("发送")).toBeDisabled();
  fireEvent.keyDown(input, { key: "Enter" });
  expect(send).not.toHaveBeenCalled();
  expect(input).toHaveValue("先写好，稍后再发");
});

test("opening a skill example preserves the unsent chat and requires an explicit send", async () => {
  const query = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false } },
  });
  const skill = {
    kind: "published" as const,
    id: "buyer",
    revision: "2",
    category: "",
    name: "buyer",
    title: "补货核对",
    description: "查重",
  };
  query.setQueryData(["capabilities", "new"], { skills: [skill] });
  query.setQueryData(["agents", "market"], []);
  query.setQueryData(["model"], {
    default_model: "fast",
    models: [{ id: "fast", name: "Fast", efforts: [] }],
  });
  const sample = {
    id: "buyer",
    revision: "2",
    example: "帮我查重",
    title: "补货核对",
    prepare: "请上传申请单",
  };
  const show = (example?: typeof sample) => (
    <QueryClientProvider client={query}>
      <DraftChat
        key={example?.revision ?? "chat"}
        ownerId="alice"
        example={example}
        onStarted={vi.fn()}
        onBusyChange={vi.fn()}
      />
    </QueryClientProvider>
  );
  const view = render(show());
  const input = () => screen.getByLabelText("草稿");
  fireEvent.change(input(), { target: { value: "之前的问题" } });
  view.rerender(show(sample));
  await waitFor(() =>
    expect(input()).toHaveValue(skillDirective(skill) + " 帮我查重"),
  );
  fireEvent.change(input(), {
    target: { value: skillDirective(skill) + " 只查第一份" },
  });
  view.rerender(show());
  expect(input()).toHaveValue("之前的问题");
  view.rerender(show(sample));
  expect(input()).toHaveValue(skillDirective(skill) + " 只查第一份");
  expect(send).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("发送"));
  await waitFor(() => expect(send).toHaveBeenCalledOnce());
  expect(send.mock.calls[0][3].skills).toMatchObject([
    { id: "buyer", revision: "2" },
  ]);
});

test("the home page offers an installed example, never overwriting text while it loads", async () => {
  const query = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity, retry: false } },
  });
  const skill = {
    kind: "published" as const,
    id: "sales",
    revision: "2",
    category: "",
    name: "order-status",
    description: "查发货",
    has_example: true,
  };
  query.setQueryData(["capabilities", "new"], {
    skills: [
      {
        ...skill,
        id: "none",
        name: "none",
        description: "【无示例】说明",
        has_example: false,
      },
      skill,
    ],
  });
  query.setQueryData(["agents", "market"], []);
  query.setQueryData(["model"], {
    default_model: "fast",
    models: [{ id: "fast", name: "Fast", efforts: [] }],
  });
  let resolve!: (v: unknown) => void;
  vi.spyOn(platform, "platformRequest").mockImplementation(
    () =>
      new Promise((r) => {
        resolve = r;
      }),
  );
  render(
    <QueryClientProvider client={query}>
      <DraftChat ownerId="alice" onStarted={vi.fn()} onBusyChange={vi.fn()} />
    </QueryClientProvider>,
  );
  const example = () => screen.getByRole("button", { name: skill.name });
  expect(screen.queryByRole("button", { name: "无示例" })).toBeNull();
  fireEvent.click(example());
  const input = screen.getByLabelText("草稿");
  fireEvent.change(input, { target: { value: "我的问题" } });
  await act(async () =>
    resolve({
      ...skill,
      enabled: true,
      installed: true,
      files: {
        "usage.json": btoa(
          JSON.stringify({
            example: "Can it ship?",
            result: "A",
            prepare: "B",
            scope: "C",
          }),
        ),
      },
    }),
  );
  expect(input).toHaveValue("我的问题");
  fireEvent.change(input, { target: { value: "" } });
  fireEvent.click(example());
  await waitFor(() =>
    expect(input).toHaveValue(skillDirective(skill) + " Can it ship?"),
  );
  expect(send).not.toHaveBeenCalled();
});
