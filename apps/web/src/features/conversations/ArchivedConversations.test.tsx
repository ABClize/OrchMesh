// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { useState } from "react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import type { components } from "@/lib/api-schema";
import { platformRequest } from "@/lib/platform";
import {
  PersonalSettings,
  type SettingsSection,
} from "@/features/settings/PersonalSettings";
import { Navigation } from "./Navigation";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
type Conversation = components["schemas"]["ConversationRead"];
function conversation(
  id: string,
  title: string,
  archived: boolean,
): Conversation {
  return {
    id,
    title,
    archived,
    read_only: false,
    is_branch: false,
    pinned: false,
    reasoning: "default",
    project_id: null,
    directory_id: null,
    agent_id: null,
    agent_version: null,
    trial_revision: null,
    created_at: "2026-11-01T12:00:00Z",
  };
}
let rows: Conversation[];
let restoreError: string | null;
let deleteError: string | null;
let query: QueryClient;
const onOpen = vi.fn();
const onDeleted = vi.fn();
beforeEach(() => {
  rows = [
    conversation("active", "正在阅读的对话", false),
    conversation("old", "历史研究", true),
    conversation("other", "归档计划", true),
  ];
  restoreError = null;
  deleteError = null;
  query = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  vi.mocked(platformRequest).mockImplementation(
    async (path, method = "GET", body) => {
      if (path === "/conversations" && method === "GET") return [...rows];
      if (method === "PATCH") {
        if (restoreError) throw new Error(restoreError);
        const id = path.split("/").at(-1);
        expect(body).toEqual({ archived: false });
        rows = rows.map((row) =>
          row.id === id ? { ...row, archived: false } : row,
        );
        return rows.find((row) => row.id === id);
      }
      if (method === "DELETE") {
        if (deleteError) throw new Error(deleteError);
        rows = rows.filter((row) => path !== `/conversations/${row.id}`);
        return { status: "deleted" };
      }
      throw new Error(`Unexpected request ${method} ${path}`);
    },
  );
});
afterEach(() => {
  cleanup();
  query.clear();
  vi.resetAllMocks();
});

function Harness() {
  const list = useQuery({
    queryKey: ["conversations", "owner"],
    queryFn: () => platformRequest<Conversation[]>("/conversations"),
  });
  const [section, setSection] = useState<SettingsSection>("general");
  return (
    <>
      <Navigation
        ownerId="owner"
        conversations={list.data ?? []}
        id="active"
        onSelect={onOpen}
        onArchive={vi.fn()}
      />
      <PersonalSettings
        ownerId="owner"
        section={section}
        onSectionChange={setSection}
        conversations={list.data ?? []}
        loading={list.isPending}
        failed={list.isError}
        onRetry={() => void list.refetch()}
        onOpen={onOpen}
        onDeleted={onDeleted}
      />
    </>
  );
}
async function openArchive() {
  render(
    <QueryClientProvider client={query}>
      <Harness />
    </QueryClientProvider>,
  );
  await screen.findByRole("button", { name: "正在阅读的对话" });
  expect(screen.queryByRole("button", { name: "已归档" })).toBeNull();
  expect(screen.queryByRole("table", { name: "已归档对话" })).toBeNull();
  fireEvent.mouseDown(screen.getByRole("tab", { name: "已归档对话" }), {
    button: 0,
    ctrlKey: false,
  });
  await screen.findByRole("table", { name: "已归档对话" });
}

test("creation times distinguish same-title conversations seconds apart", async () => {
  rows[1] = {
    ...conversation("first", "你好", true),
    created_at: new Date(2026, 11, 25, 10, 21, 3).toISOString(),
  };
  rows[2] = {
    ...conversation("second", "你好", true),
    created_at: new Date(2026, 11, 25, 10, 21, 9).toISOString(),
  };
  await openArchive();
  const table = screen.getByRole("table", { name: "已归档对话" });
  expect(table).toHaveTextContent("2026/12/25 10:21:03");
  expect(table).toHaveTextContent("2026/12/25 10:21:09");
});

test("archive management lives in settings and opens history without restoring it", async () => {
  await openArchive();
  const table = screen.getByRole("table", { name: "已归档对话" });
  expect(within(table).queryByText("正在阅读的对话")).toBeNull();
  fireEvent.change(screen.getByRole("textbox", { name: "搜索已归档对话" }), {
    target: { value: "研究" },
  });
  expect(within(table).queryByText("归档计划")).toBeNull();
  fireEvent.click(within(table).getByRole("button", { name: "历史研究" }));
  expect(onOpen).toHaveBeenCalledWith(
    expect.objectContaining({ id: "old", archived: true }),
  );
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.every(([, method = "GET"]) => method === "GET"),
  ).toBe(true);
});

test("restore failure preserves the list; retry returns history to sidebar without navigating away", async () => {
  restoreError = "恢复失败，请重试。";
  await openArchive();
  const sidebar = screen.getByRole("navigation", { name: "对话列表" });
  fireEvent.click(screen.getByRole("button", { name: "恢复对话“历史研究”" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "恢复失败，请重试。",
  );
  expect(
    within(sidebar).queryByRole("button", { name: "历史研究" }),
  ).toBeNull();
  restoreError = null;
  fireEvent.click(screen.getByRole("button", { name: "恢复对话“历史研究”" }));
  await within(sidebar).findByRole("button", { name: "历史研究" });
  expect(
    within(screen.getByRole("table", { name: "已归档对话" })).queryByText(
      "历史研究",
    ),
  ).toBeNull();
  expect(screen.getByRole("status")).toHaveTextContent("已恢复“历史研究”");
  expect(screen.getByRole("tab", { name: "已归档对话" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(onOpen).not.toHaveBeenCalled();
  expect(onDeleted).not.toHaveBeenCalled();
});

test("permanent deletion needs confirmation, keeps context on failure and refreshes only after success", async () => {
  await openArchive();
  fireEvent.change(screen.getByRole("textbox", { name: "搜索已归档对话" }), {
    target: { value: "研究" },
  });
  fireEvent.click(screen.getByRole("button", { name: "删除对话“历史研究”" }));
  expect(screen.getByRole("alertdialog")).toBeTruthy();
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([, method]) => method === "DELETE"),
  ).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "删除对话“历史研究”" }),
    ).toHaveFocus(),
  );
  deleteError = "删除失败，请重试。";
  fireEvent.click(screen.getByRole("button", { name: "删除对话“历史研究”" }));
  fireEvent.click(screen.getByRole("button", { name: "删除对话" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "删除失败，请重试。",
  );
  expect(onDeleted).not.toHaveBeenCalled();
  deleteError = null;
  fireEvent.click(screen.getByRole("button", { name: "删除对话" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(onDeleted).toHaveBeenCalledWith("old");
  expect(screen.getByRole("textbox", { name: "搜索已归档对话" })).toHaveValue(
    "研究",
  );
  expect(screen.getByText("标题无匹配，回车搜正文")).toBeTruthy();
  expect(screen.getByRole("textbox", { name: "搜索已归档对话" })).toHaveFocus();
});

test("title filtering is instant, full text search opens only matches in its own list", async () => {
  await openArchive();
  const recent = within(screen.getByRole("navigation", { name: "对话列表" }));
  const archived = within(
    screen.getByRole("region", { name: "已归档对话管理" }),
  );
  const keyword = "只有正文出现";
  const input = recent.getByRole("textbox");
  fireEvent.change(input, { target: { value: keyword } });
  expect(recent.queryByText("正在阅读的对话")).toBeNull();
  expect(recent.getByText("标题无匹配，回车搜正文")).toBeVisible();
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([, method]) => method === "POST"),
  ).toBe(false);
  vi.mocked(platformRequest).mockImplementation(async (path, method, body) => {
    if (path === "/conversations/search" && method === "POST") {
      const search = body as { query: string; archived: boolean };
      expect(body).toMatchObject({ include_snippets: true });
      if (search.query === keyword)
        return {
          [search.archived ? "other" : "active"]: "…只有正文出现的核对词",
        };
    }
    throw new Error("unexpected search");
  });
  for (const [list, title] of [
    [recent, "正在阅读的对话"],
    [archived, "归档计划"],
  ] as const) {
    fireEvent.change(list.getByRole("textbox"), { target: { value: keyword } });
    fireEvent.click(list.getByRole("button", { name: "搜正文" }));
    expect(await list.findByText("…只有正文出现的核对词")).toBeVisible();
    fireEvent.click(await list.findByRole("button", { name: title }));
    expect(onOpen).toHaveBeenLastCalledWith(expect.objectContaining({ title }));
  }
  expect(archived.queryByText("历史研究")).toBeNull();
  fireEvent.change(archived.getByRole("textbox"), {
    target: { value: "研究" },
  });
  expect(archived.queryByText("…只有正文出现的核对词")).toBeNull();
  expect(archived.getByText("历史研究")).toBeVisible();
  expect(archived.queryByText("归档计划")).toBeNull();
});
