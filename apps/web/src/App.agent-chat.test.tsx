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
}));
vi.mock("@/features/auth/useAuth", () => ({
  useAuth: () => ({
    me: {
      data: { id: "alice", email: "alice@example.com", is_superuser: false },
    },
    signIn: { isPending: false },
  }),
  resetAuthCache: vi.fn(),
}));
vi.mock("@/features/workspace/SidebarLayout", () => ({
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
  Navigation: ({ conversations }: { conversations: { id: string }[] }) => (
    <p data-testid="conversation-count">{conversations.length}</p>
  ),
}));
vi.mock("@/features/chat/DraftChat", () => ({
  DraftChat: ({ agent }: { agent?: { name: string } | null }) => (
    <section aria-label="待发送任务">{agent?.name ?? "普通对话"}</section>
  ),
}));
vi.mock("@/features/chat/Chat", () => ({ Chat: () => <p>已有会话</p> }));
import App from "./App";

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.restoreAllMocks();
});

test("both library entry points open the selected agent input without creating a conversation", async () => {
  const published = {
    id: "mermaid-agent",
    name: "Mermaid 图表助手",
    description: "生成图表源码",
    published_version: "version-one",
    has_unpublished_changes: false,
    draft_error: null,
    draft: {
      name: "Mermaid 图表助手",
      description: "生成图表源码",
      instructions: "返回源码",
      tools: [],
    },
  };
  vi.spyOn(api, "GET").mockResolvedValue({
    data: [],
    response: new Response(),
  } as never);
  vi.mocked(platformRequest).mockImplementation(async (path, method) => {
    if (method === "POST") return { id: "unwanted-empty-chat" };
    if (path === "/agents?mine=true")
      return [
        { ...published, name: "未发布的新名称", has_unpublished_changes: true },
      ];
    if (path === "/agents") return [published];
    return [];
  });
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "智能体库" }));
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
