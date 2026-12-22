// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ContextLibrary } from "./ContextLibrary";
import "@testing-library/jest-dom/vitest";
import { platformRequest } from "@/lib/platform";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});
function setup() {
  vi.mocked(platformRequest).mockImplementation(async (path, method) => {
    if (method === "DELETE") throw new Error("删除失败，请重试");
    if (path === "/memory-settings") return { enabled: true };
    if (path === "/context/knowledge")
      return [
        {
          id: "one",
          title: "参考资料",
          content: "正文",
          enabled: true,
          agent_id: null,
        },
      ];
    return [];
  });
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <ContextLibrary />
    </QueryClientProvider>,
  );
}
test("delete requires confirmation, cancel preserves data, failure stays in dialog", async () => {
  setup();
  fireEvent.click(await screen.findByRole("button", { name: "删除" }));
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([, method]) => method === "DELETE"),
  ).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "删除" }));
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  await waitFor(() =>
    expect(screen.getByRole("dialog").textContent).toContain(
      "删除失败，请重试",
    ),
  );
  expect(platformRequest).toHaveBeenCalledWith(
    "/context/knowledge/one",
    "DELETE",
  );
});
test("creation is on demand and submits through the existing context API", async () => {
  setup();
  expect(screen.queryByLabelText("内容")).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: "添加资料" }));
  fireEvent.change(screen.getByLabelText("标题"), {
    target: { value: "新资料" },
  });
  fireEvent.change(screen.getByLabelText("内容"), {
    target: { value: "新正文" },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(platformRequest).toHaveBeenCalledWith("/context/knowledge", "POST", {
    title: "新资料",
    content: "新正文",
  });
});

test("the toolbar opens the file input and imports its content through the existing API", async () => {
  setup();
  const input = screen.getByLabelText("导入文件（.txt / .md）");
  const chooseFile = vi.spyOn(input, "click");
  fireEvent.click(screen.getByRole("button", { name: "导入文件" }));
  expect(chooseFile).toHaveBeenCalledOnce();
  const file = new File(["只能查询公开资料"], "业务规则.md", {
    type: "text/markdown",
  });
  Object.defineProperty(file, "text", {
    value: async () => "只能查询公开资料",
  });
  fireEvent.change(input, { target: { files: [file] } });
  await waitFor(() =>
    expect(platformRequest).toHaveBeenCalledWith("/context/knowledge", "POST", {
      title: "业务规则.md",
      content: "只能查询公开资料",
    }),
  );
});

test("memory switch preserves the saved state on failure and updates after retry", async () => {
  let enabled = true;
  let fail = true;
  setup();
  vi.mocked(platformRequest).mockImplementation(async (path, method, body) => {
    if (path === "/memory-settings") {
      if (method === "PUT") {
        expect(body).toEqual({ enabled: false });
        if (fail) throw new Error("设置失败，请重试");
        enabled = false;
      }
      return { enabled };
    }
    return [];
  });
  fireEvent.mouseDown(screen.getByRole("tab", { name: "个人记忆" }), {
    button: 0,
    ctrlKey: false,
  });
  const toggle = await screen.findByRole("switch", { name: "使用个人记忆" });
  await waitFor(() => expect(toggle).toBeEnabled());
  expect(toggle).toBeChecked();
  fireEvent.click(toggle);
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "设置失败，请重试",
  );
  expect(toggle).toBeChecked();
  fail = false;
  fireEvent.click(toggle);
  await waitFor(() => expect(toggle).not.toBeChecked());
  expect(screen.queryByRole("alert")).toBeNull();
});

test("memory editor displays the per-entry budget and where preferences apply", async () => {
  setup();
  fireEvent.mouseDown(screen.getByRole("tab", { name: "个人记忆" }), {
    button: 0,
    ctrlKey: false,
  });
  expect(await screen.findByText(/试运行和委派任务/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "添加记忆" }));
  const field = screen.getByLabelText("内容");
  expect(field).toHaveAttribute("maxlength", "1024");
  fireEvent.change(field, { target: { value: "简体中文" } });
  expect(screen.getByText("4 / 1024")).toBeVisible();
});
