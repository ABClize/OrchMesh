// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { EffectivePrompt } from "./EffectivePrompt";
import { platformRequest } from "@/lib/platform";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});
function snapshot(
  input: Record<string, unknown> = {},
  fields: Record<string, unknown> = {},
) {
  return {
    captured_at: "2026-11-03T00:00:00Z",
    task_id: "selected-task",
    session_id: "session",
    model: "Chosen model",
    boundary: "dsh-llm-stream",
    input: {
      system: null,
      messages: [
        {
          role: "system",
          content: [{ type: "text", text: "HELPFUL_INSTRUCTION" }],
        },
      ],
      tools: [
        {
          name: "bash",
          description: "Command instructions",
          parameters: {
            type: "object",
            properties: { command: { type: "string" } },
          },
        },
      ],
      ...input,
    },
    ...fields,
  };
}
function page() {
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(query);
  return render(
    <QueryClientProvider client={query}>
      <EffectivePrompt taskId="selected-task" />
    </QueryClientProvider>,
  );
}
async function jsonTree() {
  return screen.findByRole("tree", { name: "JSON 结构" });
}

test("the single JSON tree directly shows the complete snapshot without duplicate format controls", async () => {
  const repeated = {
    role: "user",
    source: { kind: "skill-catalog" },
    content: "SAME",
  };
  const saved = snapshot(
    {
      system: "  PREFIX\n",
      messages: [
        {
          role: "assistant",
          content: [
            { type: "text", text: "BEFORE" },
            {
              type: "tool-call",
              name: "skill",
              arguments: '{"name":"example"}',
            },
            { type: "text", text: "AFTER" },
          ],
        },
        {
          role: "tool",
          toolCallId: "call",
          source: { kind: "tool" },
          content: "RESULT",
        },
        repeated,
        repeated,
      ],
      extraInput: { z: false, a: 0 },
    },
    { extraSnapshot: { content: null } },
  );
  vi.mocked(platformRequest).mockResolvedValue({
    available: true,
    snapshot: saved,
  });
  page();
  const tree = await jsonTree();
  expect(screen.getAllByRole("tree")).toHaveLength(1);
  expect(screen.queryByRole("tablist", { name: "模型输入格式" })).toBeNull();
  expect(screen.queryByLabelText("原始 JSON")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "全部展开" }));
  expect(JSON.stringify(JSON.parse(tree.textContent!))).toBe(
    JSON.stringify(saved),
  );
  expect(JSON.parse(tree.textContent!)).toEqual(saved);
  expect(platformRequest).toHaveBeenCalledTimes(1);
});

const unsupported: { label: string; value: unknown }[] = [
  {
    label: "retired section snapshots",
    value: {
      captured_at: "2026-11-03",
      model: "old",
      sections: [{ text: "DO_NOT_RECONSTRUCT" }],
      system_messages: ["DO_NOT_RECONSTRUCT"],
    },
  },
  {
    label: "another capture boundary",
    value: snapshot({}, { boundary: "provider-http" }),
  },
  { label: "malformed captured input", value: snapshot({ messages: null }) },
];
test.each(unsupported)(
  "$label show a rerun message without trying to reconstruct input",
  async ({ value }) => {
    vi.mocked(platformRequest).mockResolvedValue({
      available: true,
      snapshot: value,
    });
    const view = page();
    expect(
      await screen.findByText("未保存本次模型输入，请重新运行任务后查看。"),
    ).toBeTruthy();
    expect(screen.getAllByRole("button")).toHaveLength(1);
    expect(view.container.textContent).not.toContain("DO_NOT_RECONSTRUCT");
  },
);

test("a recorded empty message array is distinct from an unavailable snapshot", async () => {
  vi.mocked(platformRequest).mockResolvedValue({
    available: true,
    snapshot: snapshot({ system: null, messages: [], tools: [] }),
  });
  page();
  const tree = await jsonTree();
  expect(JSON.parse(tree.textContent!).input).toEqual({
    system: null,
    messages: [],
    tools: [],
  });
  expect(screen.queryByText(/未保存本次模型输入/)).toBeNull();
});

test("copy includes every original field and value even while JSON branches are collapsed", async () => {
  const repeated = {
    role: "user",
    source: { kind: "runtime-context", extension: { zero: 0, enabled: false } },
    content: [{ type: "text", text: "  ORIGINAL\n\n<literal>  " }],
  };
  const saved = snapshot(
    {
      messages: [repeated, repeated],
      extraInputField: { empty: [], emptyText: "", nullValue: null },
    },
    { extraSnapshotField: { unknown: "PRESERVE_ME" } },
  );
  const original = structuredClone(saved);
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  vi.mocked(platformRequest).mockResolvedValue({
    available: true,
    snapshot: saved,
  });
  page();
  await jsonTree();
  fireEvent.click(screen.getByRole("button", { name: "全部折叠" }));
  expect(screen.queryByText(/PRESERVE_ME/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "复制 JSON" }));
  expect(await screen.findByRole("button", { name: "已复制" })).toBeTruthy();
  expect(writeText).toHaveBeenCalledWith(JSON.stringify(original, null, 2));
  expect(saved).toEqual(original);
});

test("the JSON tree refreshes and switches Task without retaining previous input or copy state", async () => {
  const first = snapshot();
  const updated = snapshot({
    messages: [{ role: "user", content: "REFRESHED" }],
  });
  const next = snapshot({ messages: [] }, { task_id: "next-task" });
  vi.mocked(platformRequest)
    .mockResolvedValueOnce({ available: true, snapshot: first })
    .mockResolvedValueOnce({ available: true, snapshot: updated })
    .mockResolvedValueOnce({ available: true, snapshot: next });
  vi.stubGlobal("navigator", {
    clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
  });
  const view = page();
  await jsonTree();
  fireEvent.click(screen.getByRole("button", { name: "全部展开" }));
  expect(JSON.parse(screen.getByRole("tree").textContent!)).toEqual(first);
  fireEvent.click(screen.getByRole("button", { name: "刷新记录" }));
  expect(await screen.findByText(/REFRESHED/)).toBeTruthy();
  expect(JSON.parse(screen.getByRole("tree").textContent!)).toEqual(updated);
  fireEvent.click(screen.getByRole("button", { name: "复制 JSON" }));
  await screen.findByRole("button", { name: "已复制" });
  view.rerender(
    <QueryClientProvider client={clients[0]}>
      <EffectivePrompt taskId="next-task" />
    </QueryClientProvider>,
  );
  await jsonTree();
  expect(screen.getByRole("button", { name: "复制 JSON" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "全部展开" }));
  expect(JSON.parse(screen.getByRole("tree").textContent!)).toEqual(next);
  expect(platformRequest).toHaveBeenLastCalledWith(
    "/tasks/next-task/effective-prompt",
    "GET",
    undefined,
    expect.any(AbortSignal),
  );
});

test("server authorization errors stay visible without rendering any model input", async () => {
  vi.mocked(platformRequest).mockRejectedValue(
    new Error("仅管理员可查看提示词"),
  );
  page();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "仅管理员可查看提示词",
  );
  expect(screen.queryByRole("tree")).toBeNull();
});

test("refresh keeps the same Task endpoint and updates an expanded message", async () => {
  vi.mocked(platformRequest)
    .mockResolvedValueOnce({ available: true, snapshot: snapshot() })
    .mockResolvedValueOnce({
      available: true,
      snapshot: snapshot({
        messages: [{ role: "system", content: "UPDATED_INPUT" }],
      }),
    });
  page();
  await jsonTree();
  fireEvent.click(screen.getByRole("button", { name: "全部展开" }));
  expect(screen.getByText('"HELPFUL_INSTRUCTION"')).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "刷新记录" }));
  expect(await screen.findByText('"UPDATED_INPUT"')).toBeTruthy();
  expect(platformRequest).toHaveBeenCalledTimes(2);
  for (const [path] of vi.mocked(platformRequest).mock.calls)
    expect(path).toBe("/tasks/selected-task/effective-prompt");
});
