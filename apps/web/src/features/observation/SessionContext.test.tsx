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
import { platformRequest } from "@/lib/platform";
import { SessionContext } from "./SessionContext";
import { useSessionTrace } from "./useSessionTrace";
import {
  sessionRecords,
  type SessionHistory,
  type NativeEvent,
} from "./sessionTraceModel";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});
const tasks = ["previous", "current"].map((id, index) => ({
  id,
  ordinal: index + 1,
  prompt: id,
  management_hidden: false,
  status: "succeeded",
  start_seq: index * 2,
  end_seq: index * 2 + 1,
  parent_id: null,
  root_id: id,
  created_at: "2026-11-03T00:00:00Z",
  finished_at: "2026-11-03T00:01:00Z",
}));
function event(seq: number, taskId: string): NativeEvent {
  return {
    seq,
    time: seq + 1000,
    type: "assistant/message",
    task_id: taskId,
    ownership: "task",
    data: {
      turn: 1,
      step: 1,
      message: {
        role: "assistant",
        content: [{ type: "text", text: `${taskId}-answer` }],
      },
    },
  };
}
function page(events: NativeEvent[]): SessionHistory {
  return {
    session_id: "session",
    legacy: false,
    conversation_id: "conversation",
    tasks,
    events,
    next_after: 3,
    has_more: false,
    available: true,
  };
}
function Reader() {
  const history = useSessionTrace("current", true, false);
  return (
    <>
      <output aria-label="current records">
        {history.data?.events.length ?? 0}
      </output>
      <SessionContext
        history={history}
        records={sessionRecords("native:conversation:session", history.context)}
        selectedId={null}
        onSelect={vi.fn()}
        renderDetail={() => null}
        navigationVersion={0}
      />
    </>
  );
}
async function open() {
  render(<Reader />);
  await waitFor(() =>
    expect(screen.getByLabelText("current records")).toHaveTextContent("1"),
  );
  fireEvent.click(screen.getByRole("button", { name: "之前的记录" }));
}

test("a failed context read stops instead of automatically issuing more requests", async () => {
  vi.mocked(platformRequest)
    .mockResolvedValueOnce(page([event(2, "current")]))
    .mockRejectedValueOnce(new Error("上下文读取失败"))
    // Bound the original failure loop so the regression cannot flood requests.
    .mockImplementation(() => new Promise(() => {}));
  await open();
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
  expect(platformRequest).toHaveBeenCalledTimes(2);
  expect(screen.getByRole("alert")).toHaveTextContent("上下文读取失败");
  expect(screen.queryByText("之前没有可显示的记录。")).toBeNull();
  expect(screen.getByLabelText("current records")).toHaveTextContent("1");
});

test("explicit context retry recovers while retaining the current request", async () => {
  vi.mocked(platformRequest)
    .mockResolvedValueOnce(page([event(2, "current")]))
    .mockRejectedValueOnce(new Error("上下文读取失败"))
    .mockResolvedValue(page([event(0, "previous")]));
  await open();
  expect(await screen.findByRole("alert")).toHaveTextContent("上下文读取失败");
  fireEvent.click(screen.getByRole("button", { name: "重新读取之前的记录" }));
  await screen.findByText("previous-answer");
  expect(platformRequest).toHaveBeenCalledTimes(3);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByLabelText("current records")).toHaveTextContent("1");
});
