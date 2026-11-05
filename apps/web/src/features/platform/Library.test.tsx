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
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Library } from "./Library";
import type { Agent } from "./catalog";
import { platformRequest } from "@/lib/platform";
import { useChat } from "@/features/chat/store";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
vi.mock("@/features/chat/Chat", () => ({
  Chat: ({ id, trial }: { id: string; trial: boolean }) => (
    <div data-testid="trial-chat">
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
  draft: {
    name: "调研助手",
    description: "整理调研资料",
    instructions: "调研",
  },
};
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  useChat.getState().reset();
  vi.resetAllMocks();
});
function page() {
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
    if (path === `/agents/${agent.id}`) return agent;
    return [agent];
  });
  render(
    <QueryClientProvider client={client}>
      <Library ownerId="alice" onUnauthorized={vi.fn()} onStart={onStart} />
    </QueryClientProvider>,
  );
  return { onStart };
}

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
    agent_id: "draft:research-agent",
  });
  fireEvent.click(screen.getByRole("button", { name: "返回智能体库" }));
  expect(screen.getByRole("tab", { name: "我的智能体" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(screen.getByRole("textbox", { name: "搜索智能体" })).toHaveValue(
    "调研",
  );
  fireEvent.click(screen.getByRole("button", { name: "使用已发布版本" }));
  await waitFor(() => expect(onStart).toHaveBeenCalledWith(agent.id));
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
