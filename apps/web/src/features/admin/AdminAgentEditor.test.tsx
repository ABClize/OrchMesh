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
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AdminAgentEditor } from "./AdminAgentEditor";
import { LeaveConfirmation } from "@/components/LeaveConfirmation";
import { platformRequest } from "@/lib/platform";
import { useLeaveConfirmation } from "@/lib/unsavedChanges";
import type { Agent, AgentMcpChoice } from "@/features/platform/catalog";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
vi.mock("@/features/skills/catalog", () => ({
  useSkills: () => ({ data: [], error: null }),
}));
const save = vi.fn();
let mcps: AgentMcpChoice[] = [];
const agent = {
  id: "sample",
  name: "业务助手",
  description: "说明",
  published_version: "published",
  has_unpublished_changes: false,
  draft_error: null,
  revision: 4,
  candidate_version: "candidate-1",
  draft: {
    name: "业务助手",
    description: "说明",
    instructions: "处理业务",
    tools: [],
    skills: [],
    knowledge_ids: [],
    mcps: [],
  },
};
beforeEach(() => {
  mcps = [];
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});
afterEach(() => {
  cleanup();
  useLeaveConfirmation.setState({ pending: null });
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});
async function page(initialAgent: Agent = agent, cachedAgent?: Agent) {
  vi.mocked(platformRequest).mockImplementation(async (path, method, body) => {
    if (method === "PUT") return save(body);
    if (path.endsWith("/knowledge")) return [];
    if (path.endsWith("/mcp")) return mcps;
    return initialAgent;
  });
  const onClose = vi.fn();
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  if (cachedAgent)
    query.setQueryData(["agents", "edit", "sample"], cachedAgent);
  render(
    <QueryClientProvider client={query}>
      <AdminAgentEditor id="sample" presentation="sheet" onClose={onClose} />
      <LeaveConfirmation />
    </QueryClientProvider>,
  );
  await screen.findByRole("textbox", { name: "名称" });
  return { onClose, query };
}

test.each([false, true])(
  "task reuse is independent of tool grants and saves the explicit selection (initial %s)",
  async (enabled) => {
    const { query, onClose } = await page(
      enabled
        ? { ...agent, draft: { ...agent.draft, shareable: true } }
        : agent,
    );
    const control = screen.getByRole("checkbox", {
      name: "允许其他助手复用本助手的任务",
    });
    expect(control).toHaveAttribute("aria-checked", String(enabled));
    expect(control).toHaveAccessibleDescription(
      /share_as.*全部交付物.*后续回答默认只交给原委派方/,
    );
    fireEvent.click(control);
    const saveButton = screen.getByRole("button", { name: "保存草稿" });
    await waitFor(() => expect(saveButton).toBeEnabled());
    fireEvent.submit(saveButton.closest("form")!);
    await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
    expect(save).toHaveBeenCalledWith({
      ...agent.draft,
      expected_revision: 4,
      shareable: !enabled,
    });
    query.clear();
  },
);

test("omitting tools grants nothing in the editor or saved draft", async () => {
  const { query } = await page({
    ...agent,
    draft: { ...agent.draft, tools: undefined },
  });
  fireEvent.mouseDown(screen.getByRole("tab", { name: "工具" }), {
    button: 0,
    ctrlKey: false,
  });
  for (const name of ["代码执行", "访问网页", "调用其他智能体"])
    expect(screen.getByRole("checkbox", { name })).not.toBeChecked();
  const submit = screen.getByRole("button", { name: "保存草稿" });
  await waitFor(() => expect(submit).toBeEnabled());
  fireEvent.submit(submit.closest("form")!);
  await waitFor(() =>
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ tools: [] })),
  );
  query.clear();
});

test("reverting optional task sharing does not create unsaved changes", async () => {
  const { onClose, query } = await page({
    ...agent,
    draft: { ...agent.draft, tools: ["execution"] },
  });
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "保存草稿" })).toBeEnabled(),
  );
  expect(screen.queryByRole("status")).toBeNull();
  const control = screen.getByRole("checkbox", {
    name: "允许其他助手复用本助手的任务",
  });
  fireEvent.click(control);
  fireEvent.click(control);
  fireEvent.click(screen.getByRole("button", { name: "关闭编辑" }));
  expect(onClose).toHaveBeenCalledOnce();
  expect(screen.queryByRole("heading", { name: "有未保存的修改" })).toBeNull();
  query.clear();
});

test("opening cached agent data stays clean when the current draft arrives", async () => {
  const currentAgent = {
    ...agent,
    draft: {
      ...agent.draft,
      description: "最新说明",
      instructions: "最新指令",
      tools: ["execution"],
      skills: [{ id: "current-skill", revision: "current-revision" }],
      mcps: [{ id: "current-mcp" }],
      knowledge_ids: ["current-knowledge"],
    },
  };
  const { onClose, query } = await page(currentAgent, {
    ...agent,
    draft: { ...agent.draft, tools: ["web"] },
  });
  await waitFor(() =>
    expect(query.getQueryData(["agents", "edit", "sample"])).toEqual(
      currentAgent,
    ),
  );
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.getByRole("textbox", { name: "简介" })).toHaveValue("最新说明");
  for (const [tab, item] of [
    ["工具", "代码执行"],
    ["MCP", "移除 current-mcp"],
    ["技能", "移除 current-skill"],
    ["知识库", "移除 current-knowledge"],
  ]) {
    fireEvent.mouseDown(screen.getByRole("tab", { name: tab }), {
      button: 0,
      ctrlKey: false,
    });
    if (tab === "工具") {
      expect(screen.getByRole("checkbox", { name: item })).toBeChecked();
      expect(
        screen.getByRole("checkbox", { name: "访问网页" }),
      ).not.toBeChecked();
    } else {
      expect(screen.getByRole("button", { name: item })).toBeVisible();
    }
  }
  fireEvent.click(screen.getByRole("button", { name: "关闭编辑" }));
  expect(onClose).toHaveBeenCalledOnce();
  expect(save).not.toHaveBeenCalled();
  query.clear();
});

test("background refresh preserves real edits and reverting uses the latest draft", async () => {
  const { onClose, query } = await page();
  fireEvent.change(screen.getByRole("textbox", { name: "名称" }), {
    target: { value: "正在编辑的名称" },
  });
  act(() => {
    query.setQueryData(["agents", "edit", "sample"], {
      ...agent,
      draft: {
        ...agent.draft,
        name: "后台更新的名称",
        description: "后台更新的说明",
        tools: ["execution"],
      },
    });
  });
  expect(screen.getByRole("textbox", { name: "名称" })).toHaveValue(
    "正在编辑的名称",
  );
  expect(screen.getByRole("textbox", { name: "简介" })).toHaveValue("说明");
  fireEvent.click(screen.getByRole("button", { name: "关闭编辑" }));
  expect(
    await screen.findByRole("heading", { name: "有未保存的修改" }),
  ).toBeVisible();
  expect(onClose).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByRole("textbox", { name: "名称" })).toHaveValue(
    "正在编辑的名称",
  );
  fireEvent.change(screen.getByRole("textbox", { name: "名称" }), {
    target: { value: agent.draft.name },
  });
  await waitFor(() =>
    expect(screen.getByRole("textbox", { name: "名称" })).toHaveValue(
      "后台更新的名称",
    ),
  );
  expect(screen.queryByRole("status")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "关闭编辑" }));
  expect(onClose).toHaveBeenCalledOnce();
  expect(save).not.toHaveBeenCalled();
  query.clear();
});

test("cancel closes without saving and dirty close requires an explicit decision", async () => {
  const { onClose, query } = await page();
  expect(screen.queryByRole("button", { name: "删除智能体" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(onClose).toHaveBeenCalledOnce();
  expect(save).not.toHaveBeenCalled();
  onClose.mockClear();
  fireEvent.change(screen.getByRole("textbox", { name: "名称" }), {
    target: { value: "未保存的修改" },
  });
  fireEvent.click(screen.getByRole("button", { name: "关闭编辑" }));
  expect(
    await screen.findByRole("heading", { name: "有未保存的修改" }),
  ).toBeTruthy();
  expect(onClose).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByRole("textbox", { name: "名称" })).toHaveValue(
    "未保存的修改",
  );
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "放弃修改并离开" }),
  );
  expect(onClose).toHaveBeenCalledOnce();
  query.clear();
});

test("failed save keeps values and retry saves only the draft before closing", async () => {
  save
    .mockRejectedValueOnce(new Error("保存失败，请重试"))
    .mockResolvedValueOnce(agent);
  const { onClose, query } = await page();
  const button = screen.getByRole("button", { name: "保存草稿" });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.change(screen.getByRole("textbox", { name: "简介" }), {
    target: { value: "新的说明" },
  });
  fireEvent.mouseDown(screen.getByRole("tab", { name: "工具" }), {
    button: 0,
    ctrlKey: false,
  });
  fireEvent.click(screen.getByRole("checkbox", { name: "代码执行" }));
  fireEvent.mouseDown(screen.getByRole("tab", { name: "基本信息" }), {
    button: 0,
    ctrlKey: false,
  });
  fireEvent.submit(button.closest("form")!);
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "保存失败，请重试",
  );
  expect(onClose).not.toHaveBeenCalled();
  expect(screen.getByRole("textbox", { name: "简介" })).toHaveValue("新的说明");
  fireEvent.submit(button.closest("form")!);
  await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
  expect(save).toHaveBeenLastCalledWith({
    ...agent.draft,
    expected_revision: 4,
    description: "新的说明",
    tools: ["execution"],
  });
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([path]) => path.includes("/publish")),
  ).toBe(false);
  query.clear();
});

test("page navigation remains available while loading and after a read failure", async () => {
  let fail!: (error: Error) => void;
  vi.mocked(platformRequest).mockImplementation(
    () =>
      new Promise((_resolve, reject) => {
        fail = reject;
      }),
  );
  const onClose = vi.fn();
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={query}>
      <AdminAgentEditor
        id="sample"
        backLabel="返回技能详情"
        onClose={onClose}
      />
    </QueryClientProvider>,
  );
  expect(screen.getByRole("button", { name: "返回技能详情" })).toBeEnabled();
  fail(new Error("读取失败"));
  expect(await screen.findByRole("alert")).toHaveTextContent("读取失败");
  fireEvent.click(screen.getByRole("button", { name: "返回技能详情" }));
  expect(onClose).toHaveBeenCalledOnce();
  query.clear();
});

test("agent editors select MCP connections and explain that callers share them", async () => {
  mcps = [
    {
      id: "research",
      name: "research-mcp",
      orchmesh_enabled: true,
      tools: [{ name: "search", description: "Search research sources" }],
    },
    {
      id: "child-only",
      name: "child-only-mcp",
      orchmesh_enabled: false,
      tools: [{ name: "lookup", description: "Look up reports" }],
    },
    {
      id: "untested",
      name: "未检测",
      orchmesh_enabled: true,
      tools: [],
    },
  ];
  save.mockResolvedValue(agent);
  const { onClose, query } = await page();
  fireEvent.mouseDown(screen.getByRole("tab", { name: "MCP" }), {
    button: 0,
    ctrlKey: false,
  });
  expect(screen.getByText(/其他使用者需单独授权自己的连接/)).toBeVisible();
  fireEvent.click(await screen.findByRole("button", { name: "添加MCP" }));
  expect(screen.queryByRole("button", { name: "添加 未检测" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "添加 research-mcp" }));
  fireEvent.click(screen.getByRole("button", { name: "添加 child-only-mcp" }));
  expect(
    screen.getByRole("button", { name: "移除 research-mcp" }),
  ).toBeVisible();
  fireEvent.submit(
    screen.getByRole("button", { name: "保存草稿" }).closest("form")!,
  );
  await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
  expect(save).toHaveBeenCalledWith({
    ...agent.draft,
    expected_revision: 4,
    mcps: [{ id: "research" }, { id: "child-only" }],
  });
  expect(screen.queryByText(/Bearer/)).toBeNull();
  query.clear();
});

test("a background refresh cannot substitute the expected revision for a dirty form", async () => {
  const { query } = await page();
  fireEvent.change(screen.getByRole("textbox", { name: "名称" }), {
    target: { value: "编辑中" },
  });
  act(() => {
    query.setQueryData(["agents", "edit", "sample"], { ...agent, revision: 5 });
  });
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "保存草稿" })).toBeEnabled(),
  );
  fireEvent.submit(
    screen.getByRole("button", { name: "保存草稿" }).closest("form")!,
  );
  await waitFor(() =>
    expect(save).toHaveBeenCalledWith(
      expect.objectContaining({ name: "编辑中", expected_revision: 4 }),
    ),
  );
  query.clear();
});
