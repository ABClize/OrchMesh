import { useEffect, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  TraceCollapsible,
  TraceCollapsibleTrigger,
  TraceCollapsibleContent,
} from "@/components/ui/trace";
import { LoadingObservation } from "./Feedback";
import { SessionTrajectory } from "./SessionTrajectory";
import type { SessionRecord } from "./sessionTraceModel";
import type { useSessionTrace } from "./useSessionTrace";

export function SessionContext({
  history,
  records,
  selectedId,
  onSelect,
  renderDetail,
  navigationVersion,
}: {
  history: ReturnType<typeof useSessionTrace>;
  records: SessionRecord[];
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  renderDetail: (item: SessionRecord) => ReactNode;
  navigationVersion: number;
}) {
  const [expanded, setExpanded] = useState(false);
  const open = expanded || !!selectedId;
  useEffect(() => {
    if (
      open &&
      !history.contextLoaded &&
      !history.contextLoading &&
      !history.contextError
    )
      history.loadContext();
  }, [open, history]);
  return (
    <TraceCollapsible
      open={open}
      onOpenChange={(open) => {
        setExpanded(open);
        if (!open && selectedId) onSelect(null);
      }}
      className="session-previous-records"
    >
      <TraceCollapsibleTrigger>之前的记录</TraceCollapsibleTrigger>
      <TraceCollapsibleContent variant="plain" className="pt-3">
        {history.contextError && (
          <Alert variant="destructive">
            <AlertDescription>{history.contextError}</AlertDescription>
            <Button variant="outline" size="sm" onClick={history.loadContext}>
              重新读取之前的记录
            </Button>
          </Alert>
        )}
        {history.contextLoading && !history.context.length ? (
          <LoadingObservation />
        ) : records.length ? (
          <SessionTrajectory
            records={records}
            selectedId={selectedId}
            hasMore={history.contextMore}
            live={false}
            onSelect={(item) => onSelect(item?.id ?? null)}
            renderDetail={renderDetail}
            navigationVersion={navigationVersion}
          />
        ) : history.contextLoaded && !history.contextError ? (
          <p className="text-sm text-muted-foreground">
            之前没有可显示的记录。
          </p>
        ) : null}
        {history.contextMore && !history.contextError && (
          <Button
            variant="outline"
            size="sm"
            disabled={history.contextLoading}
            onClick={history.loadContext}
          >
            {history.contextLoading ? "正在加载…" : "加载更多"}
          </Button>
        )}
      </TraceCollapsibleContent>
    </TraceCollapsible>
  );
}
