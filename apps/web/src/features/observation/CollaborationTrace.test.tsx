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
import { CollaborationTrace } from "./CollaborationTrace";
import { platformRequest } from "@/lib/platform";
import type { Call, EventPage, ObservedEvent } from "./model";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

const call: Call = {
  id: "disclosure-task",
  root_id: "disclosure-task",
  kind: "chat",
  parent_id: null,
  conversation_id: "conversation",
  session_id: "session",
  session_legacy: false,
  agent_id: null,
  version_id: null,
  name: "展开验收",
  prompt: "只回复标记",
  status: "succeeded",
  activity: "succeeded",
  worker_attached: false,
  created_at: "2026-11-03T07:55:36Z",
  finished_at: "2026-11-03T07:55:38Z",
  error: null,
  sandbox_requested: false,
  revision: 1,
};
function event(
  seq: number,
  type: string,
  data: ObservedEvent["data"],
): ObservedEvent {
  return {
    id: `event:${seq}`,
    task_id: call.id,
    seq,
    type,
    data,
    time: Date.parse(call.created_at) + seq * 100,
  };
}
function page(events: ObservedEvent[]): EventPage {
  return {
    events,
    next_after: events.at(-1)?.seq ?? -1,
    has_more: false,
    log_available: true,
  };
}
function pendingPage() {
  let resolve!: (page: EventPage) => void;
  const promise = new Promise<EventPage>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}
const messages = [
  event(4, "assistant/message", {
    content: [{ type: "text", text: "GANTT_EMPTY_OK" }],
  }),
];
function mount(onSelect = vi.fn()) {
  render(
    <CollaborationTrace
      calls={[call]}
      live={false}
      onSelect={onSelect}
      selectedId={call.id}
    />,
  );
}

test("clicking the agent row expands and collapses its execution records without selecting task details", async () => {
  vi.mocked(platformRequest).mockResolvedValue(page(messages));
  const onSelect = vi.fn();
  render(
    <CollaborationTrace
      calls={[call]}
      live={false}
      onSelect={onSelect}
      selectedId={null}
    />,
  );
  const row = screen
    .getByRole("button", { name: "收起执行记录：展开验收" })
    .closest(".trace-row")!;
  await screen.findByRole("button", { name: "查看记录：Model" });
  expect(
    screen.getByRole("button", { name: "收起执行记录：展开验收" }),
  ).toHaveAttribute("aria-expanded", "true");
  expect(onSelect).not.toHaveBeenCalled();
  fireEvent.click(row);
  expect(screen.queryByRole("button", { name: "查看记录：Model" })).toBeNull();
  fireEvent.click(
    screen.getByRole("button", { name: "展开执行记录：展开验收" }),
  );
  fireEvent.click(
    await screen.findByRole("button", { name: "查看记录：Model" }),
  );
  expect(onSelect).toHaveBeenCalledWith(
    expect.objectContaining({ kind: "model" }),
  );
  expect(platformRequest).toHaveBeenCalledTimes(1);
});

test("new tasks expand automatically while manually collapsed tasks stay collapsed on updates", async () => {
  vi.mocked(platformRequest).mockResolvedValue(page(messages));
  const onSelect = vi.fn();
  const view = render(
    <CollaborationTrace calls={[call]} live={false} onSelect={onSelect} />,
  );
  await screen.findByRole("button", { name: "查看记录：Model" });
  fireEvent.click(
    screen.getByRole("button", { name: "收起执行记录：展开验收" }),
  );
  view.rerender(
    <CollaborationTrace
      calls={[
        { ...call },
        {
          ...call,
          kind: "child",
          id: "child",
          parent_id: call.id,
          name: "协作者",
        },
      ]}
      live={false}
      onSelect={onSelect}
    />,
  );
  expect(
    screen.getByRole("button", { name: "展开执行记录：展开验收" }),
  ).toHaveAttribute("aria-expanded", "false");
  expect(
    screen.getByRole("button", { name: "收起执行记录：协作者" }),
  ).toHaveAttribute("aria-expanded", "true");
});

test("the chart combines preparation and the first input into one selectable task creation bar", async () => {
  vi.mocked(platformRequest).mockResolvedValue(
    page([
      event(3, "turn/start", { turn: 1 }),
      event(4, "step/start", { turn: 1, step: 1 }),
      event(5, "user/message", { content: [{ type: "text", text: "input" }] }),
      event(6, "assistant/message", {
        turn: 1,
        step: 1,
        timing: { firstTokenTime: Date.parse(call.created_at) + 550 },
      }),
      event(7, "turn/end", { turn: 1, reason: { kind: "completed" } }),
    ]),
  );
  const onSelect = vi.fn();
  mount(onSelect);
  await screen.findByRole("button", { name: "查看记录：结束处理" });
  const names = screen
    .getAllByRole("button", { name: /^查看记录：/ })
    .map((button) => button.textContent);
  expect(names).toEqual(["创建任务", "Model", "结束处理"]);
  expect(
    screen.getByRole("button", { name: /创建任务 · 已记录 · 500 ms/ }),
  ).toBeTruthy();
  const creation = screen.getByRole("button", { name: "查看记录：创建任务" });
  expect(creation.closest("[data-category]")).toHaveAttribute(
    "data-category",
    "lifecycle",
  );
  fireEvent.click(creation);
  expect(onSelect).toHaveBeenCalledWith(
    expect.objectContaining({
      name: "创建任务",
      record: expect.objectContaining({
        events: [expect.objectContaining({ seq: 5, type: "user/message" })],
      }),
    }),
  );
  expect(
    screen.getByRole("button", { name: /结束处理 · 已记录 · 1.3 s/ }),
  ).toBeTruthy();
});

test("message-only history displays Model without inventing a missing start", async () => {
  const pending = pendingPage();
  vi.mocked(platformRequest).mockReturnValue(pending.promise);
  mount();
  expect(await screen.findByText("正在读取执行记录…")).toBeTruthy();
  await act(async () => pending.resolve(page(messages)));
  expect(screen.getByRole("button", { name: /^折叠展开验收/ })).toHaveAttribute(
    "aria-expanded",
    "true",
  );
  expect(
    await screen.findByRole("button", { name: "查看记录：Model" }),
  ).toBeTruthy();
  expect(screen.queryByText("正在读取执行记录…")).toBeNull();
  expect(screen.queryByText("记录不完整")).toBeNull();
  expect(screen.queryByText("其他记录")).toBeNull();
  expect(
    screen.getByRole("button", { name: /Model · 已完成 · 时间未知/ }),
  ).toBeTruthy();
  expect(platformRequest).toHaveBeenCalledTimes(1);
});

test("native retry events remain attached to a single pending Model record", async () => {
  vi.mocked(platformRequest).mockResolvedValue(
    page([
      event(3, "llm/retry", { attempt: 1 }),
      event(4, "llm/retry-started", { attempt: 1 }),
    ]),
  );
  mount();
  expect(
    await screen.findByRole("button", { name: "查看记录：Model" }),
  ).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: "查看记录：llm/retry-started" }),
  ).toBeNull();
  expect(screen.queryByText("本次没有工具调用或重试记录")).toBeNull();
});

test("collapsing during the first read aborts it and a single reopen accepts only the current response", async () => {
  const stale = pendingPage();
  const current = pendingPage();
  vi.mocked(platformRequest)
    .mockReturnValueOnce(stale.promise)
    .mockReturnValueOnce(current.promise);
  mount();
  await waitFor(() => expect(platformRequest).toHaveBeenCalledTimes(1));
  const signal = vi.mocked(platformRequest).mock.calls[0][3];
  fireEvent.click(screen.getByRole("button", { name: /^折叠展开验收/ }));
  expect(signal?.aborted).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: /^展开展开验收/ }));
  await waitFor(() => expect(platformRequest).toHaveBeenCalledTimes(2));
  await act(async () =>
    current.resolve(
      page([
        event(3, "tool/call", {
          callId: "proof",
          name: "collaboration_status",
          arguments: "{}",
        }),
        event(4, "tool/result", {
          message: {
            source: { callId: "proof" },
            content: [{ type: "text", text: "OK" }],
          },
        }),
      ]),
    ),
  );
  expect(
    await screen.findByRole("button", {
      name: "查看记录：collaboration_status",
    }),
  ).toBeTruthy();
  await act(async () => stale.resolve(page(messages)));
  expect(
    screen.getByRole("button", { name: "查看记录：collaboration_status" }),
  ).toBeTruthy();
  expect(screen.queryByText("本次没有工具调用或重试记录")).toBeNull();
  expect(screen.getByRole("button", { name: /^折叠展开验收/ })).toHaveAttribute(
    "aria-expanded",
    "true",
  );
});

test("an unavailable log can be retried once from the expanded row and loading states never become timed records", async () => {
  vi.mocked(platformRequest)
    .mockResolvedValueOnce({
      events: [],
      next_after: -1,
      has_more: false,
      log_available: false,
    })
    .mockResolvedValueOnce(
      page([
        event(3, "tool/call", {
          callId: "proof",
          name: "collaboration_status",
          arguments: "{}",
        }),
        event(4, "tool/result", {
          message: {
            source: { callId: "proof" },
            content: [{ type: "text", text: "OK" }],
          },
        }),
      ]),
    );
  mount();
  expect(await screen.findByText("暂无可读取的执行记录")).toBeTruthy();
  expect(screen.queryByText("记录不完整")).toBeNull();
  expect(screen.queryByText("时间未知")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  expect(
    await screen.findByRole("button", {
      name: "查看记录：collaboration_status",
    }),
  ).toBeTruthy();
  expect(platformRequest).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole("button", { name: "重试" })).toBeNull();
});
