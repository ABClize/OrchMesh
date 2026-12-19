import { useMemo } from "react";
import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Empty,
  EmptyHeader,
  EmptyTitle,
  EmptyDescription,
} from "@/components/ui/empty";
import { LoadingObservation } from "./Feedback";
import { isActive, type Call } from "./model";
import {
  previousBoundary,
  sessionRecords,
  type SessionRecord,
} from "./sessionTraceModel";
import { visibleSessionRecords } from "./trajectoryPresentation";
import { SessionTrajectory } from "./SessionTrajectory";
import { SessionRecordDetail } from "./SessionRecordDetail";
import { TaskTimeline } from "./TaskTimeline";
import { SessionContext } from "./SessionContext";
import type { useSessionTrace } from "./useSessionTrace";

export function RequestProcess({
  call,
  calls,
  history,
  selectedRecordId,
  onSelectRecord,
  onSelectTask,
  onJump,
  navigationVersion = 0,
}: {
  call: Call;
  calls: Call[];
  history: ReturnType<typeof useSessionTrace>;
  selectedRecordId?: string;
  onSelectRecord: (id: string | null) => void;
  onSelectTask: (id: string) => void;
  onJump: (id: string) => void;
  navigationVersion?: number;
}) {
  const session = history.taskId === call.id ? history.data : null;
  const scope = `${(session?.legacy ?? call.session_legacy) ? "legacy" : "native"}:${call.conversation_id}:${session?.session_id ?? call.session_id ?? call.id}`;
  const records = useMemo(
    () => sessionRecords(scope, session?.events ?? []),
    [session, scope],
  );
  const contextRecords = useMemo(
    () =>
      sessionRecords(scope, history.taskId === call.id ? history.context : []),
    [scope, history.context, history.taskId, call.id],
  );
  const selected = selectedRecordId
    ? [...records, ...contextRecords].find(
        (item) => item.id === selectedRecordId,
      )
    : undefined;
  const selectedMeta = session?.tasks.find((item) => item.id === call.id);
  const priorBoundary =
    session && selectedMeta ? previousBoundary(session.tasks, selectedMeta) : 0;
  const hasPrior =
    !!session &&
    !session.legacy &&
    (selectedMeta ? priorBoundary > 0 : session.available);
  const selectedSeq = selectedRecordId
    ? Number(selectedRecordId.slice(selectedRecordId.lastIndexOf(":") + 1))
    : undefined;
  const selectedContext =
    !!selectedRecordId &&
    hasPrior &&
    selectedSeq !== undefined &&
    selectedSeq < priorBoundary;
  const availableTaskIds = new Set(calls.map((call) => call.id));
  const detail = (item: SessionRecord) => (
    <SessionRecordDetail
      item={item}
      hasMore={selectedContext ? history.contextMore : history.hasMore}
      onSelectTask={onSelectTask}
      availableTaskIds={availableTaskIds}
    />
  );
  return (
    <div className="request-process">
      <TaskTimeline
        call={call}
        calls={calls}
        records={records}
        hasMore={history.hasMore}
        onSelectTask={onSelectTask}
        onJump={onJump}
      />
      {history.error && (
        <Alert variant="destructive">
          <AlertDescription>{history.error}</AlertDescription>
          <Button variant="outline" size="sm" onClick={history.retry}>
            重试
          </Button>
        </Alert>
      )}
      {history.loading && !session ? (
        <LoadingObservation />
      ) : (
        <>
          {hasPrior && (
            <SessionContext
              key={call.id}
              history={history}
              records={contextRecords}
              selectedId={selectedContext ? selectedRecordId! : null}
              onSelect={onSelectRecord}
              renderDetail={detail}
              navigationVersion={navigationVersion}
            />
          )}
          <section aria-label="当前请求的执行记录">
            {visibleSessionRecords(records, selectedRecordId ?? null).length ? (
              <SessionTrajectory
                key={call.id}
                records={records}
                selectedId={selectedContext ? null : (selectedRecordId ?? null)}
                hasMore={history.hasMore}
                live={isActive(call.status)}
                onSelect={(item) => onSelectRecord(item?.id ?? null)}
                renderDetail={detail}
                navigationVersion={navigationVersion}
              />
            ) : (
              <Empty>
                <EmptyHeader>
                  <EmptyTitle>
                    {session?.available === false
                      ? "暂时无法读取执行记录"
                      : call.status === "accepted"
                        ? "请求正在排队"
                        : history.hasMore
                          ? "暂无可显示的记录"
                          : "本次请求还没有执行记录"}
                  </EmptyTitle>
                  <EmptyDescription>
                    {history.hasMore
                      ? "可以继续加载后面的记录。"
                      : "稍后重试可以读取最新保存的记录。"}
                  </EmptyDescription>
                </EmptyHeader>
                <Button variant="outline" size="sm" onClick={history.retry}>
                  <RefreshCw data-icon="inline-start" />
                  重新读取
                </Button>
              </Empty>
            )}
            {selectedRecordId && !selected && (
              <p role="status" className="text-sm text-muted-foreground">
                {history.loading || history.hasMore
                  ? "正在加载所选记录…"
                  : "暂时找不到这条记录。"}
              </p>
            )}
            {history.hasMore && (
              <Button
                variant="outline"
                disabled={history.loading}
                onClick={history.loadMore}
              >
                {history.loading ? "正在加载…" : "加载更多"}
              </Button>
            )}
          </section>
        </>
      )}
    </div>
  );
}
