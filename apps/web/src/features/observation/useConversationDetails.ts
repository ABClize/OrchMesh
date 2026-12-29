import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  useDetails,
  type DetailsTab,
  type DetailsChart,
  type ChartScope,
} from "./detailsStore";
import { useConversationGraph } from "./ConversationGraph";
import { isActive } from "./model";
import { readSessionPage, useSessionTrace } from "./useSessionTrace";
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
    gcTime: 0,
    queryFn: ({ signal }) => readSessionPage(anchor!.id, signal),
  });
  const foreground = orderedRequests(graph.data.calls, metadata.data);
  const workers = graph.data.calls.filter((call) => call.kind === "background");
  const roots = [...foreground, ...workers];
  const requested = graph.data.calls.find((item) => item.id === target?.taskId);
  // A background job retains its own inspectable history even after later chat.
  const worker = workers.find((item) => item.id === requested?.root_id);
  const latestRoot =
    worker ??
    (!anchor ||
    (!anchor.session_legacy &&
      !metadata.data &&
      (metadata.isPending || metadata.isError))
      ? undefined
      : foreground.at(-1));
  const [selection, setSelection] = useState<{
    conversationId: string;
    taskId: string | null;
    rootId: string | null;
    handled: number;
  }>({
    conversationId,
    taskId: null,
    rootId: null,
    handled: -1,
  });
  const [tab, setTab] = useState<DetailsTab>("process");
  const [chartScopes, setChartScopes] = useState<
    Record<DetailsChart, ChartScope>
  >({
    waterfall: "request",
    relations: "request",
  });
  const [recordSelections, setRecordSelections] = useState<
    Record<string, string>
  >({});
  const [jump, setJump] = useState(0);
  const [toolTarget, setToolTarget] = useState<{
    taskId: string;
    toolCallId: string;
  } | null>(null);
  const targetTaskId = !latestRoot
    ? null
    : !target?.taskId
      ? latestRoot.id
      : !requested || requested.root_id === latestRoot.id
        ? target.taskId
        : latestRoot.id;
  const pendingNavigation =
    target?.conversationId === conversationId &&
    (selection.conversationId !== conversationId ||
      selection.handled !== navigationVersion);
  const taskId = pendingNavigation
    ? targetTaskId
    : selection.conversationId === conversationId &&
        selection.rootId === latestRoot?.id
      ? selection.taskId
      : (latestRoot?.id ?? null);
  const call = graph.data.calls.find((call) => call.id === taskId);
  const selectedRecordId =
    taskId && !(pendingNavigation && target?.toolCallId)
      ? recordSelections[taskId]
      : undefined;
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
    call &&
      !call.parent_id &&
      !call.session_legacy &&
      metadata.data?.session_id === call.session_id &&
      metadata.data.tasks.some(
        (t) => t.id === call.id && t.status === call.status,
      )
      ? metadata.data
      : undefined,
  );
  useEffect(() => {
    if (
      !enabled ||
      !latestRoot ||
      !targetTaskId ||
      target?.conversationId !== conversationId ||
      (selection.conversationId === conversationId &&
        selection.handled === navigationVersion)
    )
      return;
    // A stale historical entry cannot switch the panel away from the latest root.
    // Unknown explicit identities remain unavailable rather than being relabeled.
    const chosen = targetTaskId;
    setSelection({
      conversationId,
      taskId: chosen,
      rootId: latestRoot.id,
      handled: navigationVersion,
    });
    setTab(target.tab ?? "process");
    setToolTarget(
      target.toolCallId && target.taskId === chosen
        ? { taskId: chosen, toolCallId: target.toolCallId }
        : null,
    );
    if (target.toolCallId && target.taskId === chosen)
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
    latestRoot,
    targetTaskId,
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
    if (
      !latestRoot ||
      !graph.data.calls.some(
        (call) => call.id === id && call.root_id === latestRoot.id,
      )
    )
      return;
    setSelection({
      conversationId,
      taskId: id,
      rootId: latestRoot.id,
      handled: navigationVersion,
    });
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
    latestRoot,
    metadata: metadata.data,
    orderError: metadata.error?.message,
    retryOrder: () => void metadata.refetch(),
    call,
    taskId,
    history,
    selectedRecordId,
    toolTarget: toolTarget?.taskId === taskId ? toolTarget : null,
    tab,
    chartScopes,
    changeChartScope: (chart: DetailsChart, scope: ChartScope) => {
      setChartScopes((previous) => ({ ...previous, [chart]: scope }));
    },
    navigationVersion: navigationVersion + jump,
    chooseTask,
    selectRecord,
    changeTab: (value: DetailsTab) => {
      setTab(value);
      setToolTarget(null);
    },
    jumpToRecord: (id: string, recordId: string) => {
      if (
        !latestRoot ||
        !graph.data.calls.some(
          (call) => call.id === id && call.root_id === latestRoot.id,
        )
      )
        return;
      setRecordSelections((previous) => ({ ...previous, [id]: recordId }));
      chooseTask(id, true);
    },
  };
}
