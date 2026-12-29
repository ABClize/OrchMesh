// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ReactNode } from "react";
import { api } from "@/lib/api";
import { platformRequest } from "@/lib/platform";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
vi.mock("@/features/workspace/ThemeToggle", () => ({
  initializeTheme: vi.fn(),
  ThemeToggle: () => null,
}));
const account = vi.hoisted(() => ({
  id: "alice",
  email: "alice@example.com",
  is_superuser: false,
}));
vi.mock("@/features/auth/useAuth", () => ({
  useAuth: () => ({
    me: {
      data: account,
    },
    signIn: { isPending: false },
  }),
  resetAuthCache: vi.fn(),
}));
vi.mock("@/features/workspace/SidebarLayout", () => ({
  useSidebar: () => ({
    size: "wide",
    visible: true,
    toggle: vi.fn(),
    setOpened: vi.fn(),
  }),
  SidebarLayout: ({
    children,
    sidebar,
  }: {
    children: ReactNode;
    sidebar: ReactNode;
  }) => (
    <>
      {sidebar}
      {children}
    </>
  ),
}));
vi.mock("@/features/workspace/Workbench", () => ({
  Workbench: ({ children }: { children: ReactNode }) => children,
}));
vi.mock("@/features/workspace/AccountMenu", () => ({
  AccountMenu: () => null,
}));
vi.mock("@/features/conversations/Navigation", () => ({
  Navigation: ({
    conversations,
    onSelect,
  }: {
    conversations: { id: string }[];
    onSelect: (item: { id: string }) => void;
  }) => (
    <>
      <p data-testid="conversation-count">{conversations.length}</p>
      {conversations.map((item) => (
        <button key={item.id} onClick={() => onSelect(item)}>
          {item.id}
        </button>
      ))}
    </>
  ),
}));
vi.mock("@/features/chat/DraftChat", () => ({
  DraftChat: ({
    agent,
  }: {
    agent?: { name: string; blank?: boolean } | null;
  }) => (
    <section aria-label="待发送任务" data-blank={!!agent?.blank}>
      {agent?.name ?? "普通对话"}
    </section>
  ),
}));
vi.mock("@/features/chat/Chat", () => ({
  Chat: ({ versionBlocked }: { versionBlocked: boolean }) => (
    <p>{versionBlocked ? "等待升级" : "已有会话"}</p>
  ),
}));
import App from "./App";
import { LeaveConfirmation } from "@/components/LeaveConfirmation";

afterEach(() => {
  cleanup();
  history.replaceState(null, "", "/");
  account.id = "alice";
  account.is_superuser = false;
  localStorage.clear();
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

test("both library entry points open the selected agent input without creating a conversation", async () => {
  const published = {
    id: "mermaid-agent",
    name: "Mermaid 图表助手",
    description: "生成图表源码",
    published_version: "version-one",
    shareable: false,
    tools: [],
    mcp_count: 1,
  };
  vi.spyOn(api, "GET").mockResolvedValue({
    data: [],
    response: new Response(),
  } as never);
  vi.mocked(platformRequest).mockImplementation(async (path, method) => {
    if (method === "POST") return { id: "unwanted-empty-chat" };
    if (path === "/agents?mine=true")
      return [
        {
          id: published.id,
          published_version: published.published_version,
          description: "",
          name: "未发布的新名称",
          has_unpublished_changes: true,
          revision: 3,
          candidate_version: null,
          draft: {
            name: "未发布的新名称",
            description: "",
            instructions: "返回源码",
            tools: [],
          },
        },
      ];
    if (path === "/agents") return [published];
    return [];
  });
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "智能体库" }));
  expect(await screen.findByText("1 个 MCP 连接")).toBeVisible();
  expect(screen.queryByRole("button", { name: "管理 MCP 授权" })).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: "开始对话" }));
  await waitFor(() =>
    expect(
      screen.getByRole("region", { name: "待发送任务" }),
    ).toHaveTextContent("Mermaid 图表助手"),
  );
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.filter(([, method]) => method === "POST"),
  ).toHaveLength(0);
  expect(screen.getByTestId("conversation-count")).toHaveTextContent("0");

  fireEvent.click(screen.getByRole("button", { name: "返回智能体库" }));
  fireEvent.mouseDown(screen.getByRole("tab", { name: "我的智能体" }), {
    button: 0,
    ctrlKey: false,
  });
  fireEvent.click(
    screen.getByRole("button", { name: /使用已发布版本|开始对话/ }),
  );
  await waitFor(() =>
    expect(
      screen.getByRole("region", { name: "待发送任务" }),
    ).toHaveTextContent("Mermaid 图表助手"),
  );
  expect(
    screen.getByRole("region", { name: "待发送任务" }),
  ).not.toHaveTextContent("未发布的新名称");
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.filter(([, method]) => method === "POST"),
  ).toHaveLength(0);
  expect(screen.getByTestId("conversation-count")).toHaveTextContent("0");
});

test.each([
  ["新建空白对话", "old-v1"],
  ["同意新版沿用历史和文件", "old-v1"],
  ["同意新版沿用历史和文件", null],
] as const)(
  "old conversations require an explicit upgrade choice · %s",
  async (choice, previous) => {
    let agent_version: string | null = previous;
    const chat = {
      id: choice + previous + "-chat",
      agent_id: "report",
      trial_revision: null,
      title: "报告",
      project_id: null,
    };
    vi.spyOn(api, "GET").mockImplementation(
      async () =>
        ({
          data: [{ ...chat, agent_version }],
          response: new Response(),
        }) as never,
    );
    vi.mocked(platformRequest).mockImplementation(async (path, method) => {
      if (path === "/activity") return [];
      if (path === "/agents")
        return [
          {
            id: "report",
            name: "报告助手",
            tools: ["web"],
            published_version: "new-v2",
            mcp_count: 1,
            requires_mcp: true,
          },
        ];
      if (method === "POST") agent_version = "new-v2";
      return {};
    });
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: chat.id }));
    const accept = await screen.findByRole("button", { name: choice });
    expect(screen.getByText("等待升级")).toBeVisible();
    expect(
      screen.getByText(previous ? /old-v1 → new-v2/ : /未确认 → new-v2/),
    ).toBeVisible();
    expect(screen.getByText(/不读写个人记忆/)).toBeVisible();
    expect(screen.getByText(/1 个 MCP 连接、访问网页/)).toBeVisible();
    expect(screen.getByRole("button", { name: "管理 MCP 授权" })).toBeVisible();
    expect(platformRequest).not.toHaveBeenCalledWith(
      expect.stringContaining("/upgrade"),
      "POST",
      expect.anything(),
    );
    fireEvent.click(accept);
    if (choice === "新建空白对话") {
      await waitFor(() =>
        expect(
          screen.getByRole("region", { name: "待发送任务" }),
        ).toHaveAttribute("data-blank", "true"),
      );
      await waitFor(() =>
        expect(
          screen.getByRole("region", { name: "待发送任务" }),
        ).toHaveTextContent("报告助手"),
      );
      expect(
        vi
          .mocked(platformRequest)
          .mock.calls.some(([, method]) => method === "POST"),
      ).toBe(false);
    } else {
      expect(await screen.findByText("已有会话")).toBeVisible();
      expect(
        screen.getByRole("button", { name: "管理 MCP 授权" }),
      ).toBeVisible();
      expect(platformRequest).toHaveBeenCalledWith(
        `/conversations/${chat.id}/upgrade`,
        "POST",
        { expected_published_version: "new-v2" },
      );
    }
  },
);

test("opening an obsolete sidebar trial offers a fresh trial of the author's current revision", async () => {
  const old = {
    id: "trial-old",
    agent_id: "trial-agent",
    agent_version: "candidate-old",
    trial_revision: 1,
    project_id: null,
    title: "旧示例",
  };
  const rows = [old];
  vi.spyOn(api, "GET").mockImplementation(
    async () => ({ data: [...rows], response: new Response() }) as never,
  );
  vi.mocked(platformRequest).mockImplementation(async (path, method) => {
    if (path === "/agents/trial-agent")
      return {
        id: "trial-agent",
        revision: 2,
        candidate_version: "candidate-new",
        name: "报告助手",
      };
    if (path === "/conversations" && method === "POST") {
      const current = {
        ...old,
        id: "trial-new",
        trial_revision: 2,
        agent_version: "candidate-new",
      };
      rows.push(current);
      return current;
    }
    if (path === "/conversations") return [...rows];
    return [];
  });
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: old.id }));
  expect(await screen.findByText(/当前草稿已变更/)).toBeVisible();
  expect(screen.getByText("等待升级")).toBeVisible();
  expect(
    screen.queryByRole("button", { name: "同意新版沿用历史和文件" }),
  ).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "重新试运行" }));
  expect(await screen.findByText("已有会话")).toBeVisible();
  expect(platformRequest).toHaveBeenCalledWith("/conversations", "POST", {
    agent_id: "trial-agent",
    trial_revision: 2,
  });
  expect(screen.queryByText(/当前草稿已变更/)).toBeNull();
});

test("a bookmarked settings section survives reload and preserves the selected conversation", async () => {
  const rows = [{ id: "saved", title: "已选会话", archived: false }];
  account.id = "bookmark";
  localStorage.setItem("orchmesh:conversation:bookmark", "saved");
  vi.spyOn(api, "GET").mockResolvedValue({
    data: rows,
    response: new Response(),
  } as never);
  history.replaceState(null, "", "/#/settings/archived");
  const original = render(<App />);
  expect(
    await screen.findByRole("region", { name: "已归档对话管理" }),
  ).toBeVisible();
  fireEvent.mouseDown(screen.getByRole("tab", { name: "常规" }), {
    button: 0,
    ctrlKey: false,
  });
  expect(location.hash).toBe("#/settings");
  original.unmount();
  render(<App />);
  expect(await screen.findByText("外观")).toBeVisible();
  history.back();
  expect(
    await screen.findByRole("region", { name: "已归档对话管理" }),
  ).toBeVisible();
  history.forward();
  expect(await screen.findByText("外观")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "返回" }));
  expect(await screen.findByText("已有会话")).toBeVisible();
});

function adminAccount(id: string) {
  account.id = id;
  account.is_superuser = true;
  vi.spyOn(api, "GET").mockImplementation(
    async () =>
      ({
        data: [
          {
            id: account.id + "-chat",
            title: account.id + " 的对话",
            archived: false,
          },
        ],
        response: new Response(),
      }) as never,
  );
  vi.mocked(platformRequest).mockImplementation(async (path) => {
    if (path === "/activity") return [];
    if (path === "/settings/prompts") {
      const prompts = { assistant: "默认助手内容", platform: "通用内容" };
      return { prompts, defaults: prompts, revision: 1 };
    }
    if (path === "/settings/models") return { models: [], default: null };
    if (path === "/admin/overview")
      return { counts: { agents: 0, users: 0, skills: 0 } };
    return { items: [], total: 0 };
  });
}

test("administrators can bookmark a section and use the browser history across sections", async () => {
  adminAccount("admin");
  history.replaceState(null, "", "/#/admin/users");
  const original = render(<App />);
  expect(await screen.findByRole("heading", { name: "用户" })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "智能体" }));
  expect(location.hash).toBe("#/admin/agents");
  original.unmount();
  render(<App />);
  expect(await screen.findByRole("heading", { name: "智能体" })).toBeVisible();
  history.back();
  expect(await screen.findByRole("heading", { name: "用户" })).toBeVisible();
  history.forward();
  expect(await screen.findByRole("heading", { name: "智能体" })).toBeVisible();
});

test("switching to a regular account on an admin URL falls back to that account's own chat", async () => {
  adminAccount("privileged");
  history.replaceState(null, "", "/#/admin/users");
  const view = render(<App />);
  expect(await screen.findByRole("heading", { name: "用户" })).toBeVisible();
  account.id = "regular";
  account.is_superuser = false;
  localStorage.setItem("orchmesh:conversation:regular", "regular-chat");
  vi.mocked(platformRequest).mockClear();
  view.rerender(<App />);
  expect(await screen.findByText("regular 的对话")).toBeVisible();
  expect(screen.queryByRole("navigation", { name: "管理后台" })).toBeNull();
  expect(location.hash).not.toContain("admin");
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([path]) => path.startsWith("/admin")),
  ).toBe(false);
});

test("browser back lets an administrator keep a dirty prompt or discard it and go back once", async () => {
  adminAccount("editor");
  history.replaceState(null, "", "/#/admin/users");
  render(
    <>
      <App />
      <LeaveConfirmation />
    </>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "提示词" }));
  const textarea = await screen.findByDisplayValue("默认助手内容");
  fireEvent.change(textarea, { target: { value: "尚未保存" } });
  history.back();
  fireEvent.click(await screen.findByRole("button", { name: "继续编辑" }));
  await waitFor(() => expect(location.hash).toBe("#/admin/prompts"));
  expect(screen.getByDisplayValue("尚未保存")).toBeVisible();
  history.back();
  fireEvent.click(
    await screen.findByRole("button", { name: "放弃修改并离开" }),
  );
  expect(await screen.findByRole("heading", { name: "用户" })).toBeVisible();
  expect(location.hash).toBe("#/admin/users");
  history.forward();
  expect(await screen.findByDisplayValue("默认助手内容")).toBeVisible();
});

test("a direct model settings link supports header return across admin sections", async () => {
  adminAccount("setup");
  render(<App />);
  expect(await screen.findByText("普通对话")).toBeVisible();
  location.hash = "#/admin/models";
  expect(
    await screen.findByRole("heading", { name: "模型设置" }),
  ).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "用户" }));
  expect(location.hash).toBe("#/admin/users");
  fireEvent.click(screen.getByRole("button", { name: "返回" }));
  expect(await screen.findByText("普通对话")).toBeVisible();
  expect(location.hash).toBe("");
});
