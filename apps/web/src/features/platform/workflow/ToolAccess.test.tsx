// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { expect, test, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { ToolAccess, ToolFields, ToolLibrary } from "./ToolAccess";
import { createNode } from "./nodes";
import type { Draft } from "./documents";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));

test("changing a tool clears the prior mappings, and granting reviews the saved candidate", async () => {
  const tool = {
    name: "shipment_receipt",
    key: "a".repeat(64),
    connection: "east",
    parameters: { order: "text" as const },
    required: ["order"],
  };
  const node = {
    ...createNode("mcp", 0, 0, []),
    tool,
    fields: { order: "input.order" },
  };
  const draft: Draft = {
    id: "flow",
    revision: 7,
    candidate_id: "candidate",
    current_version: null,
    archived: false,
    updated_at: "",
    name: "示例",
    description: "",
    graph: { name: "示例", description: "", nodes: [node] },
  };
  const changed = vi.fn();
  let authorized = false;
  const request = vi
    .mocked(platformRequest)
    .mockImplementation(async (path, method) => {
      if (path.endsWith("/tools"))
        return [tool, { ...tool, key: "b".repeat(64), name: "new_tool" }];
      if (method === "POST") authorized = true;
      if (method === "DELETE") authorized = false;
      return authorized
        ? [{ grant_id: "once", version_id: "candidate", tools: { mcp: tool } }]
        : [];
    });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ToolLibrary draftId="flow" enabled>
        <ToolFields node={node} edit={changed} />
        <ToolAccess doc={draft} />
      </ToolLibrary>
    </QueryClientProvider>,
  );
  await screen.findByRole("option", { name: /new_tool/ });
  fireEvent.change(screen.getByRole("combobox"), {
    target: { value: "b".repeat(64) },
  });
  expect(changed).toHaveBeenCalledWith(expect.objectContaining({ fields: {} }));
  expect(screen.getByText("input.order")).toBeInTheDocument();
  fireEvent.click(
    await screen.findByRole("button", { name: "确认授权当前版本" }),
  );
  await waitFor(() =>
    expect(request).toHaveBeenCalledWith(
      "/workflows/drafts/flow/access",
      "POST",
      { revision: 7, version_id: "candidate", tools: { mcp: tool.key } },
    ),
  );
  fireEvent.click(await screen.findByRole("button", { name: "撤销授权" }));
  expect(request.mock.calls.some(([, method]) => method === "DELETE")).toBe(
    false,
  );
  fireEvent.click(screen.getByRole("button", { name: "撤销并停止相关任务" }));
  await waitFor(() =>
    expect(request).toHaveBeenCalledWith(
      "/workflows/drafts/flow/access/once?emergency=true",
      "DELETE",
    ),
  );
});
