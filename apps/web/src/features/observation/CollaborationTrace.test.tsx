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
import { CollaborationTrace } from "./CollaborationTrace";
import { platformRequest } from "@/lib/platform";
import type { Call, EventPage, ObservedEvent } from "./model";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const call: Call = {
  id: "disclosure-task",
  root_id: "disclosure-task",
  parent_id: null,
  conversation_id: "conversation",
  session_id: "session",
  session_legacy: false,
  agent_id: null,
  version_id: null,
  name: "展开验收",
  prompt: "只回复标记",
  status: "completed",
  activity: "completed",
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
function mount() {
  render(
    <CollaborationTrace
      calls={[call]}
      live={false}
      onSelect={vi.fn()}
      selectedId={call.id}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: /^展开展开验收/ }));
}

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
