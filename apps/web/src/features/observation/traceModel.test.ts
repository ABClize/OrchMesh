import { describe, it, expect } from "vitest";
import {
  collaborationOperation,
  executionSpans,
  spanTaskIds,
} from "./traceModel";
import type { ObservedEvent } from "./model";
const e = (
  seq: number,
  type: string,
  data: Record<string, unknown> = {},
  time = seq * 100,
): ObservedEvent => ({
  id: `task:${seq}`,
  task_id: "task",
  seq,
  type,
  data,
  time,
});
describe("executionSpans", () => {
  it.each([
    ["completed", "complete", "已完成"],
    ["deferred", "complete", "已收到等待结果"],
    ["error", "error", "执行错误"],
    ["max-tokens", "error", "达到输出上限"],
    ["aborted", "incomplete", "已停止"],
    ["interrupted", "incomplete", "执行中断"],
    ["blocked", "incomplete", "执行被阻止"],
    ["forked", "incomplete", "已在分支处截断"],
  ])("retains native %s Turn outcomes", (kind, state, label) => {
    const [turn] = executionSpans([
      e(0, "turn/start", { turn: 3 }),
      e(1, "turn/end", { turn: 3, reason: { kind } }),
    ]);
    expect(turn).toMatchObject({ name: "turn: 3", state, label, end: 100 });
  });
  it("does not turn an interrupted attempt into success after a recovered Turn completes", () => {
    const spans = executionSpans([
      e(0, "turn/start", { turn: 1 }),
      e(1, "step/start", { turn: 1, step: 1 }),
      e(2, "turn/end", { turn: 1, reason: { kind: "interrupted" } }),
      e(3, "turn/start", { turn: 2 }),
      e(4, "step/start", { turn: 2, step: 1 }),
      e(5, "step/end", { turn: 2, step: 1 }),
      e(6, "turn/end", { turn: 2, reason: { kind: "completed" } }),
    ]);
    expect(spans.map(({ state }) => state)).toEqual([
      "incomplete",
      "incomplete",
      "complete",
      "complete",
    ]);
    expect(spans[0].label).toBe("执行中断");
    expect(spans[3].label).toBe("已结束");
  });
  it("does not infer success when the native ending reason is absent", () => {
    const [turn] = executionSpans([e(0, "turn/start"), e(1, "turn/end")]);
    expect(turn).toMatchObject({
      state: "incomplete",
      label: "结束原因未记录",
    });
  });
  it("retains a partial assistant message as interrupted evidence", () => {
    const [message] = executionSpans([
      e(0, "assistant/message", {
        interrupted: true,
        message: { content: [] },
      }),
    ]);
    expect(message).toMatchObject({ state: "incomplete", label: "输出中断" });
  });
  it("does not mark an unmatched interrupted Turn ending as successful", () => {
    const [ending] = executionSpans([
      e(9, "turn/end", { turn: 3, reason: { kind: "interrupted" } }),
    ]);
    expect(ending).toMatchObject({ state: "incomplete", label: "执行中断" });
  });
  it("pairs overlapping repeated tools by call id and retains hierarchy", () => {
    const spans = executionSpans([
      e(0, "turn/start", { turn: 1 }),
      e(1, "step/start", { step: 1 }),
      e(2, "tool/call", { name: "bash", callId: "a" }),
      e(3, "tool/call", { name: "bash", callId: "b" }),
      e(4, "tool/result", {
        message: { source: { callId: "b" }, isError: true },
      }),
      e(5, "tool/result", { message: { source: { callId: "a" } } }),
      e(6, "step/end"),
      e(7, "turn/end"),
    ]);
    expect(spans.map((s) => s.end)).toEqual([700, 600, 500, 400]);
    expect(spans[2].parentId).toBe("task:1");
    expect(spans[3].state).toBe("error");
  });
  it("does not invent completed results and deduplicates replay", () => {
    const start = e(0, "turn/start");
    const spans = executionSpans([
      start,
      start,
      e(1, "tool/call", { callId: "x" }),
      e(2, "turn/end"),
    ]);
    expect(spans).toHaveLength(2);
    expect(spans[1].state).toBe("incomplete");
    expect(spans[1].end).toBeNull();
  });
  it("keeps an unknown receipt distinct from completed and failed operations, even on a partial page", () => {
    const result = e(2, "tool/result", {
      message: {
        source: { callId: "unknown" },
        isError: true,
        isUnknown: true,
      },
    });
    const call = e(1, "tool/call", { callId: "unknown", name: "run_command" });
    for (const events of [[result], [call, result]]) {
      expect(executionSpans(events)[0]).toMatchObject({
        state: "incomplete",
        label: "结果未知",
      });
    }
  });
  it("keeps unmatched results and invalid timestamps visible", () => {
    const spans = executionSpans([
      e(1, "tool/result", { message: { source: { callId: "missing" } } }),
      e(2, "tool/call", {}, NaN),
    ]);
    expect(spans).toHaveLength(2);
    expect(spans[1].start).toBeNull();
  });
  it("uses plain message labels without changing native Step or unknown event identities", () => {
    const spans = executionSpans([
      e(0, "turn/start", { turn: 17 }),
      e(1, "user/message", { source: { kind: "user" } }),
      e(2, "step/start", { step: 6 }),
      e(3, "assistant/message"),
      e(4, "user/message", { source: { kind: "user-question-reply" } }),
      e(5, "custom/record"),
    ]);
    expect(spans.map((span) => span.name)).toEqual([
      "turn: 17",
      "user/message",
      "step: 6",
      "assistant/message",
      "user/message · source.kind: user-question-reply",
      "custom/record",
    ]);
    expect(spans[2]).toMatchObject({ id: "task:2", parentId: "task:0" });
  });
});

it("recognizes official shell exit markers without treating other tool text as shell status", () => {
  const events = [
    e(0, "tool/call", { name: "bash", callId: "fail" }),
    e(1, "tool/result", {
      message: {
        source: { callId: "fail" },
        isError: false,
        content: [
          {
            type: "text",
            text: "[stderr]\nCONTROLLED_FAILURE\n[exit code: 7]",
          },
        ],
      },
    }),
    e(2, "tool/call", { name: "bash", callId: "retry" }),
    e(3, "tool/result", {
      message: {
        source: { callId: "retry" },
        isError: false,
        content: [{ type: "text", text: "RETRY_RECOVERED" }],
      },
    }),
    e(4, "tool/call", { name: "search", callId: "other" }),
    e(5, "tool/result", {
      message: {
        source: { callId: "other" },
        content: [{ type: "text", text: "example\n[exit code: 7]" }],
      },
    }),
  ];
  expect(executionSpans(events).map((s) => s.state)).toEqual([
    "error",
    "complete",
    "complete",
  ]);
});

it("retains genuine model retry events as separate evidence", () => {
  const spans = executionSpans([
    e(0, "turn/start"),
    e(1, "llm/retry", { attempt: 1 }),
    e(2, "llm/retry-started", { attempt: 2 }),
    e(3, "turn/end"),
  ]);
  expect(spans.slice(1).map((s) => s.name)).toEqual([
    "llm/retry",
    "llm/retry-started",
  ]);
});

it("links batch collection results without trusting arbitrary tool output", () => {
  const spans = executionSpans([
    e(0, "tool/call", { name: "wait_for_tasks", callId: "wait" }),
    e(1, "tool/result", {
      message: {
        source: { callId: "wait" },
        content: [
          {
            type: "text",
            text: JSON.stringify({
              tasks: [{ task_id: "a" }, { task_id: "b" }, { task_id: "a" }],
            }),
          },
        ],
      },
    }),
  ]);
  expect(collaborationOperation(spans[0])).toBe("等待全部任务完成");
  expect(collaborationOperation({ ...spans[0], name: "get_task_result" })).toBe(
    "等待并领取结果",
  );
  expect(spanTaskIds(spans[0])).toEqual(["a", "b"]);
  expect(spanTaskIds({ ...spans[0], name: "list_agent_tasks" })).toEqual([
    "a",
    "b",
  ]);
  expect(spanTaskIds({ ...spans[0], name: "get_task_result" })).toEqual([
    "a",
    "b",
  ]);
  expect(spanTaskIds({ ...spans[0], name: "bash" })).toEqual([]);
});

it("links a reuse receipt to the original task using its platform identity", () => {
  const [span] = executionSpans([
    e(0, "tool/call", { name: "reuse_agent_task", callId: "reuse" }),
    e(1, "tool/result", {
      message: {
        source: { callId: "reuse" },
        content: [
          { type: "text", text: '{"task_id":"inventory","parent_id":"root"}' },
        ],
      },
    }),
  ]);
  expect(collaborationOperation(span)).toBe("复用已有任务");
  expect(spanTaskIds(span)).toEqual(["inventory"]);
  expect(spanTaskIds({ ...span, kind: "model" })).toEqual([]);
});
