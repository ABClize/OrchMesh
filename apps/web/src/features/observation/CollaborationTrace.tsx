import { useState, type ReactNode } from "react";
import { TraceWaterfall } from "@/components/trace-waterfall/TraceWaterfall";
import { Button } from "@/components/ui/button";
import { type Call, isActive, countsLabel } from "./model";
import { collaborationSpans, type CollaborationSpan } from "./fullTraceModel";
import { useTraceHistory, type TraceHistory } from "./useTraceHistory";
export function CollaborationTrace({
  calls,
  live,
  onSelect,
  selectedId,
  renderSelection,
}: {
  calls: Call[];
  live: boolean;
  onSelect: (span: CollaborationSpan) => void;
  selectedId?: string | null;
  renderSelection?: (
    span: CollaborationSpan,
    history?: TraceHistory,
  ) => ReactNode;
}) {
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const { histories, retry } = useTraceHistory(calls, expanded);
  const spans = collaborationSpans(calls, histories, expanded);
  const selection = spans.find((span) => span.id === selectedId);
  return (
    <div className="collaboration-trace">
      {expanded.size > 0 && (
        <div className="flex items-center justify-end gap-3">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              const selected = spans.find((span) => span.id === selectedId);
              if (selected?.kind !== "agent" && selected) {
                const agent = spans.find((span) => span.id === selected.taskId);
                if (agent) onSelect(agent);
              }
              setExpanded(new Set());
            }}
          >
            收起详情
          </Button>
        </div>
      )}
      <TraceWaterfall
        spans={spans}
        live={live && calls.some((call) => isActive(call.status))}
        running={false}
        title="执行时间"
        statusLabel={
          live || !calls.some((call) => isActive(call.status))
            ? countsLabel(
                calls.reduce<Record<string, number>>((counts, call) => {
                  counts[call.activity] = (counts[call.activity] ?? 0) + 1;
                  return counts;
                }, {}),
              )
            : "状态同步暂停"
        }
        summary={
          <>
            <span>{calls.length} 个任务</span>
          </>
        }

        axisLabel="任务执行"
        labelForSpan={(span) => span.name}
        expandedIds={expanded}
        selectedId={selectedId}
        onToggle={(id) => {
          if (expanded.has(id)) {
            const selected = spans.find((span) => span.id === selectedId);
            const agent = spans.find((span) => span.id === id);
            if (selected?.taskId === id && selected.kind !== "agent" && agent)
              onSelect(agent);
          }
          setExpanded((old) => {
            const next = new Set(old);
            if (next.has(id)) next.delete(id);
            else next.add(id);
            return next;
          });
        }}
        onSelectSpan={(span) => {
          if (span.kind === "notice") retry();
          else onSelect(span);
        }}
      />
      {selection && renderSelection?.(selection, histories[selection.taskId])}
    </div>
  );
}
