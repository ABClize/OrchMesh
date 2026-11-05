import { Button } from "@/components/ui/button";
import { ChevronDown } from "lucide-react";
import { MarkdownContent } from "@/components/markdown-content";
import { ObservationStatus } from "./ObservationStatus";
import { SessionRecordDetail } from "./SessionRecordDetail";
import { formatTime, isActive, type AgentGraph, type Call } from "./model";
import {
  latestTaskReply,
  recordedDuration,
  taskDuration,
} from "./relationDetailsModel";
import type { ExecutionSpan } from "./traceModel";
import type { TraceHistory } from "./useTraceHistory";

function HistoryNotice({
  history,
  pending,
  onRetry,
}: {
  history?: TraceHistory;
  pending: boolean;
  onRetry?: () => void;
}) {
  if (history?.error)
    return (
      <div className="flex flex-col items-start gap-2">
        <p role="alert">记录读取失败：{history.error}</p>
        {onRetry && (
          <Button variant="outline" size="sm" onClick={onRetry}>
            重试读取
          </Button>
        )}
      </div>
    );
  return (
    <p className="text-muted-foreground" role={pending ? "status" : undefined}>
      {pending ? "正在读取执行记录…" : "暂无可显示的执行记录。"}
    </p>
  );
}

export function RelationTaskContent({
  call,
  label,
  history,
  pending,
  onRetry,
  open,
}: {
  call: Call;
  label: string;
  history?: TraceHistory;
  pending: boolean;
  onRetry?: () => void;
  open: boolean;
}) {
  const duration = taskDuration(call);
  const reply = latestTaskReply(call, history);
  return (
    <details className="relation-map-task-content" open={open || undefined}>
      <summary>
        <span className="relation-map-task-title">
          {label} · {call.name}
          <ChevronDown size={12} aria-hidden="true" />
        </span>
        <span className="relation-map-duration">
          {duration
            ? `总用时 ${duration}`
            : isActive(call.status)
              ? "尚未结束"
              : "耗时未记录"}
        </span>
      </summary>
      <div className="relation-map-content-body">
        <div className="relation-map-content-meta">
          <ObservationStatus activity={call.activity} />
          <time dateTime={call.created_at}>{formatTime(call.created_at)}</time>
        </div>
        <section aria-label="任务输入">
          <h5>任务内容</h5>
          <p className="whitespace-pre-wrap wrap-anywhere">{call.prompt}</p>
        </section>
        {call.error && (
          <p role="alert" className="text-destructive">
            {call.error}
          </p>
        )}
        <section aria-label="任务回复">
          <h5>最新回复</h5>
          {reply ? (
            <div className="session-markdown">
              <MarkdownContent text={reply} />
            </div>
          ) : (
            <HistoryNotice
              history={history}
              pending={pending}
              onRetry={onRetry}
            />
          )}
          {reply && (history?.loading || history?.error) && (
            <HistoryNotice
              history={history}
              pending={pending}
              onRetry={onRetry}
            />
          )}
        </section>
      </div>
    </details>
  );
}

export function RelationMcpContent({
  call,
  index,
  name,
  span,
  history,
  pending,
  onRetry,
}: {
  call: NonNullable<AgentGraph["mcp_calls"]>[number];
  index: number;
  name: string;
  span?: ExecutionSpan;
  history?: TraceHistory;
  pending: boolean;
  onRetry?: () => void;
}) {
  const duration = recordedDuration(span?.start ?? null, span?.end ?? null);
  return (
    <details className="relation-map-task-content">
      <summary>
        <span className="relation-map-task-title">
          第 {index + 1} 次 · {name}
          <ChevronDown size={12} aria-hidden="true" />
        </span>
        <span className="relation-map-duration">
          {duration
            ? `用时 ${duration}`
            : call.status === "executing"
              ? "尚未结束"
              : "耗时未记录"}
        </span>
      </summary>
      <div className="relation-map-content-body">
        <div className="relation-map-content-meta">
          <ObservationStatus activity={call.status} />
          {span?.start !== null && span?.start !== undefined && (
            <time>{formatTime(span.start)}</time>
          )}
        </div>
        {span ? (
          <SessionRecordDetail
            item={span}
            hasMore={!history?.settled}
            labels="friendly"
          />
        ) : (
          <HistoryNotice
            history={history}
            pending={pending}
            onRetry={onRetry}
          />
        )}
        {span && history?.error && (
          <HistoryNotice
            history={history}
            pending={pending}
            onRetry={onRetry}
          />
        )}
      </div>
    </details>
  );
}
