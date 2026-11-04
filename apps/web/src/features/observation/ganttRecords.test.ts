import { expect, test } from "vitest";
import { ganttRecords, modelMetrics } from "./ganttRecords";
import type { ObservedEvent } from "./model";
const e = (
  seq: number,
  time: number,
  type: string,
  data: Record<string, unknown> = {},
): ObservedEvent => ({
  seq,
  time,
  type,
  id: `task:${seq}`,
  task_id: "task",
  data: { turn: 1, step: 1, ...data },
});
test("DSH timestamps decide whether Model or Input appears first", () => {
  const spans = ganttRecords([
    e(49, 1548, "step/start"),
    e(51, 1552, "user/message"),
    e(53, 2406, "assistant/message", { timing: { firstTokenTime: 2401 } }),
  ]);
  expect(spans.map((span) => span.kind)).toEqual(["model", "input"]);
  expect(spans[0]).toMatchObject({ start: 1548, end: 2406 });
  expect(spans[1]).toMatchObject({ start: 1552, end: 1552 });
});
test("native sequence determines order when timestamps differ and earlier pages arrive late", () => {
  const start = e(2, 300, "step/start");
  const input = e(1, 400, "user/message");
  const reply = e(3, 500, "assistant/message");
  const initial = ganttRecords([start, reply]);
  const earlierInput = ganttRecords([reply, start, input]);
  expect(earlierInput.map((span) => span.kind)).toEqual(["input", "model"]);
  expect(earlierInput[1].id).toBe(initial[0].id);
  const laterInput = ganttRecords([
    reply,
    { ...input, seq: 4, time: 100 },
    start,
  ]);
  expect(laterInput.map((span) => span.kind)).toEqual(["model", "input"]);
  expect(laterInput.map((span) => span.start)).toEqual([300, 100]);
});
test("equal timestamps use native sequence rather than a type priority", () => {
  const spans = ganttRecords([
    e(3, 100, "user/message"),
    e(1, 100, "step/start"),
    e(4, 200, "assistant/message"),
    e(2, 100, "tool/call", { name: "read", callId: "parallel" }),
  ]);
  expect(spans.map((span) => span.events[0].seq)).toEqual([1, 2, 3]);
});
test("missing or invalid times keep native sequence and never invent start times", () => {
  const spans = ganttRecords([
    e(0, 300, "assistant/message"),
    e(1, 100, "user/message"),
    e(2, NaN, "tool/call", { name: "unknown", callId: "unknown" }),
  ]);
  expect(spans.map((span) => span.kind)).toEqual(["model", "input", "tool"]);
  expect(spans[0]).toMatchObject({ start: null, end: 300 });
  expect(spans[2]).toMatchObject({ start: null, end: null });
});
test("later input stays with its own model step instead of moving ahead of earlier tools", () => {
  const spans = ganttRecords([
    e(1, 100, "step/start"),
    e(2, 104, "user/message"),
    e(3, 200, "assistant/message"),
    e(4, 201, "tool/call", { name: "read", callId: "read" }),
    e(5, 300, "tool/result", { message: { source: { callId: "read" } } }),
    e(6, 301, "step/end"),
    e(7, 400, "step/start", { step: 2 }),
    e(8, 404, "user/message"),
    e(9, 500, "assistant/message", { step: 2 }),
  ]);
  expect(spans.map((span) => span.kind)).toEqual([
    "model",
    "input",
    "tool",
    "model",
    "input",
  ]);
  expect(spans[4].events[0].seq).toBe(8);
  expect(spans[3]).toMatchObject({ id: "task:7:model", start: 400 });
});
test("model ends at response rather than tools or structural step end", () => {
  const spans = ganttRecords([
    e(0, 100, "user/message"),
    e(1, 200, "step/start"),
    e(2, 1200, "assistant/message", {
      timing: { firstTokenTime: 400 },
      usage: { outputTokens: 80 },
    }),
    e(3, 1201, "tool/call", { callId: "tool", name: "bash" }),
    e(4, 6201, "tool/result", { message: { source: { callId: "tool" } } }),
    e(5, 6300, "step/end"),
  ]);
  expect(spans.map((s) => s.kind)).toEqual(["input", "model", "tool"]);
  expect(spans[1]).toMatchObject({ start: 200, end: 1200, state: "complete" });
  expect(modelMetrics(spans[1])).toMatchObject({
    ttft: 200,
    decoding: 800,
    tokensPerSecond: 100,
  });
});
test("TTFT retains earlier retry output and usage belongs to delivered reply", () => {
  const spans = ganttRecords([
    e(1, 200, "step/start"),
    e(2, 500, "assistant/attempt", { timing: { firstTokenTime: 400 } }),
    e(3, 501, "llm/retry"),
    e(4, 600, "llm/retry-started"),
    e(5, 1500, "assistant/message", {
      timing: { firstTokenTime: 1000 },
      usage: { outputTokens: 11 },
    }),
  ]);
  expect(spans).toHaveLength(1);
  expect(modelMetrics(spans[0])).toMatchObject({
    firstTokenTime: 400,
    ttft: 200,
    decoding: 1100,
    retries: 1,
    tokensPerSecond: 10,
  });
});
test("pagination preserves model identity and missing timing stays unavailable", () => {
  const start = e(1, 100, "step/start");
  const pending = ganttRecords([start])[0];
  const finished = ganttRecords([
    start,
    e(2, 300, "assistant/message", { timing: { firstTokenTime: null } }),
  ])[0];
  expect(finished.id).toBe(pending.id);
  expect(pending.end).toBeNull();
  expect(modelMetrics(finished).ttft).toBeNull();
  expect(modelMetrics(finished).tokensPerSecond).toBeNull();
  const partial = ganttRecords([
    e(2, 300, "assistant/message", { timing: { firstTokenTime: 200 } }),
  ])[0];
  expect(partial.start).toBeNull();
  expect(modelMetrics(partial)).toMatchObject({ ttft: null, decoding: 100 });
});
test("interruption and failure retain actual output boundaries", () => {
  expect(
    ganttRecords([
      e(1, 100, "step/start"),
      e(2, 200, "assistant/message", { interrupted: true }),
    ])[0],
  ).toMatchObject({ end: 200, state: "incomplete" });
  expect(
    ganttRecords([
      e(1, 100, "step/start"),
      e(2, 200, "assistant/attempt", { timing: { finishReason: "error" } }),
    ])[0].state,
  ).toBe("error");
  expect(
    ganttRecords([
      e(1, 100, "step/start"),
      e(2, 200, "assistant/attempt", { timing: { finishReason: "aborted" } }),
    ])[0].state,
  ).toBe("incomplete");
  expect(
    ganttRecords([e(1, 100, "step/start"), e(2, 200, "step/end")])[0],
  ).toMatchObject({ end: null, state: "incomplete" });
});
