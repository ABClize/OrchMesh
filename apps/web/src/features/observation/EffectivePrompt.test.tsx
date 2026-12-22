// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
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
  vi.useRealTimers();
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
    boundary: "pydantic-ai-request",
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
function page(status = "succeeded") {
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(query);
  const content = (taskId: string, status: string, revision = 1) => (
    <QueryClientProvider client={query}>
      <EffectivePrompt taskId={taskId} status={status} revision={revision} />
    </QueryClientProvider>
  );
  const view = render(content("selected-task", status));
  return {
    ...view,
    update: (taskId: string, status: string, revision = 1) =>
      view.rerender(content(taskId, status, revision)),
  };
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
  expect(screen.getByRole("group", { name: "JSON 操作" }).textContent).toBe(
    "刷新复制 JSON全部展开全部折叠",
  );
  expect(screen.queryByText(/model:|captured_at:|最近一次 DSH/)).toBeNull();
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
  fireEvent.click(screen.getByRole("button", { name: "刷新" }));
  expect(await screen.findByText(/REFRESHED/)).toBeTruthy();
  expect(JSON.parse(screen.getByRole("tree").textContent!)).toEqual(updated);
  fireEvent.click(screen.getByRole("button", { name: "复制 JSON" }));
  await screen.findByRole("button", { name: "已复制" });
  view.rerender(
    <QueryClientProvider client={clients[0]}>
      <EffectivePrompt taskId="next-task" status="succeeded" revision={1} />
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
    new Error("无法访问此记录，可能不存在或没有权限。"),
  );
  page();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "无法访问此记录，可能不存在或没有权限。",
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
  fireEvent.click(screen.getByRole("button", { name: "刷新" }));
  expect(await screen.findByText('"UPDATED_INPUT"')).toBeTruthy();
  expect(platformRequest).toHaveBeenCalledTimes(2);
  for (const [path] of vi.mocked(platformRequest).mock.calls)
    expect(path).toBe("/tasks/selected-task/effective-prompt");
});

const tick = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

test("active model inputs refresh automatically and stop fetching when the reader unmounts", async () => {
  vi.useFakeTimers();
  vi.mocked(platformRequest)
    .mockResolvedValueOnce({ available: false, snapshot: null })
    .mockResolvedValue({ available: true, snapshot: snapshot() });
  const view = page("running");
  await tick(10);
  expect(screen.getByRole("status")).toHaveTextContent("生成后会自动显示");
  await tick(1500);
  expect(screen.getByRole("tree", { name: "JSON 结构" })).toBeTruthy();
  const requests = vi.mocked(platformRequest).mock.calls.length;
  expect(requests).toBeGreaterThan(1);
  view.unmount();
  await tick(6000);
  expect(platformRequest).toHaveBeenCalledTimes(requests);
});

test.each(["succeeded", "failed", "cancelled"])(
  "%s reads the final input even with a poll in flight, keeps the tree visible and stops polling",
  async (status) => {
    vi.useFakeTimers();
    let finishPoll!: (value: unknown) => void;
    let finishFinal!: (value: unknown) => void;
    const initial = snapshot();
    const final = snapshot({
      messages: [{ role: "user", content: "FINAL_INPUT" }],
    });
    vi.mocked(platformRequest)
      .mockResolvedValueOnce({ available: true, snapshot: initial })
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            finishPoll = resolve;
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            finishFinal = resolve;
          }),
      );
    const view = page("running");
    await tick(10);
    fireEvent.click(screen.getByRole("button", { name: "全部展开" }));
    const tree = screen.getByRole("tree");
    expect(JSON.parse(tree.textContent!)).toEqual(initial);
    await tick(1500);
    expect(platformRequest).toHaveBeenCalledTimes(2);
    const pollSignal = vi.mocked(platformRequest).mock.calls[1][3];
    view.update("selected-task", status);
    await tick(10);
    expect(platformRequest).toHaveBeenCalledTimes(3);
    expect(pollSignal?.aborted).toBe(true);
    expect(screen.getByRole("tree")).toBe(tree);
    expect(JSON.parse(tree.textContent!)).toEqual(initial);
    await act(async () => finishFinal({ available: true, snapshot: final }));
    await tick(10);
    expect(screen.getByRole("tree")).toBe(tree);
    expect(JSON.parse(tree.textContent!)).toEqual(final);
    await act(async () => finishPoll({ available: true, snapshot: initial }));
    await tick(6000);
    expect(JSON.parse(tree.textContent!)).toEqual(final);
    expect(platformRequest).toHaveBeenCalledTimes(3);
  },
);

test("finishing before the first input read returns starts an independent final read", async () => {
  vi.useFakeTimers();
  let finishInitial!: (value: unknown) => void;
  vi.mocked(platformRequest)
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishInitial = resolve;
        }),
    )
    .mockResolvedValue({
      available: true,
      snapshot: snapshot({
        messages: [{ role: "user", content: "FINAL_ONLY" }],
      }),
    });
  const view = page("running");
  await tick(10);
  expect(screen.queryByRole("tree")).toBeNull();
  view.update("selected-task", "succeeded");
  await tick(10);
  fireEvent.click(screen.getByRole("button", { name: "全部展开" }));
  expect(screen.getByRole("tree")).toHaveTextContent("FINAL_ONLY");
  expect(vi.mocked(platformRequest).mock.calls[0][3]?.aborted).toBe(true);
  await act(async () => finishInitial({ available: false, snapshot: null }));
  await tick(6000);
  expect(screen.getByRole("tree")).toHaveTextContent("FINAL_ONLY");
  expect(platformRequest).toHaveBeenCalledTimes(2);
});

test("switching Task never keeps the previous input while the new input is loading", async () => {
  vi.useFakeTimers();
  let finishNext!: (value: unknown) => void;
  vi.mocked(platformRequest)
    .mockResolvedValueOnce({ available: true, snapshot: snapshot() })
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishNext = resolve;
        }),
    );
  const view = page("running");
  await tick(10);
  expect(screen.getByRole("tree")).toBeTruthy();
  view.update("next-task", "running");
  expect(screen.queryByRole("tree")).toBeNull();
  await act(async () =>
    finishNext({
      available: true,
      snapshot: snapshot({}, { task_id: "next-task" }),
    }),
  );
  await tick(10);
  expect(JSON.parse(screen.getByRole("tree").textContent!).task_id).toBe(
    "next-task",
  );
});

test("a new Task revision rereads input even if the sampled terminal status is unchanged", async () => {
  vi.useFakeTimers();
  vi.mocked(platformRequest)
    .mockResolvedValueOnce({ available: true, snapshot: snapshot() })
    .mockResolvedValue({
      available: true,
      snapshot: snapshot({
        messages: [{ role: "user", content: "RECOVERED_INPUT" }],
      }),
    });
  const view = page();
  await tick(10);
  fireEvent.click(screen.getByRole("button", { name: "全部展开" }));
  const tree = screen.getByRole("tree");
  view.update("selected-task", "succeeded", 2);
  await tick(10);
  expect(screen.getByRole("tree")).toBe(tree);
  expect(tree).toHaveTextContent("RECOVERED_INPUT");
  await tick(6000);
  expect(platformRequest).toHaveBeenCalledTimes(2);
});

test("explains omitted history and private data without displaying preferences", async () => {
  vi.mocked(platformRequest).mockResolvedValue({
    available: true,
    snapshot: snapshot({
      omitted_messages: 12,
      context: {
        policy: "v2.8",
        check_preferences_at_send: true,
        check_history_at_send: true,
      },
    }),
  });
  page();
  expect(await screen.findByText(/省略了开头 12 条记录/)).toHaveTextContent(
    /不显示个人偏好正文.*历史依据在发送前按权限筛选/,
  );
});
