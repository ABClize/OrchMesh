// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Navigation } from "./Navigation";
import { platformRequest } from "@/lib/platform";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
// Exercise management state transitions independently of Radix pointer dispatch.
vi.mock("@/components/ui/dropdown-menu", () => ({
  DropdownMenu: ({ children }: React.PropsWithChildren) => (
    <div>{children}</div>
  ),
  DropdownMenuTrigger: ({ children }: React.PropsWithChildren) => (
    <div>{children}</div>
  ),
  DropdownMenuContent: ({ children }: React.PropsWithChildren) => (
    <div>{children}</div>
  ),
  DropdownMenuGroup: ({ children }: React.PropsWithChildren) => (
    <div>{children}</div>
  ),
  DropdownMenuItem: ({
    children,
    onSelect,
  }: React.PropsWithChildren<{ onSelect: () => void }>) => (
    <button onClick={onSelect}>{children}</button>
  ),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});
test.each(["loading", "failed"] as const)(
  "%s history is not an empty conversation list",
  (state) => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Navigation
          ownerId="owner"
          conversations={[]}
          id={null}
          onSelect={vi.fn()}
          onArchive={vi.fn()}
          loading={state === "loading"}
          failed={state === "failed"}
        />
      </QueryClientProvider>,
    );
    expect(screen.queryByText("开始一段新对话")).toBeNull();
    expect(screen.queryByText(/最近对话 · 0/)).toBeNull();
  },
);
function setup(readOnly = false) {
  const onArchive = vi.fn();
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <Navigation
        ownerId="owner"
        conversations={[
          {
            id: "one",
            title: "验收对话",
            archived: false,
            read_only: readOnly,
            pinned: false,
            reasoning: "default",
            project_id: null,
            directory_id: null,
            agent_id: null,
            agent_version: null,
            trial_revision: null,
            created_at: "2026-10-27",
          },
        ]}
        id="one"
        onSelect={vi.fn()}
        onArchive={onArchive}
      />
    </QueryClientProvider>,
  );
  return onArchive;
}
test("failed archive keeps the current conversation open", async () => {
  vi.mocked(platformRequest).mockRejectedValue(new Error("任务正在执行"));
  const closed = setup();
  fireEvent.click(screen.getByRole("button", { name: "归档" }));
  expect(await screen.findByRole("alert")).toHaveProperty(
    "textContent",
    "任务正在执行",
  );
  expect(closed).not.toHaveBeenCalled();
});

test("read-only history continues through the explicit new-conversation action", async () => {
  vi.mocked(platformRequest).mockResolvedValue({ id: "new-conversation" });
  const archived = setup(true);
  fireEvent.click(screen.getByRole("button", { name: "在新对话继续" }));
  await vi.waitFor(() => {
    expect(platformRequest).toHaveBeenCalledWith(
      "/conversations/one/fork",
      "POST",
    );
  });
  expect(archived).not.toHaveBeenCalled();
});

test("navigation preserves pinned history without booting a project runtime", () => {
  const select = vi.fn();
  const rows = [
    { id: "ordinary", title: "普通会话", pinned: false, archived: false },
    { id: "pinned", title: "已置顶历史", pinned: true, archived: false },
    { id: "archived", title: "归档会话", pinned: false, archived: true },
  ].map((row) => ({
    ...row,
    project_id: null,
    directory_id: null,
    agent_id: null,
    agent_version: null,
    trial_revision: null,
    created_at: "2026-10-27",
    reasoning: "default",
    read_only: false,
  }));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Navigation
        ownerId="owner"
        conversations={rows}
        id={null}
        onSelect={select}
        onArchive={vi.fn()}
      />
    </QueryClientProvider>,
  );
  expect(screen.queryByRole("button", { name: "新建项目" })).toBeNull();
  expect(screen.queryByRole("button", { name: "归档会话" })).toBeNull();
  expect(screen.queryByRole("button", { name: "已归档" })).toBeNull();
  const pinned = screen.getByRole("button", {
    name: "已置顶历史",
  });
  fireEvent.click(pinned);
  expect(select).toHaveBeenCalledWith(rows[1]);
  const ordinary = screen.getByRole("button", {
    name: "普通会话",
  });
  expect(
    pinned.compareDocumentPosition(ordinary) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});
