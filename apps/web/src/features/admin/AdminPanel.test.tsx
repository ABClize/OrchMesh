// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { components } from "@/lib/api-schema";
import { platformRequest } from "@/lib/platform";
import { useState } from "react";
import { AdminPanel, type AdminSection } from "./AdminPanel";
import type { Row } from "./types";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
vi.mock("./AdminAgentEditor", () => ({
  AdminAgentEditor: ({ id, onClose }: { id: string; onClose: () => void }) => (
    <div role="dialog" aria-label="智能体编辑测试">
      <span>正在编辑 {id}</span>
      <button onClick={onClose}>关闭编辑测试</button>
    </div>
  ),
}));
vi.mock("@/features/models/ModelSettings", () => ({
  ModelSettings: () => <div>模型配置测试</div>,
}));
vi.mock("@/features/settings/PromptSettings", () => ({
  PromptSettings: () => null,
}));
vi.mock("@/features/skills/SkillLibrary", () => ({ SkillLibrary: () => null }));

type Agent = Row & { owner_id: string };
let agents: Agent[];
let users: Row[];
let runtime: components["schemas"]["RuntimePage"];
const removeAgents = vi.fn();
const clients: QueryClient[] = [];
const originalScrollIntoView = HTMLElement.prototype.scrollIntoView;
const agent = (id: string, name: string, owner_id = "owner-one"): Agent => ({
  id,
  revision: 1,
  name,
  owner_id,
  owner: owner_id === "owner-one" ? "one@example.com" : "two@example.com",
  status: "草稿",
  can_delete: true,
});

beforeEach(() => {
  HTMLElement.prototype.scrollIntoView = vi.fn();
  runtime = {
    checked_at: "2026-12-22T03:15:17Z",
    dbos_available: true,
    total: 0,
    items: [],
  };
  users = [
    {
      id: "owner-one",
      email: "one@example.com",
      is_active: true,
      is_superuser: false,
    },
    {
      id: "owner-two",
      email: "two@example.com",
      is_active: false,
      is_superuser: true,
    },
  ];
  agents = [
    agent("agent-a", "助手 A"),
    agent("agent-b", "助手 B"),
    agent("agent-c", "助手 C", "owner-two"),
  ];
  removeAgents.mockResolvedValue({ deleted_agents: 1 });
  vi.mocked(platformRequest).mockImplementation(async (path, method, body) => {
    if (path === "/admin/overview")
      return {
        counts: {
          users: users.length,
          agents: agents.filter((row) => row.status !== "已删除").length,
          skills: 2,
          tasks: 12,
        },
        statuses: { running: 2, failed: 1, completed: 9 },
        attached_workers: 2,
      };
    if (path === "/admin/agents/delete" && method === "POST") {
      const result = await removeAgents(body);
      const ids = Object.keys(
        (body as { expected_revisions: Record<string, number> })
          .expected_revisions,
      );
      agents = agents.map((row) =>
        ids.includes(row.id)
          ? { ...row, status: "已删除", can_delete: false }
          : row,
      );
      return result;
    }
    const params = new URL("http://test" + path).searchParams;
    const offset = Number(params.get("offset") ?? 0);
    if (path.startsWith("/admin/runtime?")) {
      const visible = runtime.items.filter(
        (row) =>
          !params.has("task_id") || params.get("task_id") === row.task_id,
      );
      return {
        ...runtime,
        total: visible.length,
        items: visible.slice(offset, offset + 50),
      };
    }
    if (path.startsWith("/admin/users?")) {
      const visible = users.filter(
        (row) =>
          row.email?.includes(params.get("search") ?? "") &&
          (!params.get("status") ||
            row.is_active === (params.get("status") === "active")) &&
          (!params.get("role") ||
            !!row.is_superuser === (params.get("role") === "admin")),
      );
      return {
        total: visible.length,
        items: visible.slice(offset, offset + 50),
      };
    }
    if (path.startsWith("/admin/agents?")) {
      const status = params.get("status");
      const visible = agents.filter(
        (row) =>
          `${row.name} ${row.owner}`.includes(params.get("search") ?? "") &&
          (!params.get("owner_id") ||
            row.owner_id === params.get("owner_id")) &&
          (status === "archived"
            ? row.status === "已删除"
            : row.status !== "已删除" &&
              (!status ||
                row.status === (status === "draft" ? "草稿" : "已发布"))),
      );
      return {
        total: visible.length,
        items: visible.slice(offset, offset + 50),
      };
    }
    throw new Error("Unexpected request " + path);
  });
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.resetAllMocks();
  HTMLElement.prototype.scrollIntoView = originalScrollIntoView;
});
function ControlledPanel() {
  const [section, setSection] = useState<AdminSection>("overview");
  return <AdminPanel section={section} onSectionChange={setSection} />;
}
function mount() {
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(query);
  render(
    <QueryClientProvider client={query}>
      <TooltipProvider>
        <ControlledPanel />
      </TooltipProvider>
    </QueryClientProvider>,
  );
  return query;
}
async function page(section = "智能体", first = "助手 A") {
  const query = mount();
  fireEvent.click(screen.getByRole("button", { name: section }));
  await screen.findByText(first);
  return query;
}
async function menu(id: string) {
  fireEvent.keyDown(
    screen.getByRole("button", { name: `记录 ${id.slice(0, 8)} 的操作` }),
    { key: "Enter" },
  );
  await screen.findByRole("menu");
}
async function option(label: string, value: string) {
  fireEvent.keyDown(screen.getByRole("combobox", { name: label }), {
    key: "ArrowDown",
  });
  fireEvent.click(await screen.findByRole("option", { name: value }));
}
function paths(prefix: string) {
  return vi
    .mocked(platformRequest)
    .mock.calls.filter(([path]) => path.startsWith(prefix))
    .map(([path]) => new URL("http://test" + path));
}

test("overview shows only management counts without task statistics or navigation", async () => {
  mount();
  await screen.findByRole("button", { name: "查看用户" });
  expect(
    within(screen.getByRole("navigation", { name: "管理后台" })).queryByRole(
      "button",
      { name: "任务" },
    ),
  ).toBeNull();
  expect(screen.queryByText("任务")).toBeNull();
  expect(screen.queryByText("任务状态")).toBeNull();
  expect(screen.queryByText("失败")).toBeNull();
  expect(screen.queryByText("12")).toBeNull();
  expect(screen.getByRole("button", { name: "查看智能体" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "查看技能" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: /查看.*任务/ })).toBeNull();
  expect(screen.queryByRole("button", { name: "运行状态" })).toBeNull();
  expect(screen.queryByText("当前执行任务")).toBeNull();
  expect(screen.queryByText("查看失败任务")).toBeNull();
  expect(screen.queryByText(/查看明细/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "模型配置" }));
  expect(await screen.findByText("模型配置测试")).toBeTruthy();
  expect(paths("/admin/tasks")).toHaveLength(0);
  expect(paths("/admin/task-sessions")).toHaveLength(0);
  expect(paths("/admin/runtime")).toHaveLength(0);
});

function diagnostic() {
  const row: components["schemas"]["RuntimePage"]["items"][number] = {
    task_id: "child",
    created_at: runtime.checked_at,
    status: "cancelling",
    model_active: false,
    severity: "notice",
    summary: "停止已受理，等待虚拟机退出。",
    execution: {
      id: "child",
      status: "CANCELLED",
      app_version: "orchmesh-v1",
      updated_at: null,
    },
    closing: [
      {
        id: "close/parent",
        status: "PENDING",
        app_version: null,
        updated_at: runtime.checked_at,
      },
    ],
    pending: { review: 1 },
    sandbox: "closing",
    operation: "unknown",
  };
  return { ...row, prompt: "private question" };
}

test("runtime diagnostics separate task settlement from DBOS cancellation and closing", async () => {
  const row = diagnostic();
  runtime = { ...runtime, total: 1, items: [row] };
  await page("运行诊断", row.summary);
  expect(screen.getByRole("status")).toHaveTextContent("核对时间");
  expect(screen.getByText("正在停止")).toBeVisible();
  expect(screen.queryByText(row.prompt)).toBeNull();
  fireEvent.click(screen.getByText(row.summary));
  for (const fact of [
    "CANCELLED",
    "close/parent",
    "orchmesh-v1",
    "PENDING",
    "核实操作 × 1",
    "退出待确认",
    "结果未知",
  ])
    expect(screen.getByText(fact)).toBeVisible();
  expect(paths("/admin/runtime")[0].searchParams.get("scope")).toBe("active");
  runtime = {
    ...runtime,
    dbos_available: false,
    items: [
      {
        ...row,
        execution: null,
        closing: [],
        severity: "unavailable",
        summary: "无法读取工作流。",
      },
    ],
  };
  fireEvent.click(screen.getByRole("button", { name: "刷新" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "DBOS 查询暂不可用",
  );
  expect(screen.getByText("查询不可用")).toBeVisible();
  expect(screen.queryByText("PENDING")).toBeNull();
  expect(screen.queryByText("未查到记录")).toBeNull();
  expect(paths("/admin/runtime")).toHaveLength(2);
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.every(([, method]) => !method || method === "GET"),
  ).toBe(true);
});

test("search checks the full task ID across all states and resets pagination", async () => {
  runtime.items = Array.from({ length: 51 }, (_, i) => ({
    ...diagnostic(),
    task_id: `task-${i}`,
  }));
  await page("运行诊断", "task-0");
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("task-50");
  const last = () => paths("/admin/runtime").at(-1)!.searchParams;
  expect(last().get("offset")).toBe("50");
  fireEvent.change(screen.getByLabelText("完整任务编号"), {
    target: { value: "  task-A  " },
  });
  expect(paths("/admin/runtime")).toHaveLength(2);
  runtime.items = [];
  fireEvent.click(screen.getByRole("button", { name: "查询" }));
  await screen.findByText("未查到此任务。");
  expect(last().get("offset")).toBe("0");
  expect(last().get("scope")).toBe("all");
  expect(last().get("task_id")).toBe("task-A");
  fireEvent.click(screen.getByRole("button", { name: "清除编号筛选" }));
  await screen.findByText("暂无任务记录。");
  expect(last().has("task_id")).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "未结束" }));
  await screen.findByText("当前没有未结束的任务。");
  expect(last().get("scope")).toBe("active");
});

test("a failed refresh hides the old diagnosis and raw errors", async () => {
  const row = diagnostic();
  runtime.items = [row];
  await page("运行诊断", row.summary);
  vi.mocked(platformRequest).mockRejectedValueOnce(new Error("private error"));
  fireEvent.click(screen.getByRole("button", { name: "刷新" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("诊断查询失败");
  expect(screen.queryByText(row.summary)).toBeNull();
  expect(screen.queryByText("private error")).toBeNull();
});

test("users retain search, role and status filters with pagination reset", async () => {
  users = Array.from({ length: 51 }, (_, index) => ({
    id: `user-${index}`,
    email: `user${index}@example.com`,
    is_active: index !== 50,
    is_superuser: index === 50,
  }));
  await page("用户", "user0@example.com");
  expect(screen.queryByRole("button", { name: "多选" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("user50@example.com");
  fireEvent.change(screen.getByRole("textbox", { name: "搜索记录" }), {
    target: { value: "user50" },
  });
  await option("全部状态", "已停用");
  await option("全部角色", "管理员");
  await screen.findByText("user50@example.com");
  const params = paths("/admin/users?").at(-1)!.searchParams;
  expect(params.get("search")).toBe("user50");
  expect(params.get("status")).toBe("inactive");
  expect(params.get("role")).toBe("admin");
  expect(params.get("offset")).toBe("0");
  fireEvent.click(screen.getByRole("button", { name: "清除筛选" }));
  await screen.findByText("user0@example.com");
  expect(screen.getByText("第 1/2 页 · 1–50 条，共 51 条")).toBeTruthy();
});

test("user menus retain only the Agent drilldown and its owner filter", async () => {
  await page("用户", "one@example.com");
  await menu("owner-one");
  expect(screen.queryByRole("menuitem", { name: "查看任务" })).toBeNull();
  fireEvent.click(screen.getByRole("menuitem", { name: "查看智能体" }));
  await screen.findByText("助手 A");
  expect(screen.queryByText("助手 C")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "多选" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "选择智能体 agent-a" }));
  fireEvent.click(
    screen.getByRole("button", { name: /用户：one@example.com/ }),
  );
  await screen.findByText("助手 C");
  expect(
    screen.getByRole("checkbox", { name: "选择智能体 agent-a" }),
  ).not.toBeChecked();
  expect(screen.queryByRole("toolbar")).toBeNull();
  expect(paths("/admin/agents?")[0].searchParams.get("owner_id")).toBe(
    "owner-one",
  );
  expect(paths("/admin/agents?").at(-1)!.searchParams.has("owner_id")).toBe(
    false,
  );
  expect(paths("/admin/tasks")).toHaveLength(0);
});

test("editing an Agent retains its search and last page", async () => {
  agents = Array.from({ length: 51 }, (_, index) =>
    agent(`agent-${index}`, `助手 ${index}`),
  );
  await page("智能体", "助手 0");
  fireEvent.change(screen.getByRole("textbox", { name: "搜索记录" }), {
    target: { value: "助手" },
  });
  await screen.findByText("助手 0");
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("助手 50");
  await menu("agent-50");
  expect(screen.queryByRole("menuitem", { name: "查看任务" })).toBeNull();
  fireEvent.click(screen.getByRole("menuitem", { name: "编辑智能体" }));
  expect(
    await screen.findByRole("dialog", { name: "智能体编辑测试" }),
  ).toHaveTextContent("正在编辑 agent-50");
  fireEvent.click(screen.getByRole("button", { name: "关闭编辑测试" }));
  expect(screen.getByRole("textbox", { name: "搜索记录" })).toHaveValue("助手");
  expect(screen.getByText("助手 50")).toBeTruthy();
  expect(screen.getByText("第 2/2 页 · 51–51 条，共 51 条")).toBeTruthy();
});

test("Agent multiselect is explicit and exiting its mode clears selection", async () => {
  await page();
  expect(screen.queryByRole("checkbox")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "多选" }));
  fireEvent.click(
    screen.getByRole("checkbox", { name: "选择本页可删除的智能体" }),
  );
  expect(screen.getByRole("button", { name: "批量删除（3）" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "取消多选" }));
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(screen.queryByRole("toolbar")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "多选" }));
  expect(
    screen.getByRole("checkbox", { name: "选择本页可删除的智能体" }),
  ).not.toBeChecked();
  expect(removeAgents).not.toHaveBeenCalled();
});

test("bulk Agent deletion preserves selection on cancel and failure then refreshes both lists on retry", async () => {
  agents = [agent("agent-a", "助手 A"), agent("agent-b", "助手 B")];
  removeAgents.mockRejectedValueOnce(new Error("暂时无法删除，请重试。"));
  const query = await page();
  query.setQueryData(["agents", "mine"], agents);
  fireEvent.click(screen.getByRole("button", { name: "多选" }));
  fireEvent.click(
    screen.getByRole("checkbox", { name: "选择本页可删除的智能体" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "批量删除（2）" }));
  expect(
    screen.getByRole("heading", { name: "删除选中的 2 个智能体？" }),
  ).toBeTruthy();
  expect(screen.getByText(/已有对话和任务记录会保留/)).toBeTruthy();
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
  expect(
    screen.getByRole("checkbox", { name: "选择智能体 agent-a", hidden: true }),
  ).toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(removeAgents).toHaveBeenLastCalledWith({
    expected_revisions: { "agent-a": 1, "agent-b": 1 },
  });
  expect(removeAgents).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole("toolbar")).toBeNull();
  expect(screen.getByText("没有符合条件的记录。")).toBeTruthy();
  expect(query.getQueryData(["admin", "overview"])).toMatchObject({
    counts: { agents: 0 },
  });
  expect(query.getQueryState(["agents", "mine"])?.isInvalidated).toBe(true);
});

test("a refresh never substitutes a newer revision in an open confirmation", async () => {
  const query = await page();
  fireEvent.click(screen.getByRole("button", { name: "多选" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "选择智能体 agent-a" }));
  fireEvent.click(screen.getByRole("button", { name: "批量删除（1）" }));
  removeAgents.mockRejectedValueOnce(new Error("智能体已更新，请重新选择。"));
  agents[0] = { ...agents[0], revision: 3, name: "新版 A" };
  await act(async () => {
    await query.invalidateQueries({ queryKey: ["admin", "agents"] });
  });
  expect(screen.getByText(/修订 1/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("智能体已更新");
  expect(removeAgents).toHaveBeenCalledWith({
    expected_revisions: { "agent-a": 1 },
  });
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  await screen.findByText("新版 A");
  expect(
    screen.getByRole("checkbox", { name: "选择智能体 agent-a" }),
  ).not.toBeChecked();
  expect(screen.queryByRole("toolbar")).toBeNull();
});

test("Agent filters clear hidden selection and archived rows remain ineligible", async () => {
  agents.push({
    ...agent("archived", "已删除助手"),
    status: "已删除",
    can_delete: false,
  });
  await page();
  fireEvent.click(screen.getByRole("button", { name: "多选" }));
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
  await option("全部状态", "已删除");
  await screen.findByText("已删除助手");
  expect(
    screen.getByRole("checkbox", { name: "选择智能体 archived" }),
  ).toBeDisabled();
  expect(
    screen.getByRole("checkbox", { name: "选择本页可删除的智能体" }),
  ).toBeDisabled();
  expect(screen.queryByRole("button", { name: "已删除助手" })).toBeNull();
  expect(
    screen.queryByRole("button", { name: "记录 archived 的操作" }),
  ).toBeNull();
  expect(removeAgents).not.toHaveBeenCalled();
});

test("single Agent deletion on the final page clamps to an existing page", async () => {
  agents = Array.from({ length: 51 }, (_, index) =>
    agent(`agent-${index}`, `助手 ${index}`),
  );
  await page("智能体", "助手 0");
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("助手 50");
  await menu("agent-50");
  fireEvent.click(screen.getByRole("menuitem", { name: "删除智能体" }));
  expect(screen.getByRole("heading", { name: "删除此智能体？" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  await screen.findByText("助手 0");
  expect(removeAgents).toHaveBeenCalledWith({
    expected_revisions: { "agent-50": 1 },
  });
  expect(screen.getByText("第 1/1 页 · 1–50 条，共 50 条")).toBeTruthy();
  expect(screen.getByRole("button", { name: "上一页" })).toBeDisabled();
});

test("paging away and back cannot resurrect a hidden Agent selection", async () => {
  agents = Array.from({ length: 51 }, (_, index) =>
    agent(`agent-${index}`, `助手 ${index}`),
  );
  await page("智能体", "助手 0");
  fireEvent.click(screen.getByRole("button", { name: "多选" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "选择智能体 agent-0" }));
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("助手 50");
  expect(screen.queryByRole("toolbar")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "上一页" }));
  await screen.findByText("助手 0");
  expect(
    screen.getByRole("checkbox", { name: "选择智能体 agent-0" }),
  ).not.toBeChecked();
  expect(removeAgents).not.toHaveBeenCalled();
});
