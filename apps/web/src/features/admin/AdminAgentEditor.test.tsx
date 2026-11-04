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
import { AdminAgentEditor } from "./AdminAgentEditor";
import { LeaveConfirmation } from "@/components/LeaveConfirmation";
import { platformRequest } from "@/lib/platform";
import { useLeaveConfirmation } from "@/lib/unsavedChanges";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
vi.mock("@/features/skills/catalog", () => ({
  useSkills: () => ({ data: [], error: null }),
}));
const save = vi.fn();
const agent = {
  id: "sample",
  name: "业务助手",
  description: "说明",
  published_version: "published",
  has_unpublished_changes: false,
  draft_error: null,
  draft: {
    name: "业务助手",
    description: "说明",
    instructions: "处理业务",
    tools: [],
    skills: [],
    knowledge_ids: [],
  },
};
beforeEach(() => {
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
async function page() {
  vi.mocked(platformRequest).mockImplementation(async (path, method, body) => {
    if (method === "PUT") return save(body);
    if (path.endsWith("/knowledge")) return [];
    return agent;
  });
  const onClose = vi.fn();
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={query}>
      <AdminAgentEditor id="sample" presentation="sheet" onClose={onClose} />
      <LeaveConfirmation />
    </QueryClientProvider>,
  );
  await screen.findByRole("textbox", { name: "名称" });
  return { onClose, query };
}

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
