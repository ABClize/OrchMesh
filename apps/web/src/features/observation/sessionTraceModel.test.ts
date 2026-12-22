import { recordCaption } from "./trajectoryPresentation";
import { describe, expect, it } from "vitest";
import {
  nextTaskBoundary,
  previousBoundary,
  recordSummary,
  sessionRecords,
  type NativeEvent,
  type SessionTask,
} from "./sessionTraceModel";

const scope = "native:conversation:physical-session";
const epoch = Date.parse("2026-11-03T00:00:00Z");
function event(
  seq: number,
  type: string,
  data: NativeEvent["data"],
  taskId: string | null = "task-a",
  ownership: NativeEvent["ownership"] = "task",
): NativeEvent {
  return {
    seq,
    type,
    data,
    time: epoch + seq * 100,
    task_id: taskId,
    ownership,
  };
}
function task(
  id: string,
  ordinal: number,
  start: number | null,
  end: number | null,
  overrides: Partial<SessionTask> = {},
): SessionTask {
  return {
    id,
    ordinal,
    prompt: `Request ${id}`,
    management_hidden: false,
    status: "succeeded",
    start_seq: start,
    end_seq: end,
    parent_id: null,
    root_id: id,
    created_at: "2026-11-03T00:00:00Z",
    finished_at: "2026-11-03T00:00:10Z",
    ...overrides,
  };
}
function toolResult(callId: string, text: string, isError = false) {
  return {
    role: "tool",
    id: `result-${callId}`,
    toolCallId: callId,
    source: { kind: "tool", callId },
    content: [{ type: "text", text }],
    isError,
  };
}

describe("native Session records", () => {
  it("keeps two native Turns and repeated Step numbers inside one platform Task", () => {
    const events = [
      event(30, "turn/start", { turn: 17 }),
      event(31, "user/message", {
        source: { kind: "user" },
        content: [{ type: "text", text: "One platform request" }],
      }),
      event(32, "step/start", { turn: 17, step: 1 }),
      event(33, "step/end", { turn: 17, step: 1 }),
      event(34, "turn/end", { turn: 17, reason: { kind: "interrupted" } }),
      event(35, "turn/start", { turn: 18 }),
      event(36, "step/start", { turn: 18, step: 1 }),
      event(37, "step/end", { turn: 18, step: 1 }),
      event(38, "turn/end", { turn: 18, reason: { kind: "completed" } }),
    ];
    const records = sessionRecords(scope, events);
    const turns = records.filter((item) => item.kind === "turn");
    const steps = records.filter((item) => item.kind === "step");

    expect(turns.map((item) => [item.name, item.taskId, item.state])).toEqual([
      ["turn: 17", "task-a", "incomplete"],
      ["turn: 18", "task-a", "complete"],
    ]);
    expect(steps.map((item) => [item.id, item.name, item.parentId])).toEqual([
      [`${scope}:32`, "step: 1", `${scope}:30`],
      [`${scope}:36`, "step: 1", `${scope}:35`],
    ]);
    expect(new Set(records.map((item) => item.taskId))).toEqual(
      new Set(["task-a"]),
    );
  });

  it("pairs concurrent repeated tool names by callId and retains each native payload", () => {
    const events = [
      event(0, "turn/start", { turn: 1 }),
      event(1, "step/start", { turn: 1, step: 1 }),
      event(2, "tool/call", {
        turn: 1,
        step: 1,
        name: "bash",
        callId: "first",
        arguments: '{"command":"echo first"}',
      }),
      event(3, "tool/call", {
        turn: 1,
        step: 1,
        name: "bash",
        callId: "second",
        arguments: '{"command":"echo second"}',
      }),
      event(4, "tool/result", {
        turn: 1,
        step: 1,
        message: toolResult("second", "SECOND_FAILED", true),
      }),
      event(5, "tool/result", {
        turn: 1,
        step: 1,
        message: toolResult("first", "FIRST_OK"),
      }),
      event(6, "step/end", { turn: 1, step: 1 }),
      event(7, "turn/end", { turn: 1, reason: { kind: "completed" } }),
    ];
    const tools = sessionRecords(scope, events).filter(
      (item) => item.kind === "tool",
    );

    expect(tools.map((item) => item.events.map((entry) => entry.seq))).toEqual([
      [2, 5],
      [3, 4],
    ]);
    expect(tools.map((item) => item.state)).toEqual(["complete", "error"]);
    expect(tools.map((item) => item.parentId)).toEqual([
      `${scope}:1`,
      `${scope}:1`,
    ]);
    expect(tools.map(recordSummary)).toEqual(["echo first", "echo second"]);
    expect(tools[0].events[1]).toBe(events[5]);
    expect(tools[1].events[1]).toBe(events[4]);
  });

  it("closes an old Task's Turn with a maintenance event without transferring ownership", () => {
    const start = event(10, "turn/start", { turn: 5 }, "previous-task");
    const step = event(11, "step/start", { turn: 5, step: 1 }, "previous-task");
    const recovery = event(
      12,
      "turn/end",
      { turn: 5, reason: { kind: "interrupted" } },
      null,
      "maintenance",
    );
    const records = sessionRecords(scope, [
      start,
      step,
      recovery,
      event(13, "turn/start", { turn: 6 }, "next-task"),
      event(
        14,
        "turn/end",
        { turn: 6, reason: { kind: "completed" } },
        "next-task",
      ),
    ]);

    expect(records[0]).toMatchObject({
      taskId: "previous-task",
      state: "incomplete",
      label: "执行中断",
    });
    expect(records[0].events).toEqual([start, recovery]);
    expect(records[0].events[1]).toMatchObject({
      task_id: null,
      ownership: "maintenance",
    });
    expect(records[1]).toMatchObject({
      taskId: "previous-task",
      state: "incomplete",
      end: null,
    });
    expect(records[2]).toMatchObject({
      taskId: "next-task",
      state: "complete",
    });
  });

  it("keeps a fork's inherited prefix outside the new Task", () => {
    const prefix = [
      event(0, "turn/start", { turn: 1 }, null, "inherited"),
      event(
        1,
        "user/message",
        {
          source: { kind: "user" },
          content: [{ type: "text", text: "Source history" }],
        },
        null,
        "inherited",
      ),
      event(
        2,
        "turn/end",
        { turn: 1, reason: { kind: "completed" } },
        null,
        "inherited",
      ),
    ];
    const records = sessionRecords(scope, [
      ...prefix,
      event(4, "turn/start", { turn: 2 }, "fork-task"),
      event(
        5,
        "turn/end",
        { turn: 2, reason: { kind: "completed" } },
        "fork-task",
      ),
    ]);

    expect(
      records
        .filter((item) => item.taskId === null)
        .flatMap((item) => item.events)
        .sort((a, b) => a.seq - b.seq),
    ).toEqual(prefix);
    expect(records.filter((item) => item.taskId === "fork-task")).toHaveLength(
      1,
    );
    expect(records[0].id).toBe(`${scope}:0`);
  });

  it("labels continued question replies as human answers without creating another Task", () => {
    const answer = event(20, "user/message", {
      source: {
        kind: "user-question-reply",
        callId: "question-call",
        outcome: "answered",
      },
      content: [{ type: "text", text: "Use the blue option." }],
    });
    const [record] = sessionRecords(scope, [answer]);

    expect(record).toMatchObject({
      name: "user/message · source.kind: user-question-reply",
      taskId: "task-a",
      id: `${scope}:20`,
    });
    expect(record.events).toEqual([answer]);
    expect(recordSummary(record)).toBe("Use the blue option.");
  });

  it("only previews actual message or tool content rather than structural explanations", () => {
    const records = sessionRecords(scope, [
      event(0, "turn/start", { turn: 4 }),
      event(1, "step/start", { step: 3 }),
      event(2, "tool/call", {
        name: "custom_tool",
        callId: "custom",
        arguments: { limit: 3 },
      }),
      event(3, "assistant/message", { content: [] }),
      event(4, "llm/retry", { attempt: 1 }),
      event(5, "custom/record", { value: true }),
    ]);
    expect(records.map(recordSummary)).toEqual(["", "", "", "", "", ""]);
  });

  it("does not collide when legacy and native storage have the same physical Session ID", () => {
    const events = [
      event(4, "turn/start", { turn: 1 }),
      event(5, "step/start", { turn: 1, step: 1 }),
    ];
    const native = sessionRecords("native:conversation:same-id", events);
    const legacy = sessionRecords("legacy:conversation:same-id", events);
    const otherConversation = sessionRecords(
      "native:other-conversation:same-id",
      events,
    );

    expect(
      new Set(
        [...native, ...legacy, ...otherConversation].map((item) => item.id),
      ).size,
    ).toBe(6);
    expect(native[1].parentId).toBe(native[0].id);
    expect(legacy[1].parentId).toBe(legacy[0].id);
    expect(otherConversation[1].parentId).toBe(otherConversation[0].id);
  });

  it("preserves the selected span identity when later pages close it with a truthful native reason", () => {
    const initial = [
      event(50, "turn/start", { turn: 23 }),
      event(51, "step/start", { turn: 23, step: 1 }),
      event(52, "tool/call", {
        turn: 23,
        step: 1,
        name: "bash",
        callId: "waiting",
        arguments: '{"command":"echo pending"}',
      }),
    ];
    const partial = sessionRecords(scope, initial);
    expect(partial.map((item) => item.state)).toEqual(["open", "open", "open"]);
    expect(partial.map((item) => item.end)).toEqual([null, null, null]);

    const complete = sessionRecords(scope, [
      ...initial,
      initial[2],
      event(53, "tool/result", {
        turn: 23,
        step: 1,
        message: toolResult("waiting", "Returned before failure"),
      }),
      event(54, "step/end", { turn: 23, step: 1 }),
      event(55, "turn/end", { turn: 23, reason: { kind: "error" } }),
    ]);
    expect(complete.map((item) => item.id)).toEqual(
      partial.map((item) => item.id),
    );
    expect(complete[0]).toMatchObject({ state: "error", label: "执行错误" });
    expect(complete[1]).toMatchObject({ state: "complete", label: "已结束" });
    expect(complete[2]).toMatchObject({ state: "complete", label: "已返回" });
    expect(complete[2].events.map((item) => item.seq)).toEqual([52, 53]);
    expect(partial[0].state).toBe("open");
  });
});

describe("platform Task boundaries", () => {
  it("uses physical starts rather than ordinal or Turn numbers and retains hidden positions", () => {
    const first = task("first", 7, 30, 40);
    const hidden = task("hidden", 8, 50, 70, {
      management_hidden: true,
      prompt: "",
    });
    const last = task("last", 9, 80, 90);
    const queued = task("accepted", 10, null, null, {
      status: "accepted",
      finished_at: null,
    });
    const tasks = [queued, last, first, hidden];

    expect(nextTaskBoundary(tasks, first)).toBe(50);
    expect(nextTaskBoundary(tasks, hidden)).toBe(80);
    expect(nextTaskBoundary(tasks, last)).toBe(Infinity);
    expect(previousBoundary(tasks, hidden)).toBe(50);
    expect(previousBoundary(tasks, queued)).toBe(90);
    expect(nextTaskBoundary(tasks, queued)).toBe(0);
    expect(hidden.ordinal).toBe(8);
  });

  it("gives an undispatched first Task an empty current range without inventing a Turn", () => {
    const queued = task("first", 1, null, 0, {
      status: "cancelled",
      finished_at: null,
    });
    expect(previousBoundary([queued], queued)).toBe(0);
    expect(nextTaskBoundary([queued], queued)).toBe(0);
    expect(sessionRecords(scope, [])).toEqual([]);
  });
});

it("distinguishes a live result wait from a running tool and a partial history", () => {
  for (const name of ["wait_for_tasks", "get_task_result", "read"]) {
    const [item] = sessionRecords(scope, [
      event(1, "tool/call", { name, callId: "one" }),
    ]);
    expect(recordCaption(item, false, true)).toBe(
      name === "read" ? "执行中" : "等待中",
    );
    expect(recordCaption(item, true, true)).toBe("还有后续记录");
    expect(recordCaption(item, false, false)).toBe("未记录结束");
  }
});
