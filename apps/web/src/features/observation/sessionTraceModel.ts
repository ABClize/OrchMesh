import type { components } from "@/lib/api-schema";
import { executionSpans, spanTaskIds, type ExecutionSpan } from "./traceModel";
import { record } from "./model";

export type SessionHistory = components["schemas"]["SessionTrace"];
export type NativeEvent = components["schemas"]["SessionTraceEvent"];
export type SessionTask = components["schemas"]["SessionTraceTask"];
export type SessionRecord = Omit<ExecutionSpan, "events"> & {
  events: NativeEvent[];
  taskId: string | null;
};

export function contentText(value: unknown): string {
  if (typeof value === "string") return value;
  if (Array.isArray(value))
    return value.map(contentText).filter(Boolean).join("\n");
  const item = record(value);
  if (typeof item.text === "string") return item.text;
  if (typeof item.thinking === "string") return item.thinking;
  if (item.content) return contentText(item.content);
  return "";
}

export function toolArguments(value: unknown): Record<string, unknown> {
  if (typeof value !== "string") return record(value);
  try {
    return record(JSON.parse(value));
  } catch {
    return { arguments: value };
  }
}

export function sessionRecords(
  sessionId: string,
  events: NativeEvent[],
): SessionRecord[] {
  const originals = new Map(events.map((event) => [event.seq, event]));
  const spans = executionSpans(
    events.map((event) => ({
      ...event,
      id: `${sessionId}:${event.seq}`,
      task_id: event.task_id ?? `session:${sessionId}`,
    })),
  );
  const identities = new Map(
    spans.map((span) => [span.id, `${sessionId}:${span.events[0].seq}`]),
  );
  return spans.map((span) => {
    const first = span.events[0];
    return {
      ...span,
      id: identities.get(span.id)!,
      parentId: span.parentId ? (identities.get(span.parentId) ?? null) : null,
      events: span.events.flatMap((event) => {
        const original = originals.get(event.seq);
        return original ? [original] : [];
      }),
      taskId: originals.get(first.seq)?.task_id ?? null,
    };
  });
}

export function recordTaskIds(item: SessionRecord | ExecutionSpan): string[] {
  return spanTaskIds({
    ...item,
    events: item.events.map((event) => ({
      ...event,
      id: String(event.seq),
      task_id: event.task_id ?? "context",
    })),
  });
}

export function recordSummary(item: SessionRecord | ExecutionSpan): string {
  const call = item.events.find((event) => event.type === "tool/call");
  if (call) {
    const args = toolArguments(call.data.arguments);
    const preview =
      args.command ?? args.path ?? args.query ?? args.task ?? args.url;
    return typeof preview === "string" ? preview : "";
  }
  const message = item.events.find((event) =>
    ["assistant/message", "user/message"].includes(event.type),
  );
  if (message) return contentText(message.data.message ?? message.data);
  return "";
}

export function previousBoundary(
  tasks: SessionTask[],
  task: SessionTask,
): number {
  if (task.start_seq !== null) return task.start_seq;
  return Math.max(
    0,
    ...tasks
      .filter((item) => item.ordinal < task.ordinal)
      .map((item) => item.end_seq ?? 0),
  );
}

export function nextTaskBoundary(
  tasks: SessionTask[],
  task: SessionTask,
): number {
  const start = task.start_seq;
  if (start === null) return 0;
  return Math.min(
    Infinity,
    ...tasks
      .filter(
        (item) =>
          item.id !== task.id &&
          item.start_seq !== null &&
          item.start_seq > start,
      )
      .map((item) => item.start_seq!),
  );
}
