// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AdminPanel } from "./AdminPanel";
import { platformRequest } from "@/lib/platform";
import type { Row } from "./types";
import { TooltipProvider } from "@/components/ui/tooltip";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
vi.mock("./TaskReview", () => ({ TaskReview: () => null }));
vi.mock("./AdminAgentEditor", () => ({
  AdminAgentEditor: ({ onClose }: { onClose: () => void }) => (
    <div role="dialog">
      <button onClick={onClose}>关闭编辑测试</button>
    </div>
  ),
}));
vi.mock("@/features/models/ModelSettings", () => ({
  ModelSettings: () => null,
}));
vi.mock("@/features/settings/PromptSettings", () => ({
  PromptSettings: () => null,
}));
vi.mock("@/features/skills/SkillLibrary", () => ({ SkillLibrary: () => null }));

let rows: Row[];
const remove = vi.fn();
const removeAgents = vi.fn();
const originalScrollIntoView = HTMLElement.prototype.scrollIntoView;
beforeEach(() => {
  // Radix Select scrolls its focused option; jsdom does not implement scrolling.
  HTMLElement.prototype.scrollIntoView = vi.fn();
  rows = [
    {
      id: "root-a",
      title: "已结束任务 A",
      root_id: "root-a",
      parent_id: null,
      status: "completed",
      can_delete: true,
    },
    {
      id: "child-a",
      title: "子任务 A",
      root_id: "root-a",
      parent_id: "root-a",
      status: "completed",
      can_delete: false,
      delete_block_reason: "子任务随主任务一起删除。",
    },
    {
      id: "running-b",
      title: "运行中任务 B",
      root_id: "running-b",
      parent_id: null,
      status: "running",
      can_delete: false,
      delete_block_reason: "请先停止任务。",
    },
    {
      id: "root-c",
      title: "已结束任务 C",
      root_id: "root-c",
      parent_id: null,
      status: "failed",
      can_delete: true,
    },
  ];
  remove.mockResolvedValue({ deleted_tasks: 1 });
  removeAgents.mockResolvedValue({ deleted_agents: 1 });
  vi.mocked(platformRequest).mockImplementation(async (path, method, body) => {
    if (path === "/admin/overview")
      return {
        counts: {
          tasks: rows.length,
          agents: rows.filter((row) => row.status !== "已删除").length,
        },
        statuses: {},
        attached_workers: 0,
      };
    if (path === "/admin/tasks/delete" && method === "POST") {
      const result = await remove(body);
      const ids = (body as { task_ids: string[] }).task_ids;
      rows = rows.filter((row) => !ids.includes(row.root_id!));
      return result;
    }
    if (path === "/admin/agents/delete" && method === "POST") {
      const result = await removeAgents(body);
      const ids = (body as { agent_ids: string[] }).agent_ids;
      rows = rows.map((row) =>
        ids.includes(row.id)
          ? { ...row, status: "已删除", can_delete: false }
          : row,
      );
      return result;
    }
    const params = new URL("http://test" + path).searchParams;
    const visible = rows.filter(
      (row) =>
        (row.title ?? row.name ?? "").includes(params.get("search") ?? "") &&
        (!path.startsWith("/admin/agents?") ||
          (params.get("status") === "archived"
            ? row.status === "已删除"
            : row.status !== "已删除")),
    );
    const offset = Number(params.get("offset") ?? 0);
    return { total: visible.length, items: visible.slice(offset, offset + 50) };
  });
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  HTMLElement.prototype.scrollIntoView = originalScrollIntoView;
});
async function page(section = "任务", first = "已结束任务 A") {
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={query}>
      <TooltipProvider>
        <AdminPanel />
      </TooltipProvider>
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: section }));
  await screen.findByText(first);
  return query;
}

async function openDelete(id: string) {
  fireEvent.keyDown(
    screen.getByRole("button", { name: `记录 ${id.slice(0, 8)} 的操作` }),
    { key: "Enter" },
  );
  fireEvent.click(await screen.findByRole("menuitem", { name: "删除任务" }));
}

test("cancel preserves records; failure stays open and retry refreshes list and overview", async () => {
  remove.mockRejectedValueOnce(new Error("任务仍在执行，请刷新后重试。"));
  const query = await page();
  await openDelete("root-a");
  expect(screen.getByRole("alertdialog")).toBeTruthy();
  expect(screen.getByText(/已有对话、交付文件和执行记录会保留/)).toBeTruthy();
  expect(remove).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(screen.queryByRole("alertdialog")).toBeNull();
  expect(remove).not.toHaveBeenCalled();
  await openDelete("root-a");
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(screen.getByText("任务仍在执行，请刷新后重试。")).toBeTruthy();
  expect(screen.getByRole("alertdialog")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(remove).toHaveBeenLastCalledWith({ task_ids: ["root-a"] });
  expect(screen.queryByText("已结束任务 A")).toBeNull();
  expect(screen.queryByText("子任务 A")).toBeNull();
  expect(screen.getByText("已结束任务 C")).toBeTruthy();
  expect(query.getQueryData(["admin", "overview"])).toMatchObject({
    counts: { tasks: 2 },
  });
  query.clear();
});

test("bulk selection only includes eligible roots", async () => {
  const query = await page();
  expect(
    screen.getByRole("checkbox", { name: "选择任务 child-a" }),
  ).toBeDisabled();
  expect(screen.queryByRole("toolbar")).toBeNull();
  fireEvent.keyDown(
    screen.getByRole("button", { name: "记录 running- 的操作" }),
    { key: "Enter" },
  );
  expect(
    await screen.findByRole("menuitem", { name: "删除任务" }),
  ).toHaveAttribute("aria-disabled", "true");
  fireEvent.keyDown(document, { key: "Escape" });
  fireEvent.click(
    screen.getByRole("checkbox", { name: "选择本页可删除的主任务" }),
  );
  expect(await screen.findByRole("toolbar")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "清除选择" }));
  expect(screen.queryByRole("toolbar")).toBeNull();
  fireEvent.click(
    screen.getByRole("checkbox", { name: "选择本页可删除的主任务" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "批量删除（2）" }));
  expect(
    screen.getByRole("heading", { name: "删除选中的 2 个主任务？" }),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(screen.getByRole("toolbar")).toBeTruthy();
  expect(screen.getByRole("button", { name: "批量删除（2）" })).toBeTruthy();
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "批量删除（2）" })).toHaveFocus(),
  );
  expect(remove).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "批量删除（2）" }));
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(remove).toHaveBeenCalledWith({ task_ids: ["root-a", "root-c"] });
  expect(screen.queryByRole("toolbar")).toBeNull();
  query.clear();
});

test("changing filters clears selection rather than deleting hidden records", async () => {
  const query = await page();
  fireEvent.click(
    screen.getByRole("checkbox", { name: "选择本页可删除的主任务" }),
  );
  fireEvent.change(screen.getByRole("textbox", { name: "搜索记录" }), {
    target: { value: "任务 C" },
  });
  await screen.findByText("已结束任务 C");
  expect(
    screen.getByRole("checkbox", { name: "选择任务 root-c" }),
  ).not.toBeChecked();
  expect(screen.queryByRole("toolbar")).toBeNull();
  expect(remove).not.toHaveBeenCalled();
  query.clear();
});

test("deleting the final page returns to the first page", async () => {
  rows = Array.from({ length: 51 }, (_, i) => ({
    id: `task-${i}`,
    root_id: `task-${i}`,
    title: i === 0 ? "已结束任务 A" : `已结束任务 ${i}`,
    status: "completed",
    can_delete: true,
  }));
  const query = await page();
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("已结束任务 50");
  await openDelete("task-50");
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  await screen.findByText("已结束任务 A");
  expect(screen.getByRole("button", { name: "上一页" })).toBeDisabled();
  expect(screen.getByText("第 1/1 页 · 1–50 条，共 50 条")).toBeTruthy();
  query.clear();
});

test("opening and closing an editor retains server-side search and pagination", async () => {
  rows = Array.from({ length: 51 }, (_, i) => ({
    id: `agent-${i}`,
    name: `助手 ${i}`,
    title: `助手 ${i}`,
    status: "草稿",
  }));
  const query = await page("智能体", "助手 0");
  fireEvent.change(screen.getByRole("textbox", { name: "搜索记录" }), {
    target: { value: "助手" },
  });
  await screen.findByText("助手 0");
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("助手 50");
  fireEvent.keyDown(
    screen.getByRole("button", { name: "记录 agent-50 的操作" }),
    { key: "Enter" },
  );
  fireEvent.click(await screen.findByRole("menuitem", { name: "编辑智能体" }));
  expect(await screen.findByRole("dialog")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "关闭编辑测试" }));
  expect(screen.getByRole("textbox", { name: "搜索记录" })).toHaveValue("助手");
  expect(screen.getByText("助手 50")).toBeTruthy();
  expect(screen.getByText("第 2/2 页 · 51–51 条，共 51 条")).toBeTruthy();
  query.clear();
});

test("agents have concise names and atomic bulk deletion with cancellation and retry", async () => {
  rows = [
    {
      id: "agent-a",
      name: "助手 A",
      description: "简介只在详情查看",
      published_version: "version-a",
      status: "已发布",
      can_delete: true,
    },
    { id: "agent-b", name: "助手 B", status: "草稿", can_delete: true },
  ];
  removeAgents.mockRejectedValueOnce(new Error("暂时无法删除，请重试。"));
  const query = await page("智能体", "助手 A");
  query.setQueryData(["agents", "mine"], rows);
  expect(
    screen.getByRole("button", { name: "助手 A" }).closest("td"),
  ).toHaveTextContent(/^助手 A$/);
  expect(screen.queryByText("简介只在详情查看")).toBeNull();
  fireEvent.click(
    screen.getByRole("checkbox", { name: "选择本页可删除的智能体" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "批量删除（2）" }));
  expect(
    screen.getByRole("heading", { name: "删除选中的 2 个智能体？" }),
  ).toBeTruthy();
  expect(screen.getByText(/已接收的任务继续使用原版本/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "批量删除（2）" })).toHaveFocus(),
  );
  expect(removeAgents).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "批量删除（2）" }));
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "暂时无法删除，请重试。",
  );
  expect(screen.getByRole("alertdialog")).toBeTruthy();
  expect(
    screen.getByRole("checkbox", { name: "选择智能体 agent-a", hidden: true }),
  ).toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(removeAgents).toHaveBeenLastCalledWith({
    agent_ids: ["agent-a", "agent-b"],
  });
  expect(removeAgents).toHaveBeenCalledTimes(2);
  expect(remove).not.toHaveBeenCalled();
  expect(screen.queryByRole("toolbar")).toBeNull();
  expect(screen.getByText("没有符合条件的记录。")).toBeTruthy();
  expect(query.getQueryData(["admin", "overview"])).toMatchObject({
    counts: { agents: 0 },
  });
  expect(query.getQueryState(["agents", "mine"])?.isInvalidated).toBe(true);
  query.clear();
});

test("agent filters clear hidden selections and archived agents cannot be selected", async () => {
  rows = [
    { id: "agent-a", name: "助手 A", status: "草稿", can_delete: true },
    { id: "agent-b", name: "助手 B", status: "草稿", can_delete: true },
    { id: "archived", name: "已删除助手", status: "已删除", can_delete: false },
  ];
  const query = await page("智能体", "助手 A");
  fireEvent.click(screen.getByRole("checkbox", { name: "选择智能体 agent-a" }));
  fireEvent.change(screen.getByRole("textbox", { name: "搜索记录" }), {
    target: { value: "助手 B" },
  });
  await screen.findByText("助手 B");
  expect(screen.queryByRole("toolbar")).toBeNull();
  expect(
    screen.getByRole("checkbox", { name: "选择智能体 agent-b" }),
  ).not.toBeChecked();
  fireEvent.change(screen.getByRole("textbox", { name: "搜索记录" }), {
    target: { value: "" },
  });
  fireEvent.keyDown(screen.getByRole("combobox", { name: "全部状态" }), {
    key: "ArrowDown",
  });
  fireEvent.click(await screen.findByRole("option", { name: "已删除" }));
  await screen.findByText("已删除助手");
  expect(
    screen.getByRole("checkbox", { name: "选择智能体 archived" }),
  ).toBeDisabled();
  expect(
    screen.getByRole("checkbox", { name: "选择本页可删除的智能体" }),
  ).toBeDisabled();
  expect(screen.queryByRole("toolbar")).toBeNull();
  expect(removeAgents).not.toHaveBeenCalled();
  query.clear();
});

test("single agent deletion on the final page returns to a valid page", async () => {
  rows = Array.from({ length: 51 }, (_, i) => ({
    id: `agent-${i}`,
    name: `助手 ${i}`,
    status: "草稿",
    can_delete: true,
  }));
  const query = await page("智能体", "助手 0");
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("助手 50");
  fireEvent.keyDown(
    screen.getByRole("button", { name: "记录 agent-50 的操作" }),
    { key: "Enter" },
  );
  fireEvent.click(await screen.findByRole("menuitem", { name: "删除智能体" }));
  expect(screen.getByRole("heading", { name: "删除此智能体？" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  await screen.findByText("助手 0");
  expect(removeAgents).toHaveBeenCalledWith({ agent_ids: ["agent-50"] });
  expect(screen.getByText("第 1/1 页 · 1–50 条，共 50 条")).toBeTruthy();
  expect(screen.getByRole("button", { name: "上一页" })).toBeDisabled();
  query.clear();
});
