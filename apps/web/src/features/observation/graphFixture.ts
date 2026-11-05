import type { AgentGraph, Call } from "./model";

export const call = (
  id: string,
  root: string,
  status: string,
  version: string,
): Call => ({
  id,
  root_id: root,
  parent_id: id === root ? null : root,
  conversation_id: "c",
  session_id: id === root ? "main-session" : "child-session",
  session_legacy: false,
  agent_id: "agent",
  version_id: version,
  name: `name-${id}`,
  prompt: id,
  status,
  activity: status,
  worker_attached: false,
  created_at: "2026-10-27T00:00:00Z",
  error: null,
  sandbox_requested: false,
  revision: 1,
});
export const fixture: AgentGraph = {
  calls: [
    call("r1", "r1", "completed", "v1"),
    call("child", "r1", "failed", "v2"),
    call("r2", "r2", "running", "draft:agent"),
  ],
  nodes: [
    {
      id: "opaque-node",
      agent_id: "agent",
      name: "latest",
      version_ids: ["v1", "v2", "draft:agent"],
      task_ids: ["r1", "child", "r2"],
      call_count: 3,
      active_count: 1,
      status_counts: { completed: 1, failed: 1, running: 1 },
      activity_counts: { completed: 1, failed: 1, running: 1 },
    },
  ],
  edges: [
    {
      id: "opaque-edge",
      source: "opaque-node",
      target: "opaque-node",
      kind: "call",
      task_ids: ["child"],
      call_count: 1,
      active_count: 0,
      status_counts: { failed: 1 },
    },
  ],
};
