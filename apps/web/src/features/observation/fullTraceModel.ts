import { buildForest } from "@/components/agent-tree/forest";
import { activityLabel, isActive, type Call } from "./model";
import { collaborationOperation, type ExecutionSpan } from "./traceModel";
import type { TraceHistory } from "./useTraceHistory";
import { ganttRecords } from "./ganttRecords";
export type CollaborationSpan = ExecutionSpan & {
  taskId: string;
  record?: ExecutionSpan;
};
const time = (value: string | null | undefined) => {
  const result = value ? Date.parse(value) : NaN;
  return Number.isFinite(result) ? result : null;
};

/** Lifecycle intervals have measured bounds, independent of model/tool duration. */
function lifecycleSpans(
  call: Call,
  history: TraceHistory | undefined,
  depth: number,
  input: ExecutionSpan | undefined,
): Record<"start" | "finish", CollaborationSpan[]> {
  const spans: Record<"start" | "finish", CollaborationSpan[]> = {
    start: [],
    finish: [],
  };
  if (!history) return spans;
  const events = [...history.events]
    .filter((event) => event.task_id === call.id)
    .sort((a, b) => a.seq - b.seq);
  const start = time(call.created_at);
  const end = time(call.finished_at);
  const first = events[0];
  const last = events.at(-1);
  const add = (
    id: "start" | "finish",
    name: string,
    from: number,
    to: number,
    description: string,
    record?: ExecutionSpan,
  ) => {
    if (
      !Number.isFinite(from) ||
      !Number.isFinite(to) ||
      to < from ||
      (to === from && id === "finish") ||
      (start !== null && from < start) ||
      (end !== null && to > end)
    )
      return;
    spans[id].push({
      id: `${call.id}:lifecycle:${id}`,
      taskId: call.id,
      parentId: call.id,
      depth,
      kind: "lifecycle",
      name,
      start: from,
      end: to,
      state: "complete",
      label: "已记录",
      description,
      record,
      events: record?.events ?? [],
    });
  };
  if (start !== null && first?.type === "turn/start" && input?.start != null)
    add(
      "start",
      "创建任务",
      start,
      input.start,
      "从任务创建到第一条输入写入会话，合并等待、准备和输入接收；点击查看原始输入记录。",
      input,
    );
  if (
    end !== null &&
    !isActive(call.status) &&
    history.settled &&
    last?.type === "turn/end"
  )
    add(
      "finish",
      "结束处理",
      last.time,
      end,
      "执行轮次结束，到平台记录任务完成；这段时间未进一步细分。",
    );
  return spans;
}
/** Every agent remains visible; disclosure controls only its own execution records. */
export function collaborationSpans(
  calls: Call[],
  histories: Record<string, TraceHistory>,
  expanded: ReadonlySet<string>,
): CollaborationSpan[] {
  const forest = buildForest(
    calls.map((call) => ({ ...call, parentId: call.parent_id })),
  );
  const spans: CollaborationSpan[] = [];
  const visit = (items: typeof forest.roots, depth = 0) => {
    for (const call of items) {
      const active = isActive(call.status);
      spans.push({
        id: call.id,
        taskId: call.id,
        parentId: null,
        depth,
        name: call.name,
        kind: "agent",
        start: time(call.created_at),
        end: time(call.finished_at),
        state: active
          ? "open"
          : call.status === "failed"
            ? "error"
            : call.finished_at
              ? "complete"
              : "incomplete",
        label: `${activityLabel(call.activity)}${!active && !call.finished_at ? " · 结束时间未记录" : ""}`,
        running: call.activity === "executing",
        expandable: true,
        events: [],
      });
      if (expanded.has(call.id)) {
        const history = histories[call.id];
        const visibleRecords = ganttRecords(history?.events ?? []);
        const lifecycle = lifecycleSpans(
          call,
          history,
          depth + 1,
          visibleRecords.find((record) => record.kind === "input"),
        );
        // Platform intervals sit outside the native records and have no seq.
        spans.push(...lifecycle.start);
        const mergedInputId = lifecycle.start[0]?.record?.id;
        for (const record of visibleRecords) {
          if (record.id === mergedInputId) continue;
          const waiting = ["wait_for_tasks", "user_question"].includes(
            record.name,
          );
          const open = active && record.state === "open";
          spans.push({
            ...record,
            record,
            taskId: call.id,
            parentId: call.id,
            depth: depth + 1,
            state:
              !active && record.state === "open" ? "incomplete" : record.state,
            label:
              !active && record.state === "open"
                ? "结束时间未记录"
                : open && waiting
                  ? "等待中"
                  : record.label,
            running: open && !waiting && call.activity === "executing",
            name:
              record.name === "wait_for_tasks"
                ? (collaborationOperation(record)?.split(" · ")[0] ??
                  record.name)
                : record.name,
          });
        }
        spans.push(...lifecycle.finish);
        const notice = history?.error
          ? "记录读取失败，点击重试"
          : history?.loading || !history
            ? "正在读取执行记录…"
            : history.available === false
              ? "暂无可读取的执行记录"
              : !visibleRecords.length &&
                  !lifecycle.start.length &&
                  !lifecycle.finish.length
                ? "本次没有可显示的执行记录"
                : null;
        if (notice)
          spans.push({
            id: `${call.id}:notice`,
            taskId: call.id,
            parentId: call.id,
            name: notice,
            depth: depth + 1,
            kind: "notice",
            start: null,
            end: null,
            state: history?.error
              ? "error"
              : history?.loading || !history
                ? "open"
                : history.available === false
                  ? "incomplete"
                  : "complete",
            events: [],
            label: history?.error ? "读取失败" : "",
          });
      }
      visit(forest.children.get(call.id) ?? [], depth + 1);
    }
  };
  visit(forest.roots);
  return spans;
}
