// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import {
  AssistantRuntimeProvider,
  ComposerPrimitive,
  useExternalStoreRuntime,
  type ThreadMessage,
} from "@assistant-ui/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { CapabilityContext } from "@/features/chat/capabilities";
import { Navigation } from "@/features/conversations/Navigation";
import { platformRequest } from "@/lib/platform";
import { AgentDraftCard, savedAgent } from "./AgentDraftCard";
import { useTrialConversations } from "./catalog";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));

const saved = {
  kind: "orchmesh.agent-draft",
  status: "draft",
  draft_id: "invoice",
  card_id: "card-1",
  definition: {
    name: "核对助手",
    description: "核对",
    instructions: "只报差额",
    tools: [],
  },
  revision: 3,
  changed_fields: ["instructions"],
  example: "付款 90",
};
const candidate = {
  id: saved.draft_id,
  owner_id: "owner",
  name: saved.definition.name,
  draft: saved.definition,
  revision: 4,
  candidate_version: "tested",
  published_version: null,
  has_unpublished_changes: true,
  mcp_names: [],
  successful_trials: [
    {
      id: "other",
      conversation_id: "other-chat",
      prompt: "别的样例",
      result: "0",
      tools: [],
    },
    {
      id: "run-1",
      conversation_id: "trial",
      prompt: "总额 100",
      result: "差额 10",
      tools: [],
    },
  ],
};
const trial = {
  id: "trial",
  agent_id: "invoice",
  trial_card_id: "card-1",
  agent_version: "tested",
  trial_revision: 4,
};
const root = {
  id: "run-1",
  root_id: "run-1",
  parent_id: null,
  name: "核对助手",
  status: "succeeded",
  actions: [],
  artifacts: [],
  prompt: "总额 100",
  result: "差额 10",
};
const client = new QueryClient({
  defaultOptions: { queries: { retry: false } },
});
const request = vi.mocked(platformRequest);
afterEach(() => {
  cleanup();
  client.clear();
  vi.resetAllMocks();
});

function View({
  receipt = saved,
}: {
  receipt?: typeof saved & { action?: string };
}) {
  const runtime = useExternalStoreRuntime<ThreadMessage>({
    messages: [],
    convertMessage: (message) => message,
    onNew: async () => {},
  });
  return (
    <QueryClientProvider client={client}>
      <CapabilityContext.Provider
        value={{
          authorId: "owner",
          loading: false,
          failed: false,
          selectSkill: vi.fn(),
        }}
      >
        <AssistantRuntimeProvider runtime={runtime}>
          <AgentDraftCard saved={savedAgent(JSON.stringify(receipt))!} />
          <ComposerPrimitive.Root>
            <ComposerPrimitive.Input aria-label="改稿要求" />
          </ComposerPrimitive.Root>
        </AssistantRuntimeProvider>
      </CapabilityContext.Provider>
    </QueryClientProvider>
  );
}

test("the sidebar catches up when an inline trial finishes without another chat message", async () => {
  let finished = false;
  request.mockImplementation(async (path) => {
    if (path === "/agents/invoice") return candidate;
    if (path === "/conversations")
      return [
        {
          ...trial,
          title: root.prompt,
          trial_name: root.name,
          trial_status: finished ? "succeeded" : "running",
          pinned: true,
          archived: false,
        },
      ];
    if (path === "/conversations/trial/tasks") {
      finished = true;
      return [root];
    }
    throw new Error(path);
  });
  function History() {
    const conversations = useTrialConversations("owner");
    return (
      <Navigation
        ownerId="owner"
        conversations={conversations.data ?? []}
        id={null}
        onSelect={vi.fn()}
        onArchive={vi.fn()}
      />
    );
  }
  render(
    <QueryClientProvider client={client}>
      <History />
      <View />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(/试运行已完成/)).toBeVisible();
  expect(
    await screen.findByRole("button", { name: "核对助手 · 修订 4 · 已完成" }),
  ).toBeVisible();
});

test("the owner edits the sample and answers the separate trial, then confirms the precise task", async () => {
  let started = false;
  let answered = false;
  let published = false;
  request.mockImplementation(async (path, method) => {
    if (path === "/agents/invoice/trials" && method === "POST") {
      started = true;
      return {
        task_id: "run-1",
        conversation_id: "trial",
        revision: 4,
        version_id: "tested",
      };
    }
    if (path === "/conversations") return started ? [trial] : [];
    if (path === "/conversations/trial/tasks")
      return [
        answered
          ? { ...root, result: "**差额 10**" }
          : {
              ...root,
              status: "waiting",
              result: null,
              actions: [
                {
                  kind: "question",
                  shared: false,
                  pause_id: "pause",
                  call_id: "call",
                  deadline: Date.now() + 60000,
                  questions: [
                    {
                      id: "paid",
                      question: "实际付款？",
                      options: [],
                      multi_select: false,
                    },
                  ],
                },
              ],
            },
      ];
    if (path === "/tasks/run-1/answers") {
      answered = true;
      return {};
    }
    if (path === "/agents/invoice/publish") {
      published = true;
      return {};
    }
    if (path === "/agents/invoice")
      return !started
        ? {
            ...candidate,
            revision: 3,
            candidate_version: null,
            successful_trials: [],
          }
        : published
          ? {
              ...candidate,
              revision: 5,
              candidate_version: null,
              published_version: "tested",
              has_unpublished_changes: false,
            }
          : candidate;
    throw new Error(path);
  });
  render(<View />);
  const sample = await screen.findByLabelText("试运行样例");
  expect(sample).toHaveValue("付款 90");
  expect(request.mock.calls.some(([, method]) => method === "POST")).toBe(
    false,
  );
  fireEvent.change(sample, { target: { value: "总额 100" } });
  fireEvent.click(screen.getByRole("button", { name: "试运行" }));
  const answer = await screen.findByLabelText("补充回答：实际付款？");
  expect(request).toHaveBeenCalledWith("/agents/invoice/trials", "POST", {
    expected_revision: 3,
    card_id: "card-1",
    prompt: "总额 100",
    request_id: expect.any(String),
  });
  fireEvent.change(answer, { target: { value: "90" } });
  fireEvent.click(screen.getByRole("button", { name: "提交回答" }));
  expect(
    await screen.findByText(
      "差额 10",
      { selector: "strong" },
      { timeout: 3000 },
    ),
  ).toBeVisible();
  expect(screen.getByLabelText("试运行样例")).toHaveValue("总额 100");
  expect(request).toHaveBeenCalledWith("/tasks/run-1/answers", "POST", {
    pause_id: "pause",
    call_id: "call",
    answer: {
      kind: "question",
      share_answer: false,
      answers: [{ id: "paid", custom: "90", selected: [] }],
    },
  });
  const input = screen.getByLabelText("改稿要求");
  fireEvent.change(input, {
    target: { value: "请修改智能体草稿（ID other）。\n请改成含税价" },
  });
  fireEvent.click(screen.getByRole("button", { name: "对话修改" }));
  expect(input).toHaveValue("请修改智能体草稿（ID invoice）。\n请改成含税价");
  fireEvent.click(screen.getByRole("button", { name: "核对发布" }));
  expect(await screen.findByLabelText("选择试运行记录")).toHaveValue("run-1");
  expect(published).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "确认发布" }));
  await screen.findByText("此版本已发布。");
  expect(request).toHaveBeenCalledWith("/agents/invoice/publish", "POST", {
    expected_revision: 4,
    trial_task_id: "run-1",
  });
});

test.each([
  { trial_card_id: "card-2" },
  { agent_id: "other" },
  { trial_revision: 3 },
  { agent_version: "old" },
])(
  "another card, agent or candidate cannot unlock a stale receipt: %j",
  async (change) => {
    request.mockImplementation(async (path) =>
      path === "/conversations"
        ? [{ ...trial, ...change }]
        : path.endsWith("/tasks")
          ? [root]
          : candidate,
    );
    render(<View />);
    await screen.findByText(/草稿已更新/);
    expect(screen.queryByLabelText("试运行样例")).toBeNull();
    expect(screen.queryByRole("button", { name: "核对发布" })).toBeNull();
    if ("agent_id" in change || "trial_card_id" in change)
      expect(request.mock.calls.some(([path]) => path.endsWith("/tasks"))).toBe(
        false,
      );
  },
);

test("restoring the same card finds its result and publication refresh rejects a later edit", async () => {
  let stale = false;
  request.mockImplementation(async (path) => {
    if (path === "/conversations")
      return [{ ...trial, id: "different", trial_card_id: "other" }, trial];
    if (path === "/conversations/trial/tasks") return [root];
    return stale
      ? { ...candidate, revision: 5, candidate_version: null }
      : candidate;
  });
  render(<View />);
  await screen.findByText("差额 10");
  expect(screen.getByLabelText("试运行样例")).toHaveValue("总额 100");
  stale = true;
  fireEvent.click(screen.getByRole("button", { name: "核对发布" }));
  await screen.findByText(/草稿已更新/);
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("a publication request with successful trials offers review without another sample or automatic publication", async () => {
  request.mockImplementation(async (path) =>
    path === "/conversations" ? [] : candidate,
  );
  render(<View receipt={{ ...saved, revision: 4, action: "publish" }} />);
  const review = await screen.findByRole("button", { name: "核对发布" });
  expect(screen.queryByLabelText("试运行样例")).toBeNull();
  fireEvent.click(review);
  expect(
    await screen.findByRole("button", { name: "确认发布" }),
  ).toBeDisabled();
  expect(request.mock.calls.some(([, method]) => method === "POST")).toBe(
    false,
  );
});

test("even an administrator cannot act on someone else's draft", async () => {
  request.mockImplementation(async (path) =>
    path === "/conversations"
      ? []
      : { ...candidate, owner_id: "another-owner" },
  );
  render(<View />);
  await screen.findByText("当前草稿不可操作。");
  expect(screen.queryByLabelText("试运行样例")).toBeNull();
});

test("retrying the same example after an uncertain submission reuses its request id", async () => {
  request.mockImplementation(async (path) => {
    if (path === "/conversations") return [];
    if (path === "/agents/invoice/trials") throw new Error("网络中断");
    return { ...candidate, revision: 3, candidate_version: null };
  });
  render(<View />);
  const submit = () => screen.findByRole("button", { name: "试运行" });
  fireEvent.click(await submit());
  await screen.findByText("网络中断");
  fireEvent.click(await submit());
  const calls = () =>
    request.mock.calls.filter(([path]) => path.endsWith("/trials"));
  await waitFor(() => expect(calls()).toHaveLength(2));
  expect(calls()[1]).toEqual(calls()[0]);
});

test("uncertain operations stay visible on the trial and at confirmation", async () => {
  const failed = {
    ...candidate.successful_trials[1],
    failed_tools: ["run_command"],
  };
  request.mockImplementation(async (path) => {
    if (path === "/conversations") return [trial];
    if (path === "/conversations/trial/tasks")
      return [
        {
          ...root,
          notices: [
            {
              name: "报价",
              task_id: root.id,
              operation_id: "check-before-repeating",
              tool: "run_command",
              acknowledged: true,
            },
          ],
        },
      ];
    return { ...candidate, successful_trials: [failed] };
  });
  render(<View />);
  await screen.findByText("check-before-repeating");
  expect(screen.getByText(/结果仍未知/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "核对发布" }));
  expect(await screen.findByText(/部分调用失败或结果未确认/)).toBeVisible();
  expect(screen.queryByText(/成功调用 运行命令/)).toBeNull();
});
