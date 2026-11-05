import { durationLabel } from "@/components/trace-waterfall/TraceWaterfall";
import { record, type Call, type ObservedEvent } from "./model";
import { contentText } from "./sessionTraceModel";
import { executionSpans, type ExecutionSpan } from "./traceModel";
import type { TraceHistory } from "./useTraceHistory";

export function recordedDuration(start: number | null, end: number | null) {
  return start !== null &&
    end !== null &&
    Number.isFinite(start) &&
    Number.isFinite(end) &&
    end >= start
    ? durationLabel(end - start)
    : null;
}

export function taskDuration(call: Call) {
  return recordedDuration(
    Date.parse(call.created_at),
    call.finished_at ? Date.parse(call.finished_at) : null,
  );
}

export function latestTaskReply(call: Call, history?: TraceHistory) {
  const event = history?.events
    .filter(
      (event) =>
        event.task_id === call.id && event.type === "assistant/message",
    )
    .toSorted((a, b) => a.seq - b.seq)
    .at(-1);
  return contentText(event?.data.message ?? event?.data);
}

/** Match the observer's task + native call identity, never names or list order. */
export function mcpRecordMap(
  calls: Call[],
  histories?: Record<string, TraceHistory>,
) {
  const records = new Map<string, ExecutionSpan>();
  for (const call of calls) {
    const events: ObservedEvent[] =
      histories?.[call.id]?.events.filter(
        (event) => event.task_id === call.id,
      ) ?? [];
    for (const span of executionSpans(events)) {
      const event = span.events.find((event) => event.type === "tool/call");
      const callId = record(event?.data).callId;
      if (typeof callId === "string") records.set(`${call.id}:${callId}`, span);
    }
  }
  return records;
}
