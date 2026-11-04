import { record, type ObservedEvent } from "./model";
import { executionSpans, type ExecutionSpan } from "./traceModel";

export type ModelMetrics = {
  firstTokenTime: number | null;
  ttft: number | null;
  decoding: number | null;
  outputTokens: number | null;
  tokensPerSecond: number | null;
  retries: number;
  usage: Record<string, unknown>;
};
export type ModelRecord = Pick<ExecutionSpan, "start" | "end"> & {
  events: Pick<ObservedEvent, "type" | "data">[];
};
const finite = (value: unknown): number | null =>
  typeof value === "number" && Number.isFinite(value) ? value : null;

/** DSH TTFT begins at step/start and includes earlier attempts in that request. */
export function modelMetrics(span: ModelRecord): ModelMetrics {
  const firsts = span.events.flatMap((event) => {
    const value = finite(record(event.data.timing).firstTokenTime);
    return value === null ? [] : [value];
  });
  const first = firsts.length ? Math.min(...firsts) : null;
  const firstTokenTime =
    first !== null &&
    (span.start === null || first >= span.start) &&
    (span.end === null || first <= span.end)
      ? first
      : null;
  const message = span.events.findLast(
    (event) => event.type === "assistant/message",
  );
  const usage = record(message?.data.usage);
  const outputTokens = finite(usage.outputTokens);
  const decoding =
    firstTokenTime !== null && span.end !== null
      ? span.end - firstTokenTime
      : null;
  return {
    firstTokenTime,
    ttft:
      firstTokenTime !== null && span.start !== null
        ? firstTokenTime - span.start
        : null,
    decoding,
    outputTokens,
    tokensPerSecond:
      decoding !== null && decoding > 0 && outputTokens !== null
        ? (outputTokens * 1000) / decoding
        : null,
    retries: span.events.filter((event) => event.type === "llm/retry").length,
    usage,
  };
}

/** Chart records have no structural rows. Tools keep their original call identity. */
export function ganttRecords(events: ObservedEvent[]): ExecutionSpan[] {
  const ordered = [
    ...new Map(events.map((event) => [event.seq, event])).values(),
  ].sort((a, b) => a.seq - b.seq);
  const records = executionSpans(ordered).filter(
    (span) => span.kind === "tool" || span.events[0].type === "user/message",
  );
  for (const span of records)
    if (span.kind !== "tool") {
      span.kind = "input";
      span.name = "Input";
      span.description = "输入写入会话的记录时间，不是用户点击发送的时间。";
    }
  const models = new Map<string, ExecutionSpan>();
  for (const event of ordered) {
    if (
      ![
        "step/start",
        "step/end",
        "assistant/message",
        "assistant/attempt",
        "llm/retry",
        "llm/retry-started",
      ].includes(event.type)
    )
      continue;
    const key = `${event.task_id}:${event.data.turn}:${event.data.step}`;
    let span = models.get(key);
    if (!span) {
      span = {
        id: `${event.task_id}:${event.seq}:model`,
        parentId: null,
        name: "Model",
        kind: "model",
        start: null,
        end: null,
        state: "open",
        events: [],
      };
      models.set(key, span);
      records.push(span);
    }
    span.events.push(event);
    if (event.type === "step/start") span.start = finite(event.time);
    if (
      event.type === "assistant/message" ||
      event.type === "assistant/attempt"
    ) {
      span.end = finite(event.time);
      const reason = record(event.data.timing).finishReason;
      span.state =
        reason === "error" || reason === "max-tokens"
          ? "error"
          : reason === "aborted" ||
              event.data.interrupted === true ||
              event.type === "assistant/attempt"
            ? "incomplete"
            : "complete";
    }
    if (event.type === "llm/retry" || event.type === "llm/retry-started") {
      span.end = null;
      span.state = "open";
    }
    if (event.type === "step/end" && span.end === null)
      span.state = "incomplete";
  }
  return records
    .sort((a, b) => a.events[0].seq - b.events[0].seq)
    .map((span) => {
      if (span.kind === "model") {
        span.description =
          "从 DSH 步骤开始，到回复记录完成，包含输入整理与重试等待；并非模型网络请求的精确耗时，后续工具执行单独计时。";
        span.firstTokenTime = modelMetrics(span).firstTokenTime;
        span.label =
          span.state === "error"
            ? "失败"
            : span.state === "incomplete"
              ? "记录不完整"
              : span.state === "open"
                ? "生成中"
                : "已完成";
      }
      return span;
    });
}
