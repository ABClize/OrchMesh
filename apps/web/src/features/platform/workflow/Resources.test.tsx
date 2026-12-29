// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, test, vi, expect } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { WorkflowConnections } from "./WorkflowConnections";
import { AgentCapabilities } from "./AgentCapabilities";
import { resolvePreset } from "./resourcePicker";
import { ToolLibrary } from "./ToolAccess";
import { CanvasLibrary } from "./CanvasLibrary";
import { createRef } from "react";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});
const agent = {
  id: "a",
  name: "包装复核助手",
  description: "检查可用箱数",
  tools: [],
  published_version: "v1",
  shareable: false,
};
const tool = {
  name: "shipment_receipt",
  connection: "warehouse",
  key: "c".repeat(64),
  parameters: { order: "text" as const },
  required: ["order"],
};
const skill = {
  id: "s",
  name: "packing-check",
  mode: "automatic",
  revision: "rev1",
  description: "核验包装数量",
};
const resources = {
  agents: [
    {
      agent_id: "a",
      version_id: "v1",
      skills: [skill],
      connections: { warehouse: ["shipment_receipt"] },
    },
  ],
  skills: [skill, { ...skill, id: "s2", name: "label-only", mode: "manual" }],
  tools: { [tool.key]: { description: "查询签收", parameters: {} } },
};
function library() {
  vi.mocked(platformRequest).mockImplementation(async (path) =>
    path.endsWith("/tools")
      ? [tool]
      : path.endsWith("/resources")
        ? resources
        : [],
  );
  const add = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ToolLibrary draftId="doc" enabled>
        <CanvasLibrary
          agents={[agent]}
          add={add}
          locked={false}
          hide={vi.fn()}
          reset={vi.fn()}
          search={createRef<HTMLInputElement>()}
        />
      </ToolLibrary>
    </QueryClientProvider>,
  );
  return {
    add,
    query: (value: string) =>
      fireEvent.change(screen.getByRole("searchbox"), { target: { value } }),
  };
}
test("search real tools by purpose or connection and bind the precise resource on insertion", async () => {
  const { add, query } = library();
  query("签收");
  fireEvent.click(
    await screen.findByRole("button", {
      name: "添加工具 warehouse / shipment_receipt",
    }),
  );
  expect(add).toHaveBeenCalledWith(
    "mcp",
    undefined,
    expect.objectContaining({ tool }),
  );
  query("warehouse");
  expect(screen.getByText("shipment_receipt")).toBeInTheDocument();
  expect(
    screen.getByRole("button", { name: "由 包装复核助手 按需调用 MCP" }),
  ).toBeInTheDocument();
  query("包装复核助手");
  fireEvent.click(
    screen.getByRole("button", { name: "添加助手 包装复核助手" }),
  );
  expect(add).toHaveBeenLastCalledWith(
    "agent",
    undefined,
    expect.objectContaining({ binding: { agent_id: "a", version_id: "v1" } }),
  );
});
test("skill search only offers agents with an automatically available pinned skill", async () => {
  const { add, query } = library();
  query("packing-check");
  fireEvent.click(
    await screen.findByRole("button", { name: /使用 packing-check/ }),
  );
  expect(add).toHaveBeenCalledWith(
    "agent",
    undefined,
    expect.objectContaining({ binding: { agent_id: "a", version_id: "v1" } }),
  );
  query("label-only");
  expect(screen.getByText(/仅限手动/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /使用 label-only/ })).toBeNull();
});

test("drop resolves current references, never a serialized graph or an obsolete tool", () => {
  expect(resolvePreset("mcp:" + tool.key, [agent], [tool])?.tool).toEqual(tool);
  expect(resolvePreset("agent:v1", [agent], [])?.binding?.agent_id).toBe("a");
  expect(resolvePreset(JSON.stringify(tool), [agent], [tool])).toBeUndefined();
  expect(resolvePreset("mcp:" + tool.key, [], [])).toBeUndefined();
});

test("create, detect failure, then retry without saving the connection or credentials twice", async () => {
  let saved = false,
    probes = 0;
  const server = {
    id: "wh",
    name: "warehouse",
    url: "https://example.test/mcp",
    enabled: false,
    transport: "streamable-http",
    tool_loading: "eager",
    has_credentials: true,
  };
  const request = vi
    .mocked(platformRequest)
    .mockImplementation(async (path, method) => {
      if (path === "/mcp" && method === "POST") {
        saved = true;
        return server;
      }
      if (path === "/mcp/wh/probe") {
        probes++;
        return {};
      }
      if (path === "/mcp")
        return saved
          ? [
              {
                ...server,
                probe:
                  probes < 2
                    ? { ok: false, error: "连接失败", tools: [] }
                    : {
                        ok: true,
                        tools: [
                          { name: "shipment_receipt", description: "签收" },
                        ],
                      },
              },
            ]
          : [];
      if (path.endsWith("/tools")) return probes < 2 ? [] : [tool];
      if (path.endsWith("/resources")) return resources;
      return [];
    });
  const pick = vi.fn(),
    close = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ToolLibrary enabled draftId="x">
        <WorkflowConnections target={{ pick }} onClose={close} />
      </ToolLibrary>
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByText("粘贴远程连接 JSON"));
  fireEvent.change(screen.getByLabelText("远程连接 JSON"), {
    target: {
      value: JSON.stringify({
        mcpServers: { warehouse: { url: server.url, token: "demo-only" } },
      }),
    },
  });
  fireEvent.click(screen.getByRole("button", { name: "填入表单" }));
  expect(request.mock.calls.every(([, method]) => method === "GET")).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "保存并检测" }));
  expect(await screen.findByText("连接失败")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "重新检测" }));
  fireEvent.click(
    await screen.findByRole("button", { name: /选择.*shipment_receipt/ }),
  );
  expect(pick).toHaveBeenCalledWith(tool);
  expect(close).toHaveBeenCalledOnce();
  expect(
    request.mock.calls.filter(([, m]) => m === "POST").map(([p]) => p),
  ).toEqual(["/mcp", "/mcp/wh/probe", "/mcp/wh/probe"]);
  expect(JSON.stringify(pick.mock.calls)).not.toContain("demo-only");
});
test("a pinned version shows only its own usable skills and stale MCP state", async () => {
  const old = {
    ...resources.agents[0],
    version_id: "old",
    connections: { warehouse: null },
    skills: [{ ...skill, revision: "prior", mode: "manual" }],
  };
  vi.mocked(platformRequest).mockImplementation(async (path) =>
    path.endsWith("/resources")
      ? { ...resources, agents: [old, ...resources.agents] }
      : [],
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ToolLibrary enabled draftId="x">
        <AgentCapabilities binding={{ agent_id: "a", version_id: "old" }} />
      </ToolLibrary>
    </QueryClientProvider>,
  );
  expect(await screen.findByText("仅限手动触发")).toBeVisible();
  expect(screen.getByText(/prior.*有新版/)).toBeVisible();
  expect(screen.getByText(/目录已变更/)).toBeVisible();
  expect(screen.queryByText(/shipment_receipt/)).toBeNull();
});
