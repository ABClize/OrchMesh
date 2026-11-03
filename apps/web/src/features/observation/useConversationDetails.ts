import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { useDetails, type DetailsTab } from "./detailsStore";
import { useConversationGraph } from "./ConversationGraph";
import { isActive } from "./model";
import { useSessionTrace } from "./useSessionTrace";
import type { SessionHistory } from "./sessionTraceModel";
import { orderedRequests, toolRecordId } from "./detailsModel";

export function useConversationDetails(
  conversationId: string,
  enabled: boolean,
) {
  const target = useDetails((state) => state.target);
  const navigationVersion = useDetails((state) => state.navigationVersion);
  const graph = useConversationGraph(conversationId, enabled);
  const candidates = orderedRequests(graph.data.calls);
  const anchor = candidates.at(-1);
  const metadata = useQuery({
    queryKey: [
      "details-request-order",
      conversationId,
      candidates.map((call) => call.id).join(":"),
    ],
    enabled: enabled && !!anchor && !anchor.session_legacy,
    queryFn: ({ signal }) =>
      platformRequest<SessionHistory>(
        `/tasks/${encodeURIComponent(anchor!.id)}/session-history?after=-1&limit=1`,
        "GET",
        undefined,
        signal,
      ),
  });
  const roots = orderedRequests(graph.data.calls, metadata.data);
  const [selection, setSelection] = useState<{
    conversationId: string;
    taskId: string | null;
    handled: number;
  }>({
    conversationId,
    taskId: null,
    handled: -1,
  });
  const [tab, setTab] = useState<DetailsTab>("process");
  const [recordSelections, setRecordSelections] = useState<
    Record<string, string>
  >({});
  const [jump, setJump] = useState(0);
  const [toolTarget, setToolTarget] = useState<{
    taskId: string;
    toolCallId: string;
  } | null>(null);
  const taskId =
    selection.conversationId === conversationId ? selection.taskId : null;
  const call = graph.data.calls.find((call) => call.id === taskId);
  const selectedRecordId = taskId ? recordSelections[taskId] : undefined;
  const targetSeq = selectedRecordId
    ? Number(selectedRecordId.slice(selectedRecordId.lastIndexOf(":") + 1))
    : undefined;
  const history = useSessionTrace(
    call?.id ?? null,
    enabled && !!call,
    enabled &&
      graph.connection === "live" &&
      graph.data.calls.some(
        (item) => item.session_id === call?.session_id && isActive(item.status),
      ),
    targetSeq,
  );
  useEffect(() => {
    if (
      !enabled ||
      target?.conversationId !== conversationId ||
      (selection.conversationId === conversationId &&
        selection.handled === navigationVersion)
    )
      return;
    if (
      !target.taskId &&
      (!roots.length ||
        (anchor && !anchor.session_legacy && metadata.isPending))
    )
      return;
    const chosen = target.taskId ?? roots.at(-1)?.id;
    if (!chosen) return;
    setSelection({
      conversationId,
      taskId: chosen,
      handled: navigationVersion,
    });
    setTab(target.tab ?? "process");
    setToolTarget(
      target.toolCallId
        ? { taskId: chosen, toolCallId: target.toolCallId }
        : null,
    );
    if (target.toolCallId)
      setRecordSelections((previous) => {
        const next = { ...previous };
        delete next[chosen];
        return next;
      });
  }, [
    target,
    navigationVersion,
    conversationId,
    selection,
    roots,
    anchor,
    metadata.isPending,
    enabled,
  ]);
  useEffect(() => {
    if (
      !enabled ||
      !call ||
      toolTarget?.taskId !== call.id ||
      history.taskId !== call.id
    )
      return;
    const id = toolRecordId(call, history.data, toolTarget.toolCallId);
    if (id) {
      setRecordSelections((previous) => ({ ...previous, [call.id]: id }));
      setToolTarget(null);
      setTab("process");
    } else if (history.hasMore && !history.loading && !history.error)
      history.loadMore();
  }, [enabled, call, toolTarget, history]);
  const chooseTask = (id: string, process = false) => {
    if (!graph.data.calls.some((call) => call.id === id)) return;
    setSelection({ conversationId, taskId: id, handled: navigationVersion });
    setToolTarget(null);
    if (process) setTab("process");
    setJump((value) => value + 1);
  };
  const selectRecord = (id: string | null) => {
    if (!call) return;
    setRecordSelections((previous) => {
      const next = { ...previous };
      if (id) next[call.id] = id;
      else delete next[call.id];
      return next;
    });
  };
  return {
    graph,
    roots,
    metadata: metadata.data,
    call,
    taskId,
    history,
    selectedRecordId,
    toolTarget,
    tab,
    navigationVersion: navigationVersion + jump,
    chooseTask,
    selectRecord,
    changeTab: (value: DetailsTab) => {
      setTab(value);
      setToolTarget(null);
    },
    jumpToRecord: (id: string, recordId: string) => {
      if (!graph.data.calls.some((call) => call.id === id)) return;
      setRecordSelections((previous) => ({ ...previous, [id]: recordId }));
      chooseTask(id, true);
    },
  };
}
