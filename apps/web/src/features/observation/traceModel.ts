import { record, type ObservedEvent } from "./model";
import { isCollaborationTool, toolLabel } from "@/lib/toolLabels";
import type { TraceSpan } from "@/components/trace-waterfall/TraceWaterfall";
export type ExecutionSpan = TraceSpan & { events: ObservedEvent[] };
const unknownResult = { state: "incomplete", label: "结果未知" } as const;

/** Native Turn closure is not synonymous with successful completion. */
function turnOutcome(
  data: Record<string, unknown>,
): Pick<ExecutionSpan, "state" | "label"> {
  switch (record(data.reason).kind) {
    case "deferred":
      return { state: "complete", label: "已收到等待结果" };
    case "completed":
      return { state: "complete", label: "已完成" };
    case "error":
      return { state: "error", label: "执行错误" };
    case "max-tokens":
      return { state: "error", label: "达到输出上限" };
    case "aborted":
      return { state: "incomplete", label: "已停止" };
    case "interrupted":
      return { state: "incomplete", label: "执行中断" };
    case "blocked":
      return { state: "incomplete", label: "执行被阻止" };
    case "forked":
      return { state: "incomplete", label: "已在分支处截断" };
    default:
      return { state: "incomplete", label: "结束原因未记录" };
  }
}
/** Trust the projected result. Older recordings keep a shell exit marker. */
export function toolResultFailed(name: string, data: Record<string, unknown>) {
  const message = record(data.message);
  if (message.isError === true) return true;
  if (name === "run_command" && Array.isArray(message.content)) {
    return message.content.some((part) => {
      const item = record(part);
      if (item.type !== "text" || typeof item.text !== "string") return false;
      try {
        const result = record(JSON.parse(item.text));
        return (
          result.unknown === true ||
          !!result.error ||
          (typeof result.exit_code === "number" && result.exit_code !== 0)
        );
      } catch {
        return false;
      }
    });
  }
  if (!["bash", "pwsh"].includes(name) || !Array.isArray(message.content))
    return false;
  return message.content.some((part) => {
    const item = record(part);
    if (item.type !== "text" || typeof item.text !== "string") return false;
    const exit = /\n\[exit code: (\d+)\]$/.exec(item.text);
    return (
      (exit !== null && Number(exit[1]) !== 0) ||
      /\n\[killed by signal: [^\]\n]+\]$/.test(item.text)
    );
  });
}
/** Pair persisted events by call identity, never by tool name or arrival time. */
export function executionSpans(events: ObservedEvent[]): ExecutionSpan[] {
  const spans: ExecutionSpan[] = [];
  const open = new Map<string, ExecutionSpan>();
  let turn: ExecutionSpan | undefined;
  let step: ExecutionSpan | undefined;
  const unique = new Map(events.map((e) => [`${e.task_id}:${e.seq}`, e]));
  for (const event of [...unique.values()].sort((a, b) => a.seq - b.seq)) {
    const time = new Date(event.time).getTime();
    const timestamp = Number.isFinite(time) ? time : null;
    const kind = event.type.split("/")[0];
    const result = event.type === "tool/result";
    const message = record(event.data.message);
    const callId = result ? record(message.source).callId : event.data.callId;
    const key = kind === "tool" ? `tool:${String(callId)}` : kind;
    const ending = event.type.endsWith("/end") || result;
    const matched =
      ending && (kind !== "tool" || typeof callId === "string")
        ? open.get(key)
        : undefined;
    if (matched) {
      matched.end = timestamp;
      matched.events.push(event);
      if (kind === "turn") Object.assign(matched, turnOutcome(event.data));
      else if (kind === "step") {
        matched.state = "complete";
        matched.label = "已结束";
      } else if (message.isUnknown === true)
        Object.assign(matched, unknownResult);
      else {
        matched.state = toolResultFailed(matched.name, event.data)
          ? "error"
          : "complete";
        matched.label = matched.state === "error" ? "工具失败" : "已返回";
      }
      open.delete(key);
      if (kind === "turn") {
        turn = undefined;
        step = undefined;
        open.delete("step");
      }
      if (kind === "step") step = undefined;
      continue;
    }
    const starts =
      event.type === "turn/start" ||
      event.type === "step/start" ||
      event.type === "tool/call";
    const span: ExecutionSpan = {
      id: `${event.task_id}:${event.seq}`,
      parentId: kind === "turn" ? null : ((step ?? turn)?.id ?? null),
      name:
        event.type === "turn/start"
          ? `turn: ${event.data.turn ?? "—"}`
          : event.type === "step/start"
            ? `step: ${event.data.step ?? "—"}`
            : event.type === "tool/call"
              ? String(event.data.name ?? event.type)
              : event.type === "user/message" &&
                  record(event.data.source).kind === "user-question-reply"
                ? "user/message · source.kind: user-question-reply"
                : event.type,
      kind: starts ? kind : "event",
      start: timestamp,
      end: starts ? null : timestamp,
      state: starts ? "open" : message.isError === true ? "error" : "complete",
      events: [event],
    };
    if (event.type === "assistant/message" && event.data.interrupted === true) {
      span.state = "incomplete";
      span.label = "输出中断";
    }
    if (result && message.isUnknown === true)
      Object.assign(span, unknownResult);
    if (event.type === "turn/end") Object.assign(span, turnOutcome(event.data));
    if (kind === "step") span.parentId = turn?.id ?? null;
    spans.push(span);
    if (starts) {
      if (kind !== "tool" || typeof callId === "string") open.set(key, span);
      if (kind === "turn") {
        turn = span;
        step = undefined;
      }
      if (kind === "step") step = span;
    }
  }
  // A closed ancestor bounds missing child results, but does not invent an end timestamp.
  const byId = new Map(spans.map((s) => [s.id, s]));
  for (const span of spans) {
    let parent = span.parentId ? byId.get(span.parentId) : undefined;
    while (parent) {
      if (span.state === "open" && parent.state !== "open")
        span.state = "incomplete";
      parent = parent.parentId ? byId.get(parent.parentId) : undefined;
    }
  }
  return spans;
}

/** Only platform delegation tool results carry navigable task references. */
export function spanTaskIds(span: ExecutionSpan): string[] {
  if (span.kind !== "tool" || !isCollaborationTool(span.name)) return [];
  const ids = new Set<string>();
  for (const event of span.events) {
    if (event.type !== "tool/result") continue;
    const content = record(event.data.message).content;
    if (!Array.isArray(content)) continue;
    for (const part of content) {
      const text = record(part).text;
      if (typeof text !== "string") continue;
      try {
        const value = record(JSON.parse(text));
        const results = Array.isArray(value.tasks) ? value.tasks : [value];
        for (const result of results) {
          const id = record(result).task_id;
          if (typeof id === "string" && id) ids.add(id);
        }
      } catch {
        /* Keep malformed results inspectable in the raw event details. */
      }
    }
  }
  return [...ids];
}

/** Explain the collaboration operation without mixing output into status records. */
export function collaborationOperation(span: ExecutionSpan): string | null {
  if (span.kind !== "tool" || !isCollaborationTool(span.name)) return null;
  if (span.name !== "wait_for_tasks") return toolLabel(span.name);
  const call = span.events.find((event) => event.type === "tool/call");
  try {
    const args =
      typeof call?.data.arguments === "string"
        ? record(JSON.parse(call.data.arguments))
        : record(call?.data.arguments);
    return args.mode === "any" ? "等待任意一个任务完成" : "等待全部任务完成";
  } catch {
    return "等待协作任务 · 参数见原始记录";
  }
}
