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
