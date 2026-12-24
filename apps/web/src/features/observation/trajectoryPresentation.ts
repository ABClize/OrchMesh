import { isWaitingTool } from "@/lib/toolLabels";
import { record } from "./model";
import type { SessionRecord } from "./sessionTraceModel";

function redundantAssistantReply(
  item: SessionRecord,
  toolCallIds: ReadonlySet<string>,
): boolean {
  if (item.state !== "complete" || !item.events.length) return false;
  return item.events.every((event) => {
    if (event.type !== "assistant/message") return false;
    const message = record(event.data.message ?? event.data);
    if (
      event.data.interrupted === true ||
      message.interrupted === true ||
      event.data.isError === true ||
      message.isError === true
    )
      return false;
    const content = message.content;
    if (typeof content === "string") return !content.trim();
    return (
      Array.isArray(content) &&
      content.every((part) => {
        const block = record(part);
        if (block.type === "toolCall" || block.type === "tool-call")
          return (
            typeof block.id === "string" &&
            block.id.length > 0 &&
            toolCallIds.has(block.id)
          );
        return (
          block.type === "text" &&
          typeof block.text === "string" &&
          !block.text.trim()
        );
      })
    );
  });
}

export function visibleSessionRecords(
  records: SessionRecord[],
  selectedId: string | null = null,
) {
  const toolCallIds = new Set<string>();
  for (const item of records)
    for (const event of item.events)
      if (event.type === "tool/call" && typeof event.data.callId === "string")
        toolCallIds.add(event.data.callId);
  return records.filter(
    (item) =>
      item.id === selectedId || !redundantAssistantReply(item, toolCallIds),
  );
}

export function recordCaption(
  item: SessionRecord,
  hasMore: boolean,
  live: boolean,
) {
  if (
    item.state === "complete" &&
    (item.label === "已记录" ||
      (item.kind === "step" && item.label === "已结束"))
  )
    return undefined;
  return (
    item.label ??
    (item.state === "open"
      ? hasMore
        ? "还有后续记录"
        : live
          ? isWaitingTool(item.name)
            ? "等待中"
            : "执行中"
          : "未记录结束"
      : item.state === "incomplete"
        ? "未完成"
        : item.state === "error"
          ? "执行失败"
          : undefined)
  );
}

export const recordElementId = (id: string) =>
  `execution-record-${encodeURIComponent(id)}`;

export const recordStatusTone = (item: SessionRecord, live = false) =>
  item.state === "error"
    ? "destructive"
    : item.state === "complete"
      ? "success"
      : item.state === "open" && live
        ? "info"
        : "warning";
