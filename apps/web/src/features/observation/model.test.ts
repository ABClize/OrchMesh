import { expect, test } from "vitest";
import {
  scopeGraph,
  pendingDependencies,
  mergeHistory,
  activityLabel,
  type ObservedEvent,
} from "./model";
import { call, fixture } from "./graphFixture";
test("root scoping retains opaque identities, self edges and mixed status counts", () => {
  const graph = scopeGraph(fixture, "r1");
  expect(graph.nodes[0]).toMatchObject({
    id: "opaque-node",
    name: "name-child",
    call_count: 2,
    active_count: 0,
    version_ids: ["v1", "v2"],
    status_counts: { succeeded: 1, failed: 1 },
  });
  expect(graph.edges[0].task_ids).toEqual(["child"]);
  expect(scopeGraph(fixture, "r2").edges).toEqual([]);
  expect(scopeGraph(fixture, null)).toBe(fixture);
});
test("replayed history deduplicates, sorts and rejects events from another task", () => {
  const event = (task: string, seq: number): ObservedEvent => ({
    id: `${task}:${seq}`,
    task_id: task,
    seq,
    time: 0,
    type: "step/start",
    data: {},
  });
  expect(
    mergeHistory(
      [event("a", 2)],
      {
        events: [event("a", 2), event("b", 3), event("a", 1)],
        next_after: 8,
        has_more: false,
        log_available: true,
      },
      "a",
    ).map((e) => e.seq),
  ).toEqual([1, 2]);
  expect(activityLabel("waiting_sandbox")).toBe("等待沙盒名额");
  expect(activityLabel("saving")).toBe("保存结果中");
  expect(activityLabel("awaiting_capacity")).toBe("等待执行名额");
  expect(activityLabel("resuming_or_transitioning")).toBe("准备继续执行");
  expect(activityLabel("future-state")).toBe("状态待更新");
});

test("recorded completed dependencies are not shown as active waits", () => {
  const calls = [
    call("done", "r", "succeeded", "v"),
    call("active", "r", "running", "v"),
    call("failed", "r", "failed", "v"),
  ];
  const waiting_for = ["done", "active", "failed", "unknown"];
  expect(
    pendingDependencies({ activity: "waiting_user", waiting_for }, calls),
  ).toEqual([]);
  expect(
    pendingDependencies({ activity: "succeeded", waiting_for }, calls),
  ).toEqual([]);
  expect(
    pendingDependencies({ activity: "waiting_dependency", waiting_for }, calls),
  ).toEqual(["active", "unknown"]);
});
