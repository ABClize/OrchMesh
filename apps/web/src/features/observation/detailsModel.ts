import type { Call } from "./model";
import type { SessionHistory } from "./sessionTraceModel";

export function orderedRequests(
  calls: Call[],
  metadata?: SessionHistory | null,
) {
  const orders = new Map(
    metadata?.tasks.map((task) => [task.id, task.ordinal]) ?? [],
  );
  return calls
    .filter((call) => !call.parent_id)
    .toSorted((a, b) => {
      const first = orders.get(a.id),
        second = orders.get(b.id);
      if (
        !a.session_legacy &&
        !b.session_legacy &&
        a.session_id === b.session_id &&
        first !== undefined &&
        second !== undefined
      )
        return first - second;
      return (
        a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id)
      );
    });
}

export function requestLabel(call: Call, metadata?: SessionHistory | null) {
  if (call.parent_id) return "协作任务";
  if (call.session_legacy) return "历史请求";
  const task = metadata?.tasks.find((task) => task.id === call.id);
  return task ? `请求 ${task.ordinal}` : "请求";
}

export function nativeRecordId(
  call: Call,
  seq: number,
  session?: SessionHistory | null,
) {
  return `${(session?.legacy ?? call.session_legacy) ? "legacy" : "native"}:${call.conversation_id}:${session?.session_id ?? call.session_id ?? call.id}:${seq}`;
}

export function toolRecordId(
  call: Call,
  session: SessionHistory | null,
  toolCallId: string,
) {
  const event = session?.events.find(
    (event) => event.type === "tool/call" && event.data.callId === toolCallId,
  );
  return event ? nativeRecordId(call, event.seq, session) : undefined;
}

export function requestPreview(call: Call) {
  const prompt = (call.prompt || call.name).replace(/\s+/g, " ").trim();
  const characters = Array.from(prompt);
  return characters.slice(0, 55).join("") + (characters.length > 55 ? "…" : "");
}
