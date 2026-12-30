// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Library } from "./Library";
import type { Agent } from "./catalog";
import { platformRequest } from "@/lib/platform";
import { useChat } from "@/features/chat/store";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
vi.mock("@/features/chat/Chat", () => ({
  Chat: ({
    id,
    trial,
    versionBlocked,
  }: {
    id: string;
    trial: boolean;
    versionBlocked: boolean;
  }) => (
    <div data-testid="trial-chat" aria-disabled={versionBlocked}>
      {id}:{String(trial)}
    </div>
  ),
}));
vi.mock("@/features/workspace/Workbench", () => ({
  Workbench: ({ children }: { children: React.ReactNode }) => children,
}));
const agent: Agent = {
  id: "research-agent",
  name: "调研助手",
  description: "整理调研资料",
  published_version: "published",
  has_unpublished_changes: true,
  draft_error: null,
  revision: 4,
  candidate_version: "candidate-1",
  draft: {
    name: "调研助手",
    description: "整理调研资料",
    instructions: "调研",
  },
};
const published = {
  id: agent.id,
  name: agent.name,
  description: agent.description,
  published_version: "published",
  tools: ["web"],
  shareable: false,
};
const successful_trials = [
  {
    id: "run-one",
    prompt: "示例一",
    result: "首次结果",
    model: "model-a",
    tools: [],
  },
  {
    id: "run-two",
    prompt: "示例二",
    result: "第二次结果",
    model: "model-b",
    tools: ["web_search"],
  },
];
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  useChat.getState().reset();
  vi.resetAllMocks();
});
function page(entry = agent, trials = successful_trials, market = [published]) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  clients.push(client);
  const onStart = vi.fn();
  vi.mocked(platformRequest).mockImplementation(async (path, method) => {
    if (path === "/conversations" && method === "POST")
      return { id: "trial-one" };
    if (path === "/conversations") return [];
    if (path.endsWith("/mcp")) return [];
    if (path === "/agents") return market;
    if (path === `/agents/${entry.id}`)
      return { ...entry, successful_trials: trials, mcp_names: ["报表"] };
    return [entry];
  });
  render(
    <QueryClientProvider client={client}>
      <Library ownerId="alice" onUnauthorized={vi.fn()} onStart={onStart} />
    </QueryClientProvider>,
  );
  return { onStart, client };
}

test("publication discloses what other agents can claim from a shared task", async () => {
  page({ ...agent, draft: { ...agent.draft, shareable: true } });
  fireEvent.mouseDown(screen.getByRole("tab", { name: "我的智能体" }), {
    button: 0,
    ctrlKey: false,
  });
  fireEvent.keyDown(await screen.findByRole("button", { name: /更多操作/ }), {
    key: "Enter",
  });
  fireEvent.click(await screen.findByRole("menuitem", { name: "发布新版本" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent(
    /share_as.*同一主任务.*获授权.*全部交付物.*后续回答默认只交给原委派方/,
  );
  expect(platformRequest).not.toHaveBeenCalledWith(
    expect.stringMatching(/publish/),
    "POST",
    expect.anything(),
  );
});

test("draft trial stays in the library and returning preserves the tab and search", async () => {
  const { onStart } = page();
  fireEvent.mouseDown(screen.getByRole("tab", { name: "我的智能体" }), {
    button: 0,
    ctrlKey: false,
  });
  fireEvent.change(screen.getByRole("textbox", { name: "搜索智能体" }), {
    target: { value: "调研" },
  });
  fireEvent.click(await screen.findByRole("button", { name: "试运行草稿" }));
  expect(await screen.findByTestId("trial-chat")).toHaveTextContent(
    "trial-one:true",
  );
  expect(screen.getByRole("heading", { name: "调研助手" })).toBeVisible();
  expect(onStart).not.toHaveBeenCalled();
  expect(platformRequest).toHaveBeenCalledWith("/conversations", "POST", {
    agent_id: "research-agent",
    trial_revision: agent.revision,
  });
  fireEvent.click(screen.getByRole("button", { name: "返回智能体库" }));
  expect(screen.getByRole("tab", { name: "我的智能体" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(screen.getByRole("textbox", { name: "搜索智能体" })).toHaveValue(
    "调研",
  );
  fireEvent.click(screen.getByRole("button", { name: "开始对话" }));
  await waitFor(() => expect(onStart).toHaveBeenCalledWith(published));
});

async function enterCompletedTrial() {
  const { client } = page();
  fireEvent.mouseDown(screen.getByRole("tab", { name: "我的智能体" }), {
    button: 0,
  });
  fireEvent.click(await screen.findByRole("button", { name: "试运行草稿" }));
  await screen.findByTestId("trial-chat");
  act(() => {
    client.setQueryData(
      ["conversations", "alice"],
      [
        {
          id: "trial-one",
          agent_id: agent.id,
          trial_revision: agent.revision,
          agent_version: agent.candidate_version,
        },
      ],
    );
    useChat.setState({ task_id: "run-two", status: "succeeded" });
  });
  return client;
}

const verified = {
  ...agent,
  owner_id: "alice",
  successful_trials: [
    { ...successful_trials[0], conversation_id: "trial-other" },
    { ...successful_trials[1], conversation_id: "trial-one" },
  ],
};

test("completed trial opens the existing publication review for exactly that task", async () => {
  await enterCompletedTrial();
  const review = await screen.findByRole("button", { name: "核对发布" });
  vi.mocked(platformRequest).mockResolvedValueOnce(verified);
  fireEvent.click(review);
  expect(await screen.findByRole("dialog")).toHaveTextContent("第二次结果");
  expect(screen.getByRole("combobox", { name: "选择试运行记录" })).toHaveValue(
    "run-two",
  );
  expect(platformRequest).not.toHaveBeenCalledWith(
    "/agents/research-agent/publish",
    "POST",
    expect.anything(),
  );
  fireEvent.click(screen.getByRole("button", { name: "确认发布" }));
  await waitFor(() =>
    expect(platformRequest).toHaveBeenCalledWith(
      "/agents/research-agent/publish",
      "POST",
      { expected_revision: agent.revision, trial_task_id: "run-two" },
    ),
  );
  expect(screen.getByTestId("trial-chat")).toHaveTextContent("trial-one:true");
});

test.each([true, false])(
  "release review describes the previous version's personal MCP grants (bound: %s)",
  async (bound) => {
    await enterCompletedTrial();
    const button = await screen.findByRole("button", { name: "核对发布" });
    vi.mocked(platformRequest).mockResolvedValueOnce({
      ...verified,
      published_has_mcp: bound,
      draft: { ...verified.draft, mcps: [] },
    });
    fireEvent.click(button);
    const dialog = await screen.findByRole("dialog");
    if (bound) {
      expect(dialog).toHaveTextContent(/旧版的个人 MCP 授权将失效/);
      expect(dialog).toHaveTextContent(/进行中的任务.*后续调用/);
    } else {
      expect(dialog).not.toHaveTextContent(/个人 MCP 授权将失效/);
    }
  },
);

test("trial review never substitutes another conversation or a newer draft", async () => {
  await enterCompletedTrial();
  const button = await screen.findByRole("button", { name: "核对发布" });
  vi.mocked(platformRequest).mockResolvedValueOnce({
    ...verified,
    successful_trials: [
      { ...verified.successful_trials[1], conversation_id: "trial-other" },
    ],
  });
  fireEvent.click(button);
  expect(await screen.findByRole("alert")).toHaveTextContent("本次试运行");
  expect(screen.queryByRole("dialog")).toBeNull();
  vi.mocked(platformRequest).mockResolvedValueOnce({
    ...verified,
    revision: agent.revision + 1,
    candidate_version: "candidate-2",
  });
  fireEvent.click(button);
  expect(await screen.findByText(/当前草稿已变更/)).toBeVisible();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.queryByRole("button", { name: "核对发布" })).toBeNull();
});

test("running, unsuccessful and already published trials are not offered for publication", async () => {
  const client = await enterCompletedTrial();
  await screen.findByRole("button", { name: "核对发布" });
  for (const status of ["running", "waiting", "cancelled", "failed"] as const) {
    act(() => useChat.setState({ status }));
    expect(screen.queryByRole("button", { name: "核对发布" })).toBeNull();
  }
  act(() => {
    useChat.setState({ status: "succeeded" });
    client.setQueryData(["agents", "draft", agent.id], {
      ...verified,
      revision: agent.revision + 1,
      published_version: agent.candidate_version,
      candidate_version: null,
      has_unpublished_changes: false,
    });
  });
  expect(await screen.findByText(/此试运行版本已发布/)).toBeVisible();
  expect(screen.queryByText(/当前草稿已变更/)).toBeNull();
  expect(screen.queryByRole("button", { name: "核对发布" })).toBeNull();
});

test("failed restart keeps the existing trial and allows an explicit retry", async () => {
  page();
  fireEvent.mouseDown(screen.getByRole("tab", { name: "我的智能体" }), {
    button: 0,
    ctrlKey: false,
  });
  fireEvent.click(await screen.findByRole("button", { name: "试运行草稿" }));
  await screen.findByTestId("trial-chat");
  vi.mocked(platformRequest).mockRejectedValueOnce(
    new Error("创建测试对话失败"),
  );
  fireEvent.click(screen.getByRole("button", { name: "重新试运行" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "创建测试对话失败",
  );
  expect(screen.getByTestId("trial-chat")).toHaveTextContent("trial-one:true");
  vi.mocked(platformRequest).mockResolvedValueOnce({ id: "trial-two" });
  fireEvent.click(screen.getByRole("button", { name: "重新试运行" }));
  await waitFor(() =>
    expect(screen.getByTestId("trial-chat")).toHaveTextContent(
      "trial-two:true",
    ),
  );
});

test("publishing confirms one exact trial and revision without falling forward on conflict", async () => {
  page({
    ...agent,
    draft: {
      ...agent.draft,
      mcps: [{ id: "report-id" }],
      knowledge_ids: ["report-content"],
    },
  });
  fireEvent.mouseDown(screen.getByRole("tab", { name: "我的智能体" }), {
    button: 0,
  });
  fireEvent.keyDown(await screen.findByRole("button", { name: /更多操作/ }), {
    key: "Enter",
  });
  fireEvent.click(await screen.findByRole("menuitem", { name: "发布新版本" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent("候选版本 candidat");
  expect(dialog).toHaveTextContent("此版本需要 MCP 连接（报表）");
  expect(dialog).toHaveTextContent("1 个 MCP 连接");
  expect(dialog).not.toHaveTextContent("专注对话");
  expect(dialog).toHaveTextContent("1 份资料");
  const confirm = screen.getByRole("button", { name: "确认发布" });
  expect(confirm).toBeDisabled();
  fireEvent.change(screen.getByRole("combobox", { name: "选择试运行记录" }), {
    target: { value: "run-two" },
  });
  expect(dialog).toHaveTextContent("第二次结果");
  expect(dialog).toHaveTextContent("model-b");
  expect(dialog).toHaveTextContent("搜索网页");
  expect(dialog).not.toHaveTextContent("首次结果");
  vi.mocked(platformRequest).mockRejectedValueOnce(
    new Error("草稿已更新，请重新试运行。"),
  );
  fireEvent.click(confirm);
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "草稿已更新，请重新试运行。",
  );
  expect(platformRequest).toHaveBeenCalledWith(
    "/agents/research-agent/publish",
    "POST",
    { expected_revision: 4, trial_task_id: "run-two" },
  );
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.filter(([path]) => path.endsWith("/publish")),
  ).toHaveLength(1);
  expect(dialog).toHaveTextContent("第二次结果");
});

test("taking down a publication requires confirmation and leaves the draft in place", async () => {
  page();
  fireEvent.mouseDown(screen.getByRole("tab", { name: "我的智能体" }), {
    button: 0,
  });
  fireEvent.keyDown(await screen.findByRole("button", { name: /更多操作/ }), {
    key: "Enter",
  });
  fireEvent.click(await screen.findByRole("menuitem", { name: "下架智能体" }));
  expect(await screen.findByRole("dialog")).toHaveTextContent("继续编辑草稿");
  expect(platformRequest).not.toHaveBeenCalledWith(
    expect.stringContaining("/unpublish"),
    "POST",
    expect.anything(),
  );
  fireEvent.click(screen.getByRole("button", { name: "确认下架" }));
  expect(
    await screen.findByText("已下架。草稿和历史任务已保留。"),
  ).toBeVisible();
  expect(platformRequest).toHaveBeenCalledWith(
    "/agents/research-agent/unpublish",
    "POST",
    { expected_revision: 4 },
  );
});

test("a draft revision change disables the old trial and a restart uses the new one", async () => {
  const { client } = page();
  fireEvent.mouseDown(screen.getByRole("tab", { name: "我的智能体" }), {
    button: 0,
  });
  fireEvent.click(await screen.findByRole("button", { name: "试运行草稿" }));
  await screen.findByTestId("trial-chat");
  act(() => {
    client.setQueryData(
      ["conversations", "alice"],
      [{ id: "trial-one", trial_revision: 4, agent_version: "candidate-1" }],
    );
    client.setQueryData(["agents", "draft", agent.id], {
      ...agent,
      revision: 5,
      candidate_version: null,
    });
  });
  expect(await screen.findByText(/当前草稿已变更/)).toBeVisible();
  expect(screen.getByTestId("trial-chat")).toHaveAttribute(
    "aria-disabled",
    "true",
  );
  fireEvent.click(screen.getByRole("button", { name: "重新试运行" }));
  await waitFor(() =>
    expect(platformRequest).toHaveBeenCalledWith("/conversations", "POST", {
      agent_id: agent.id,
      trial_revision: 5,
    }),
  );
});

test("no qualifying trial means no publication, and a single qualifying trial still requires confirmation", async () => {
  page(agent, []);
  fireEvent.mouseDown(screen.getByRole("tab", { name: "我的智能体" }), {
    button: 0,
  });
  fireEvent.keyDown(await screen.findByRole("button", { name: /更多操作/ }), {
    key: "Enter",
  });
  fireEvent.click(await screen.findByRole("menuitem", { name: "发布新版本" }));
  expect(await screen.findByText(/请先成功试运行当前草稿/)).toBeVisible();
  expect(screen.getByRole("button", { name: "确认发布" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  fireEvent.keyDown(await screen.findByRole("button", { name: /更多操作/ }), {
    key: "Enter",
  });
  vi.mocked(platformRequest).mockResolvedValueOnce({
    ...agent,
    successful_trials: [successful_trials[0]],
    mcp_names: [],
  });
  fireEvent.click(await screen.findByRole("menuitem", { name: "发布新版本" }));
  expect(await screen.findByText("首次结果")).toBeVisible();
  expect(platformRequest).not.toHaveBeenCalledWith(
    expect.stringContaining("/publish"),
    "POST",
    expect.anything(),
  );
  fireEvent.click(screen.getByRole("button", { name: "确认发布" }));
  expect(await screen.findByText(/已发布。新任务使用这个版本/)).toBeVisible();
  expect(platformRequest).toHaveBeenCalledWith(
    "/agents/research-agent/publish",
    "POST",
    { trial_task_id: "run-one", expected_revision: 4 },
  );
});

test.each([false, true])(
  "marketplace confirms the current grant before revocation (emergency %s)",
  async (emergency) => {
    const path = "/agents/research-agent/mcp-access";
    let granted = false;
    const { client } = page();
    await screen.findByRole("button", { name: "开始对话" });
    const original = vi.mocked(platformRequest).getMockImplementation()!;
    vi.mocked(platformRequest).mockImplementation(
      async (url, method, body, signal) => {
        if (url === "/agents")
          return [
            { ...published, tools: [], mcp_count: 1, requires_mcp: true },
          ];
        if (url.startsWith(path)) {
          if (method === "PUT") granted = true;
          if (method === "DELETE") {
            granted = false;
            return { granted, stopping: emergency ? 2 : 0 };
          }
          return {
            version_id: "published",
            granted,
            confirmation: granted ? null : "proof",
            grant_id: granted ? "grant" : null,
            connections: [{ name: "orders", tools: ["lookup"] }],
          };
        }
        return original(url, method, body, signal);
      },
    );
    await act(async () => {
      await client.invalidateQueries({ queryKey: ["agents", "market"] });
    });
    expect(await screen.findByText("1 个 MCP 连接")).toBeVisible();
    expect(screen.queryByText("专注对话")).toBeNull();
    fireEvent.click(
      await screen.findByRole("button", { name: "管理 MCP 授权" }),
    );
    expect(await screen.findByText(/lookup/)).toBeVisible();
    expect(granted).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "授权此版本" }));
    expect(await screen.findByText(/已授权/)).toBeVisible();
    expect(platformRequest).toHaveBeenCalledWith(path, "PUT", {
      version_id: "published",
      confirmation: "proof",
    });
    const stop = screen.getByRole("checkbox", { name: /紧急撤权/ });
    expect(stop).not.toBeChecked();
    expect(stop).toHaveAccessibleDescription(/此授权.*整组/);
    if (emergency) fireEvent.click(stop);
    expect(granted).toBe(true);
    fireEvent.click(
      screen.getByRole("button", {
        name: emergency ? "撤销授权并停止任务" : "撤销授权",
      }),
    );
    expect(await screen.findByText(/未授权/)).toBeVisible();
    expect(platformRequest).toHaveBeenCalledWith(
      path + "?grant_id=grant" + (emergency ? "&emergency=true" : ""),
      "DELETE",
    );
    if (emergency)
      expect(screen.getByText(/已请求停止 2 组任务/)).toBeVisible();
  },
);

test("an empty workspace offers authoring without preinstalled demo flows", async () => {
  page(agent, successful_trials, [published]);
  vi.mocked(platformRequest).mockImplementation(async (path) =>
    path === "/agents" ? [published] : [],
  );
  fireEvent.mouseDown(screen.getByRole("tab", { name: "工作流" }), {
    button: 0,
  });
  expect(await screen.findByRole("button", { name: "模板库" })).toBeVisible();
  expect(screen.queryByText("内置流程")).toBeNull();
  expect(screen.queryByText("装箱复核")).toBeNull();
  expect(screen.queryByText("出货复核")).toBeNull();
});

test("a grant from a previous workflow release can be revoked without offering to authorize it again", async () => {
  page(agent, successful_trials, [published]);
  vi.mocked(platformRequest).mockImplementation(async (path) => {
    if (path === "/agents") return [published];
    if (path === "/workflows/drafts")
      return [
        {
          id: "review",
          name: "出货复核",
          description: "",
          current_version: "ship-v2",
          candidate_id: "ship-v2",
          archived: false,
          updated_at: "2026-12-01",
        },
      ];
    if (path === "/workflows")
      return [
        {
          workflow_id: "review",
          version_id: "ship-v2",
          name: "出货复核",
          description: "",
          bindings: [],
          available: true,
          previous_access: [
            {
              agent_id: "stock",
              name: "旧库存助手",
              version_id: "stock-v3",
              grant_id: "grant-old",
            },
          ],
        },
      ];
    if (path === "/agents/stock/mcp-access?grant_id=grant-old")
      return { stopping: 0 };
    return [];
  });
  fireEvent.mouseDown(screen.getByRole("tab", { name: "工作流" }), {
    button: 0,
  });
  fireEvent.click(await screen.findByRole("button", { name: "管理旧版授权" }));
  expect(screen.getByRole("dialog")).toHaveTextContent("stock-v3");
  expect(screen.queryByRole("button", { name: "授权此版本" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "撤销授权" }));
  await waitFor(() =>
    expect(platformRequest).toHaveBeenCalledWith(
      "/agents/stock/mcp-access?grant_id=grant-old",
      "DELETE",
    ),
  );
});
