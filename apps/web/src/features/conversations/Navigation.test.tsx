// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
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
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = (archived: boolean) => (
    <QueryClientProvider client={client}>
      <Navigation
        ownerId="owner"
        conversations={[
          {
            id: "one",
            title: "验收对话",
            archived,
            read_only: readOnly,
            is_branch: false,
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
    </QueryClientProvider>
  );
  const page = render(view(false));
  return {
    onArchive,
    setArchived: (archived: boolean) => page.rerender(view(archived)),
  };
}
test("failed archive keeps the current conversation open", async () => {
  vi.mocked(platformRequest).mockRejectedValue(new Error("任务正在执行"));
  const { onArchive: closed } = setup();
  fireEvent.click(screen.getByRole("button", { name: "归档" }));
  expect(await screen.findByRole("alert")).toHaveProperty(
    "textContent",
    "任务正在执行",
  );
  expect(closed).not.toHaveBeenCalled();
});

test("read-only history continues through the explicit new-conversation action", async () => {
  vi.mocked(platformRequest).mockResolvedValue({ id: "new-conversation" });
  const { onArchive: archived } = setup(true);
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
    { id: "branch", title: "重命名后的对话", pinned: false, archived: false },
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
    is_branch: row.id === "branch",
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
  expect(
    screen.getByRole("button", { name: /分支\s*重命名后的对话/ }),
  ).toBeVisible();
  fireEvent.click(pinned);
  expect(select).toHaveBeenCalledWith(rows[2]);
  const ordinary = screen.getByRole("button", {
    name: "普通会话",
  });
  expect(
    pinned.compareDocumentPosition(ordinary) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

test("trials are grouped by metadata, while pinned, active and searched trials stay visible", () => {
  const client = new QueryClient();
  const row = {
    id: "trial",
    title: "核对样例",
    archived: false,
    pinned: false,
    project_id: null,
    directory_id: null,
    agent_id: null,
    agent_version: null,
    trial_revision: 1,
    trial_name: "样本复核员",
    trial_status: "succeeded" as const,
    created_at: "2026-10-27",
    reasoning: "default",
    read_only: false,
    is_branch: false,
  };
  const view = (id: string | null) => (
    <QueryClientProvider client={client}>
      <Navigation
        ownerId="owner"
        id={id}
        conversations={[
          row,
          { ...row, id: "pin", title: "置顶样例", pinned: true },
          {
            ...row,
            id: "ordinary",
            title: "试运行报告",
            trial_revision: null,
            trial_name: null,
            trial_status: null,
          },
          { ...row, id: "archived", archived: true },
        ]}
        onSelect={vi.fn()}
        onArchive={vi.fn()}
      />
    </QueryClientProvider>
  );
  const page = render(view(null));
  expect(screen.getByText("最近对话 · 2")).toBeVisible();
  expect(screen.getByText("试运行 · 1").closest("details")).not.toHaveAttribute(
    "open",
  );
  expect(screen.getByText("核对样例")).not.toBeVisible();
  expect(screen.getByText("置顶样例")).toBeVisible();
  expect(screen.getByText("试运行报告")).toBeVisible();
  page.rerender(view("trial"));
  expect(screen.getByText("核对样例")).toBeVisible();
  expect(screen.getByText("核对样例").closest("button")).toHaveTextContent(
    /样本复核员.*修订 1 · 已完成/,
  );
  page.rerender(view(null));
  fireEvent.change(screen.getByLabelText("搜索对话"), {
    target: { value: "样本复核员" },
  });
  expect(screen.getByText("核对样例")).toBeVisible();
  expect(screen.queryByText("试运行 · 1")).toBeNull();
});

test("an archived conversation can be restored in place and retried on failure", async () => {
  vi.mocked(platformRequest)
    .mockResolvedValueOnce({ id: "one", archived: true })
    .mockRejectedValueOnce(new Error("恢复失败"))
    .mockResolvedValueOnce({ id: "one", archived: false });
  const { onArchive: closed, setArchived } = setup();
  fireEvent.click(screen.getByRole("button", { name: "归档" }));
  await vi.waitFor(() => expect(closed).toHaveBeenCalledWith("one"));
  setArchived(true);
  const restore = await screen.findByRole("button", { name: "恢复" });
  fireEvent.click(restore);
  expect(await screen.findByRole("alert")).toHaveTextContent("恢复失败");
  fireEvent.click(restore);
  await vi.waitFor(() => expect(restore).not.toBeInTheDocument());
  expect(platformRequest).toHaveBeenLastCalledWith(
    "/conversations/one",
    "PATCH",
    { archived: false },
  );
  expect(closed).toHaveBeenCalledTimes(1);
});

test("no results is only reported after a successful full-text search", async () => {
  vi.mocked(platformRequest)
    .mockRejectedValueOnce(new Error("失败"))
    .mockResolvedValueOnce({});
  setup();
  fireEvent.change(screen.getByLabelText("搜索对话"), {
    target: { value: "稿件" },
  });
  fireEvent.click(screen.getByRole("button", { name: "搜正文" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("正文搜索失败");
  expect(screen.queryByText("没有匹配的对话")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "搜正文" }));
  expect(await screen.findByText("没有匹配的对话")).toBeVisible();
});

test("an archive notice disappears when the conversation was restored in settings", async () => {
  vi.mocked(platformRequest).mockResolvedValueOnce({
    id: "one",
    archived: true,
  });
  const { onArchive, setArchived } = setup();
  fireEvent.click(screen.getByRole("button", { name: "归档" }));
  await vi.waitFor(() => expect(onArchive).toHaveBeenCalledWith("one"));
  setArchived(true);
  expect(await screen.findByRole("button", { name: "恢复" })).toBeVisible();
  setArchived(false);
  expect(screen.queryByRole("button", { name: "恢复" })).toBeNull();
});
