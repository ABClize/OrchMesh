// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { McpLibrary } from "./McpLibrary";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});
test.each(["streamable-http", "sse"] as const)(
  "adding %s keeps fields visible and auto-enables the connection",
  async (transport) => {
    let saved = false;
    vi.mocked(platformRequest).mockImplementation(
      async (_path, method, body) => {
        if (method === "POST") {
          expect(body).toEqual({
            url: "https://example.com/mcp",
            transport,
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
                enabled: true,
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
    expect(screen.getByText("已启用")).toBeVisible();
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
    clear_credentials: false,
  });
});
