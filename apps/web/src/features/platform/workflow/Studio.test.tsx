// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import Studio from "./Studio";
import { createNode } from "./nodes";
import { Drafts } from "./Drafts";
import { template } from "./templates";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
vi.mock("./Canvas", () => ({ Canvas: () => <div>画布</div> }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});
test("create an editable template and save its new name before leaving", async () => {
  const draft = {
    graph: template("quote"),
    id: "flow",
    revision: 1,
    candidate_id: "initial",
    current_version: null,
  };
  const request = vi.mocked(platformRequest);
  request.mockImplementation(async (path, method, body) => {
    if (path === "/workflows/drafts" && method === "POST") return draft;
    if (path === "/workflows/drafts/flow" && method === "PUT")
      return { ...draft, ...(body as object), revision: 2 };
    return [];
  });
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <Drafts ownerId="mine" agents={[]} flows={[]} />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "模板库" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "使用报价核算模板" }),
  );
  fireEvent.click(
    await screen.findByRole(
      "button",
      { name: "编辑工作流信息" },
      { timeout: 4000 },
    ),
  );
  fireEvent.change(screen.getByLabelText("名称"), {
    target: { value: "新订单" },
  });
  fireEvent.click(screen.getByRole("button", { name: "应用" }));
  fireEvent.click(screen.getByRole("button", { name: "返回工作流库" }));
  await waitFor(() =>
    expect(request).toHaveBeenCalledWith(
      "/workflows/drafts/flow",
      "PUT",
      expect.objectContaining({
        revision: 1,
        graph: expect.objectContaining({ name: "新订单" }),
      }),
    ),
  );
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: "返回工作流库" }),
    ).not.toBeInTheDocument(),
  );
});

test("restoring the last archived draft returns to the editable list", async () => {
  let archived = true;
  vi.mocked(platformRequest).mockImplementation(async (path) => {
    if (path === "/workflows/drafts")
      return [
        {
          id: "one",
          name: "复核工作流",
          description: "",
          archived,
          revision: 1,
          updated_at: "2026-12-01",
        },
      ];
    if (path.endsWith("/archive")) archived = false;
    return {};
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Drafts ownerId="mine" agents={[]} flows={[]} />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "已归档" }));
  fireEvent.click(screen.getByRole("button", { name: "恢复复核工作流" }));
  expect(await screen.findByRole("button", { name: "编辑" })).toBeVisible();
});

test("selecting a receipt field drafts one step and tests it without invoking the upstream MCP", async () => {
  const graph = template("empty");
  const node = createNode("mcp", 0, 0, []);
  node.tool = {
    key: "b".repeat(64),
    name: "receipt",
    connection: "east",
    parameters: {},
    required: [],
  };
  graph.nodes.push(node);
  const draft = {
    id: "flow",
    candidate_id: "first",
    graph,
    revision: 1,
    name: graph.name,
    description: "",
    updated_at: "",
    archived: false,
    current_version: null,
  };
  const raw = '{"available_boxes":6,"private":"order-1024"}';
  const trial = {
    id: "abc",
    conversation_id: "conv",
    candidate_id: "first",
    scope: "only",
    target: "mcp",
    inputs: {},
    created_at: "2026-12-29",
    status: "succeeded",
  };
  const mock = vi
    .mocked(platformRequest)
    .mockImplementation(async (path, method, body) => {
      if (path === "/tasks/abc")
        return {
          status: "succeeded",
          workflow_steps: [
            {
              name: "查库存",
              status: "succeeded",
              id: "mcp",
              private_to_caller: false,
              output: { result: raw },
              json_fields: { available_boxes: "integer" },
            },
          ],
        };
      if (method === "PUT")
        return {
          ...draft,
          ...(body as object),
          candidate_id: "second",
          revision: 2,
        };
      if (method === "POST")
        return {
          ...trial,
          id: "next",
          candidate_id: "second",
          target: "extract",
        };
      if (path.endsWith("/trials")) return [trial];
      if (path.endsWith("/tools")) return [node.tool];
      if (path.endsWith("/resources"))
        return { agents: [], skills: [], tools: {} };
      return [];
    });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Studio initial={draft} agents={[]} onExit={vi.fn()} />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "运行日志" }));
  const details = await screen.findByText(/返回的数据供下一步使用/);
  expect(details.closest("details")?.open).toBe(false);
  fireEvent.click(details);
  fireEvent.click(
    await screen.findByRole("button", { name: /使用字段 available_boxes/ }),
  );
  fireEvent.click(screen.getByRole("button", { name: "只试这一步" }));
  expect(screen.queryByText("核对 MCP 工具授权")).toBeNull();
  expect(screen.queryByText(/外部操作/)).toBeNull();
  expect(screen.getByDisplayValue(raw)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "开始试跑" }));
  await waitFor(() =>
    expect(mock).toHaveBeenCalledWith(
      "/workflows/drafts/flow/trials",
      "POST",
      expect.objectContaining({
        scope: "only",
        target: "extract",
        inputs: { source: raw },
      }),
    ),
  );
  const save = mock.mock.calls.find(([, method]) => method === "PUT");
  expect(JSON.stringify(save)).not.toContain("order-1024");
  expect(save?.[2]).toMatchObject({
    graph: {
      nodes: [
        { id: "mcp" },
        {
          fields: { source: "mcp.result" },
          content: "available_boxes",
          result_kind: "integer",
        },
      ],
    },
  });
  expect(
    mock.mock.calls.filter(([, method]) => method === "POST"),
  ).toHaveLength(1);
});

test("select a ready-to-run template by intent", async () => {
  const request = vi
    .mocked(platformRequest)
    .mockImplementation(async (path, method, body) => {
      if (path === "/workflows/drafts" && method === "POST")
        return { graph: body, id: "quote", candidate_id: "v1", revision: 1 };
      return [];
    });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Drafts ownerId="mine" agents={[]} flows={[]} />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "模板库" }));
  fireEvent.change(screen.getByRole("searchbox", { name: "搜索模板" }), {
    target: { value: "单价" },
  });
  fireEvent.click(screen.getByRole("button", { name: "使用报价核算模板" }));
  await waitFor(() =>
    expect(request).toHaveBeenCalledWith(
      "/workflows/drafts",
      "POST",
      template("quote"),
    ),
  );
  expect(screen.queryByRole("dialog", { name: "工作流模板库" })).toBeNull();
});

test("an incompatible release can be retired and archived without opening the editor", async () => {
  let row = {
    id: "old",
    name: "旧流程",
    description: "",
    archived: false,
    revision: 3,
    updated_at: "2026-12-01",
    current_version: "v1" as string | null,
  };
  const request = vi.mocked(platformRequest);
  request.mockImplementation(async (path) => {
    if (path === "/workflows/drafts") return [row];
    if (path.endsWith("/unpublish"))
      return (row = { ...row, revision: 4, current_version: null });
    if (path.endsWith("/archive"))
      return (row = { ...row, revision: 5, archived: true });
    throw Error("无法打开旧版");
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Drafts ownerId="mine" agents={[]} flows={[]} />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "下架旧流程" }));
  expect(request).not.toHaveBeenCalledWith(
    "/workflows/drafts/old/unpublish",
    "POST",
    expect.anything(),
  );
  fireEvent.click(await screen.findByRole("button", { name: "确认下架" }));
  fireEvent.click(await screen.findByRole("button", { name: "归档旧流程" }));
  expect(request).toHaveBeenCalledWith(
    "/workflows/drafts/old/unpublish",
    "POST",
    { revision: 3 },
  );
  expect(request).toHaveBeenCalledWith(
    "/workflows/drafts/old/archive",
    "POST",
    { revision: 4 },
  );
  expect(await screen.findByRole("button", { name: "已归档" })).toBeVisible();
  expect(
    request.mock.calls.some(([path]) => path === "/workflows/drafts/old"),
  ).toBe(false);
});
