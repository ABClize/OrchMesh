import { expect, test } from "vitest";
import { collaborationSpans } from "./fullTraceModel";
import type { Call, ObservedEvent } from "./model";
const root: Call = {
  id: "root",
  kind: "chat",
  parent_id: null,
  root_id: "root",
  conversation_id: "c",
  session_id: "session",
  session_legacy: false,
  agent_id: null,
  version_id: null,
  name: "Agent",
  prompt: "",
  status: "running",
  activity: "waiting_dependency",
  worker_attached: true,
  created_at: "2026-10-27T00:00:00Z",
  finished_at: null,
  error: null,
  sandbox_requested: false,
  revision: 1,
};
test("collapsed agents remain visible, with real lifecycle boundaries and per-agent activity", () => {
  const spans = collaborationSpans(
    [
      root,
      {
        ...root,
        id: "child",
        kind: "child",
        parent_id: "root",
        activity: "executing",
        created_at: "2026-10-27T00:00:02Z",
      },
    ],
    {},
    new Set(),
  );
  expect(spans).toHaveLength(2);
  expect(spans.map((s) => s.running)).toEqual([false, true]);
  expect(spans[1].start! - spans[0].start!).toBe(2000);
  expect(spans[1].parentId).toBeNull();
  expect(spans[1].depth).toBe(1);
});

test("task creation combines preparation through the first input without changing native model timing", () => {
  const start = Date.parse(root.created_at);
  const events: ObservedEvent[] = [
    {
      id: "root:47",
      task_id: "root",
      seq: 47,
      time: start + 1534,
      type: "turn/start",
      data: { turn: 5 },
    },
    {
      id: "root:49",
      task_id: "root",
      seq: 49,
      time: start + 1548,
      type: "step/start",
      data: { turn: 5, step: 1 },
    },
    {
      id: "root:51",
      task_id: "root",
      seq: 51,
      time: start + 1552,
      type: "user/message",
      data: { content: [{ type: "text", text: "input" }] },
    },
    {
      id: "root:53",
      task_id: "root",
      seq: 53,
      time: start + 4454,
      type: "assistant/message",
      data: { turn: 5, step: 1 },
    },
    {
      id: "root:60",
      task_id: "root",
      seq: 60,
      time: start + 4455,
      type: "turn/end",
      data: { turn: 5, reason: { kind: "completed" } },
    },
  ];
  const spans = collaborationSpans(
    [
      {
        ...root,
        status: "succeeded",
        activity: "succeeded",
        finished_at: new Date(start + 4925).toISOString(),
      },
    ],
    {
      root: {
        events,
        after: 60,
        available: true,
        loading: false,
        settled: true,
      },
    },
    new Set(["root"]),
  );
  expect(spans.find((span) => span.name === "创建任务")).toMatchObject({
    start,
    end: start + 1552,
    kind: "lifecycle",
    record: { events: [events[2]] },
  });
  expect(spans.map((span) => span.name)).toEqual([
    "Agent",
    "创建任务",
    "Model",
    "结束处理",
  ]);
  expect(spans.find((span) => span.kind === "model")).toMatchObject({
    start: start + 1548,
    end: start + 4454,
    events: [events[1], events[3]],
  });
  expect(spans.find((span) => span.name === "结束处理")).toMatchObject({
    start: start + 4455,
    end: start + 4925,
    kind: "lifecycle",
  });
});
test("only the first input is merged, including when it arrives on a later history page", () => {
  const start = Date.parse(root.created_at);
  const events: ObservedEvent[] = [
    {
      id: "root:1",
      task_id: "root",
      seq: 1,
      time: start + 10,
      type: "turn/start",
      data: { turn: 1 },
    },
    {
      id: "root:2",
      task_id: "root",
      seq: 2,
      time: start + 20,
      type: "step/start",
      data: { turn: 1, step: 1 },
    },
    {
      id: "root:3",
      task_id: "root",
      seq: 3,
      time: start + 30,
      type: "user/message",
      data: {},
    },
    {
      id: "root:4",
      task_id: "root",
      seq: 4,
      time: start + 40,
      type: "user/message",
      data: {},
    },
  ];
  const project = (loaded: ObservedEvent[]) =>
    collaborationSpans(
      [root],
      {
        root: {
          events: loaded,
          after: loaded.at(-1)?.seq ?? -1,
          available: true,
          loading: true,
        },
      },
      new Set(["root"]),
    );
  expect(
    project(events.slice(0, 2)).some((span) => span.name === "创建任务"),
  ).toBe(false);
  const loaded = project(events);
  expect(loaded.filter((span) => span.name === "创建任务")).toHaveLength(1);
  expect(
    loaded.find((span) => span.name === "创建任务")?.record?.events[0].seq,
  ).toBe(3);
  expect(
    loaded
      .filter((span) => span.kind === "input")
      .map((span) => span.events[0].seq),
  ).toEqual([4]);
});
test.each([NaN, -1, 3000])(
  "invalid input time (%s) is not merged into a fabricated creation interval",
  (offset) => {
    const start = Date.parse(root.created_at);
    const input: ObservedEvent = {
      id: "root:2",
      task_id: "root",
      seq: 2,
      time: start + offset,
      type: "user/message",
      data: {},
    };
    const spans = collaborationSpans(
      [
        {
          ...root,
          status: "succeeded",
          finished_at: new Date(start + 2000).toISOString(),
        },
      ],
      {
        root: {
          events: [
            {
              ...input,
              id: "root:1",
              seq: 1,
              time: start + 10,
              type: "turn/start",
            },
            input,
          ],
          after: 2,
          available: true,
          loading: false,
          settled: true,
        },
      },
      new Set(["root"]),
    );
    expect(spans.some((span) => span.name === "创建任务")).toBe(false);
    expect(spans.find((span) => span.kind === "input")?.events).toEqual([
      input,
    ]);
  },
);
test("the complete chart preserves native sequence even when event times go backwards", () => {
  const start = Date.parse(root.created_at);
  const events: ObservedEvent[] = [
    {
      id: "root:1",
      task_id: "root",
      seq: 1,
      time: start + 300,
      type: "step/start",
      data: { turn: 1, step: 1 },
    },
    {
      id: "root:2",
      task_id: "root",
      seq: 2,
      time: start + 100,
      type: "user/message",
      data: {},
    },
  ];
  const spans = collaborationSpans(
    [root],
    {
      root: {
        events: events.toReversed(),
        after: 2,
        available: true,
        loading: false,
      },
    },
    new Set(["root"]),
  );
  expect(spans.slice(1).map((span) => span.events[0].seq)).toEqual([1, 2]);
  expect(spans.slice(1).map((span) => span.start)).toEqual([
    start + 300,
    start + 100,
  ]);
});
test.each([
  { first: "step/start", settled: true, missing: true, offset: 100 },
  { first: "step/start", settled: false, missing: false, offset: 100 },
  { first: "turn/start", settled: true, missing: false, offset: 3000 },
])(
  "missing, partial and out-of-range records do not invent lifecycle intervals ($first/$settled/$offset)",
  ({ first, settled, missing, offset }) => {
    const start = Date.parse(root.created_at);
    const spans = collaborationSpans(
      [
        {
          ...root,
          status: "succeeded",
          activity: "succeeded",
          finished_at: missing ? null : new Date(start + 2000).toISOString(),
        },
      ],
      {
        root: {
          events: [
            {
              id: "root:10",
              task_id: "root",
              seq: 10,
              time: start + offset,
              type: first,
              data: {},
            },
            {
              id: "root:11",
              task_id: "root",
              seq: 11,
              time: start + offset,
              type: "turn/end",
              data: {},
            },
          ],
          after: 11,
          available: true,
          loading: false,
          settled,
        },
      },
      new Set(["root"]),
    );
    expect(spans.filter((span) => span.kind === "lifecycle")).toEqual([]);
  },
);
test("agent labels show only names while task identity and real times remain distinct", () => {
  const calls: Call[] = [
    {
      ...root,
      id: "opaque-task-aaaaaa",
      prompt: "  检查\n  发布结果  ",
    },
    {
      ...root,
      id: "opaque-task-bbbbbb",
      prompt: "检查 发布结果",
      created_at: "2026-10-27T00:00:02Z",
    },
  ];
  const spans = collaborationSpans(calls, {}, new Set());
  expect(spans.map((span) => span.id)).toEqual(calls.map((call) => call.id));
  expect(spans.map((span) => span.taskId)).toEqual(
    calls.map((call) => call.id),
  );
  expect(spans.map((span) => span.start)).toEqual(
    calls.map((call) => Date.parse(call.created_at)),
  );
  expect(spans.map((span) => span.name)).toEqual(["Agent", "Agent"]);
});
test("expanded records retain task identity and wait semantics without fabricating historical ends", () => {
  const event: ObservedEvent = {
    id: "event",
    task_id: "root",
    seq: 1,
    time: Date.parse(root.created_at),
    type: "tool/call",
    data: {
      callId: "wait",
      name: "wait_for_tasks",
      arguments: '{"mode":"any"}',
    },
  };
  const spans = collaborationSpans(
    [root],
    { root: { events: [event], after: 1, available: true, loading: false } },
    new Set(["root"]),
  );
  expect(spans[1].name).toBe("等待任意一个任务完成");
  expect(spans[1].label).toBe("等待中");
  expect(spans[1].record?.name).toBe("wait_for_tasks");
  const single = collaborationSpans(
    [root],
    {
      root: {
        events: [
          { ...event, data: { ...event.data, name: "get_task_result" } },
        ],
        after: 1,
        available: true,
        loading: false,
      },
    },
    new Set(["root"]),
  );
  expect(single[1]).toMatchObject({
    name: "等待并领取结果",
    label: "等待中",
    record: { name: "get_task_result" },
  });
  const old = collaborationSpans(
    [{ ...root, status: "succeeded", activity: "succeeded" }],
    {},
    new Set(),
  );
  expect(old[0].end).toBeNull();
  expect(old[0].label).toContain("结束时间未记录");
  const done = collaborationSpans(
    [
      {
        ...root,
        status: "failed",
        activity: "failed",
        finished_at: "2026-10-27T00:00:05Z",
      },
    ],
    {},
    new Set(),
  );
  expect(done[0].end! - done[0].start!).toBe(5000);
  expect(done[0].state).toBe("error");
});
