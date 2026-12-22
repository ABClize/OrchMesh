// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { McpLibrary } from "./McpLibrary";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});
test.each(["streamable-http", "sse"] as const)(
  "adding %s keeps fields visible and leaves OrchMesh enablement off",
  async (transport) => {
    let saved = false;
    vi.mocked(platformRequest).mockImplementation(
      async (_path, method, body) => {
        if (method === "POST") {
          expect(body).toEqual({
            url: "https://example.com/mcp",
            transport,
            tool_loading: "eager",
            clear_credentials: false,
          });
          saved = true;
          return {};
        }
        return saved
          ? [
              {
                id: "connection",
                name: "example-com",
                url: "https://example.com/mcp",
                transport,
                enabled: false,
                has_credentials: false,
                probe: null,
              },
            ]
          : [];
      },
    );
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <McpLibrary />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "添加 MCP" }));
    expect(screen.getByLabelText("服务地址")).toBeVisible();
    expect(screen.getByLabelText("名称（可选）")).toBeVisible();
    expect(screen.getByLabelText("访问令牌（可选）")).toBeVisible();
    expect(screen.getByLabelText("自定义请求头（可选，JSON）")).toBeVisible();
    expect(
      screen.getByRole("radio", { name: "Streamable HTTP" }),
    ).toBeVisible();
    expect(screen.getByRole("radio", { name: "SSE" })).toBeVisible();
    if (transport === "sse")
      fireEvent.click(screen.getByRole("radio", { name: "SSE" }));
    expect(
      screen.queryByRole("button", { name: /提交审核|发布|保存草稿/ }),
    ).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("服务地址"), {
      target: { value: "https://example.com/mcp" },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    expect(await screen.findByText("example-com")).toBeVisible();
    expect(
      screen.getByRole("switch", { name: "在 OrchMesh 中启用 example-com" }),
    ).not.toBeChecked();
    expect(screen.queryByText(/未检测|草稿|版本/)).not.toBeInTheDocument();
  },
);

test("editing keeps SSE and saved credentials while malformed headers stay in the form", async () => {
  vi.mocked(platformRequest).mockResolvedValue([
    {
      id: "sse-connection",
      name: "existing",
      url: "https://example.com/sse",
      transport: "sse",
      enabled: true,
      has_credentials: true,
      probe: null,
    },
  ]);
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <McpLibrary />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "编辑" }));
  expect(screen.getByRole("radio", { name: "SSE" })).toBeChecked();
  expect(screen.getByLabelText("访问令牌（可选）")).toHaveValue("");
  expect(screen.getByText("鉴权信息已保存，留空保持原样。")).toBeVisible();
  const url = screen.getByLabelText("服务地址");
  fireEvent.change(url, { target: { value: "https://other.example/sse" } });
  expect(screen.getByText(/新地址不会沿用/)).toBeVisible();
  expect(screen.queryByText(/留空保持原样/)).toBeNull();
  fireEvent.change(url, { target: { value: "https://example.com/sse" } });
  const headers = screen.getByLabelText("自定义请求头（可选，JSON）");
  fireEvent.change(headers, { target: { value: '["invalid"]' } });
  fireEvent.click(screen.getByRole("button", { name: "保存" }));
  expect(
    await screen.findByText("请求头须为 JSON 对象，且每个值都是字符串"),
  ).toBeVisible();
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([, method]) => method === "PUT"),
  ).toBe(false);
  fireEvent.change(headers, { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "保存" }));
  await screen.findByRole("button", { name: "编辑" });
  expect(platformRequest).toHaveBeenCalledWith("/mcp/sse-connection", "PUT", {
    name: "existing",
    url: "https://example.com/sse",
    transport: "sse",
    tool_loading: "eager",
    clear_credentials: false,
  });
});

const connection = {
  id: "connection",
  name: "example-com",
  url: "https://example.com/mcp",
  transport: "streamable-http",
  enabled: false,
  has_credentials: false,
  probe: null,
};
function library() {
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <McpLibrary />
    </QueryClientProvider>,
  );
}

test("MCP name rules are visible and the browser pattern rejects unsupported characters", async () => {
  vi.mocked(platformRequest).mockResolvedValue([]);
  library();
  fireEvent.click(screen.getByRole("button", { name: "添加 MCP" }));
  const name = screen.getByRole<HTMLInputElement>("textbox", {
    name: "名称（可选）",
  });
  const pattern = new RegExp(`^(?:${name.pattern})$`, "v");
  for (const value of [
    "Amap",
    "高德",
    "amap tools",
    "amap_tools",
    "1amap",
    "a".repeat(33),
  ])
    expect(pattern.test(value)).toBe(false);
  for (const value of ["amap", "amap-tools", "tools-2"])
    expect(pattern.test(value)).toBe(true);
  expect(name).toHaveAccessibleDescription(
    /不能使用汉字、大写字母、空格、下划线/,
  );
  fireEvent.change(name, { target: { value: "Amap" } });
  fireEvent.invalid(name);
  expect(name.validationMessage).toContain("小写英文字母");
  fireEvent.change(name, { target: { value: "amap" } });
  expect(name.validity.valid).toBe(true);
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([, method]) => method === "POST"),
  ).toBe(false);
});

test.each([false, true])(
  "card switch updates enabled=%s directly and blocks duplicate changes while saving",
  async (initial) => {
    let enabled = initial;
    let finish = () => {};
    vi.mocked(platformRequest).mockImplementation(
      async (path, method, body) => {
        if (method === "PUT") {
          expect(path).toBe("/mcp/connection/state");
          expect(body).toEqual({ id: "connection", enabled: !initial });
          return new Promise((resolve) => {
            finish = () => {
              enabled = !initial;
              resolve({});
            };
          });
        }
        return [{ ...connection, enabled }];
      },
    );
    library();
    const toggle = await screen.findByRole("switch", {
      name: "在 OrchMesh 中启用 example-com",
    });
    expect(toggle).toHaveAttribute("aria-checked", String(initial));
    fireEvent.click(toggle);
    expect(toggle).toBeDisabled();
    expect(
      screen.queryByRole("button", { name: /更多操作/ }),
    ).not.toBeInTheDocument();
    await act(async () => finish());
    await waitFor(() =>
      expect(toggle).toHaveAttribute("aria-checked", String(!initial)),
    );
    expect(toggle).not.toBeDisabled();
  },
);

test("failed switch updates retain the actual state and allow retry", async () => {
  vi.mocked(platformRequest).mockImplementation(async (_path, method) => {
    if (method === "PUT") throw new Error("连接状态更新失败");
    return [connection];
  });
  library();
  const toggle = await screen.findByRole("switch", {
    name: "在 OrchMesh 中启用 example-com",
  });
  fireEvent.click(toggle);
  expect(await screen.findByText("连接状态更新失败")).toBeVisible();
  expect(toggle).not.toBeChecked();
  expect(toggle).not.toBeDisabled();
});

test.each([true, false])(
  "deleting a connection only requests emergency stop when selected (%s)",
  async (emergency) => {
    let deleted = false;
    vi.mocked(platformRequest).mockImplementation(async (_, method) => {
      if (method !== "DELETE") return deleted ? [] : [connection];
      deleted = true;
      return { stopping: emergency ? 3 : 0 };
    });
    library();
    fireEvent.click(await screen.findByRole("button", { name: "删除连接" }));
    const option = screen.getByRole("checkbox", { name: /紧急撤权/ });
    expect(option).not.toBeChecked();
    expect(option).toHaveAccessibleDescription(/你本人.*整组.*无法追回/);
    if (emergency) fireEvent.click(option);
    expect(deleted).toBe(false);
    fireEvent.click(
      screen.getByRole("button", {
        name: emergency ? "删除连接并停止任务" : "删除连接",
      }),
    );
    await screen.findByText("还没有 MCP 连接");
    expect(platformRequest).toHaveBeenCalledWith(
      emergency ? "/mcp/connection?emergency=true" : "/mcp/connection",
      "DELETE",
    );
    if (emergency)
      expect(screen.getByText(/已请求停止 3 组任务/)).toBeVisible();
  },
);

test("visible delete action still requires confirmation and cancel preserves the connection", async () => {
  vi.mocked(platformRequest).mockResolvedValue([connection]);
  library();
  fireEvent.click(await screen.findByRole("button", { name: "删除连接" }));
  expect(
    screen.getByRole("alertdialog", { name: "删除 MCP 连接？" }),
  ).toBeVisible();
  fireEvent.click(screen.getByRole("checkbox", { name: /紧急撤权/ }));
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([, method]) => method === "DELETE"),
  ).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(screen.getByText("example-com")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "删除连接" }));
  expect(screen.getByRole("checkbox", { name: /紧急撤权/ })).not.toBeChecked();
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([, method]) => method === "DELETE"),
  ).toBe(false);
});

test("a failed emergency deletion keeps the dialog open and a retry reports zero new stops", async () => {
  let attempts = 0;
  vi.mocked(platformRequest).mockImplementation(async (_, method) => {
    if (method !== "DELETE") return attempts < 2 ? [connection] : [];
    if (++attempts === 1) throw new Error("连接删除失败");
    return { stopping: 0 };
  });
  library();
  fireEvent.click(await screen.findByRole("button", { name: "删除连接" }));
  fireEvent.click(screen.getByRole("checkbox", { name: /紧急撤权/ }));
  const confirm = screen.getByRole("button", { name: "删除连接并停止任务" });
  fireEvent.click(confirm);
  expect(await screen.findByText("连接删除失败")).toBeVisible();
  expect(screen.getByRole("alertdialog")).toContainElement(confirm);
  expect(confirm).toBeEnabled();
  fireEvent.click(confirm);
  expect(await screen.findByText("本次没有新增停止请求。")).toBeVisible();
  expect(screen.queryByText("连接删除失败")).toBeNull();
  expect(attempts).toBe(2);
});

test("on-demand discovery lists real tools and HTTP mode survives editing", async () => {
  vi.mocked(platformRequest).mockResolvedValue([
    {
      ...connection,
      tool_loading: "on-demand",
      probe: {
        ok: true,
        tools: [{ name: "mcp__example-com__lookup", description: "查询库存" }],
      },
    },
  ]);
  library();
  expect(await screen.findByText("按需加载")).toBeVisible();
  fireEvent.click(screen.getByText("查看工具"));
  expect(screen.getByText("mcp__example-com__lookup")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "编辑" }));
  expect(screen.getByRole("radio", { name: "按需加载" })).toBeChecked();
  fireEvent.click(screen.getByRole("radio", { name: "SSE" }));
  expect(screen.getByRole("radio", { name: "按需加载" })).toBeChecked();
  expect(screen.getByText(/增加一次模型调用/)).toBeVisible();
  fireEvent.click(screen.getByRole("radio", { name: "Streamable HTTP" }));
  expect(screen.getByRole("radio", { name: "按需加载" })).toBeChecked();
  fireEvent.click(screen.getByRole("radio", { name: "全部加载" }));
  fireEvent.click(screen.getByRole("button", { name: "保存" }));
  await waitFor(() =>
    expect(platformRequest).toHaveBeenCalledWith(
      "/mcp/connection",
      "PUT",
      expect.objectContaining({ tool_loading: "eager" }),
    ),
  );
});

test("SSE can defer namespaced load_tools without a loader collision", async () => {
  vi.mocked(platformRequest).mockResolvedValue([
    {
      ...connection,
      tool_loading: "on-demand",
      transport: "sse",
      probe: {
        ok: true,
        tools: [
          { name: "mcp__example-com__load_tools", description: "原有工具" },
        ],
      },
    },
  ]);
  library();
  expect(await screen.findByText("按需加载")).toBeVisible();
  expect(screen.queryByText(/与加载器同名/)).toBeNull();
  fireEvent.click(screen.getByText("查看工具"));
  expect(screen.getByText("mcp__example-com__load_tools")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "编辑" }));
  fireEvent.click(screen.getByRole("button", { name: "保存" }));
  await waitFor(() =>
    expect(platformRequest).toHaveBeenCalledWith(
      "/mcp/connection",
      "PUT",
      expect.objectContaining({ transport: "sse", tool_loading: "on-demand" }),
    ),
  );
});

test("an on-demand connection needs an initial catalog before use", async () => {
  vi.mocked(platformRequest).mockResolvedValue([
    { ...connection, tool_loading: "on-demand", probe: null },
  ]);
  library();
  expect(await screen.findByText(/生成工具目录/)).toBeVisible();
  expect(screen.getByRole("button", { name: "测试连接" })).toBeEnabled();
});
