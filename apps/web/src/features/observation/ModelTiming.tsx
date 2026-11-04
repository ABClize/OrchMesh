import { durationLabel } from "@/components/trace-waterfall/TraceWaterfall";
import { modelMetrics, type ModelRecord } from "./ganttRecords";

/** Metrics describe recorded model output, never the tools that follow it. */
export function ModelTiming({ item }: { item: ModelRecord }) {
  const metrics = modelMetrics(item);
  const duration = (value: number | null) =>
    value === null || value < 0 ? "未记录" : durationLabel(value);
  return (
    <section aria-label="Model timing" className="flex flex-col gap-3">
      <dl className="grid grid-cols-2 gap-3 text-xs">
        {Object.entries({
          Duration: duration(
            item.start !== null && item.end !== null
              ? item.end - item.start
              : null,
          ),
          TTFT: duration(metrics.ttft),
          Decoding: duration(metrics.decoding),
          "Tokens/s": metrics.tokensPerSecond?.toFixed(1) ?? "未记录",
          ...(metrics.retries > 0 ? { Retries: metrics.retries } : {}),
          ...Object.fromEntries(
            [
              "inputTokens",
              "outputTokens",
              "cacheReadTokens",
              "cacheWriteTokens",
              "reasoningTokens",
              "totalTokens",
            ]
              .filter(
                (key) =>
                  ["inputTokens", "outputTokens"].includes(key) ||
                  metrics.usage[key] !== undefined,
              )
              .map((key) => [key, metrics.usage[key] ?? "未记录"]),
          ),
        }).map(([key, value]) => (
          <div key={key} className="min-w-0">
            <dt className="text-muted-foreground">{key}</dt>
            <dd className="font-mono tabular-nums">{String(value)}</dd>
          </div>
        ))}
      </dl>
      <p className="text-xs text-muted-foreground">
        TTFT 从模型步骤开始计算，包含输入整理与此前重试；后续工具执行不计入
        Duration。
      </p>
    </section>
  );
}
