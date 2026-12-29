import {
  createContext,
  useContext,
  useLayoutEffect,
  useMemo,
  useState,
  type PropsWithChildren,
} from "react";
import { useAuiState } from "@assistant-ui/react";
import { createStore, useStore } from "zustand";
import { ReportReadMarker } from "../observation/Activity";
import { EntityIcon } from "@/components/entity-icon";
import { MessageTiming } from "@/components/assistant-ui/elements/message-timing.aui";
import { durationLabel } from "@/components/trace-waterfall/TraceWaterfall";
import { useConversationGraph } from "@/features/observation/ConversationGraph";
import { collaborationSpans } from "@/features/observation/fullTraceModel";
import {
  isActive,
  isForeground,
  taskLabel,
  type Call,
} from "@/features/observation/model";

const requestStore = () =>
  createStore<{
    collaborators: ReadonlyMap<string, Call>;
    authors: ReadonlyMap<string, string>;
    reports: ReadonlyMap<string, { reportId: string; ownerId: string }>;
    durations: ReadonlyMap<string, number>;
  }>(() => ({
    collaborators: new Map(),
    authors: new Map(),
    reports: new Map(),
    durations: new Map(),
  }));
const RequestContext = createContext<ReturnType<typeof requestStore> | null>(
  null,
);
const noExpansions = new Set<string>();
/** Index each request once. Only its first and last replies need the labels. */
export function RequestTimingProvider({
  conversationId,
  ownerId,
  children,
}: PropsWithChildren<{ conversationId: string; ownerId?: string }>) {
  const [store] = useState(requestStore);
  const graph = useConversationGraph(conversationId, !!conversationId);
  // Streaming text changes neither request identity nor the last reply for a request.
  const replyKeys = useAuiState((state) =>
    JSON.stringify(
      state.thread.messages.flatMap((message) => {
        const taskId = message.metadata.custom.orchmeshTaskId;
        return message.role === "assistant" && typeof taskId === "string"
          ? [[taskId, message.id]]
          : [];
      }),
    ),
  );
  const labels = useMemo(() => {
    const identities: [string, string][] = JSON.parse(replyKeys);
    const lastReplies = new Map(identities);
    const firstReplies = new Map(identities.reverse());
    const authors = new Map<string, string>();
    const reports = new Map<string, { reportId: string; ownerId: string }>();
    const durations = new Map<string, number>();
    const collaborators = new Map<string, Call>();
    for (const call of graph.data.calls) {
      if (call.conversation_id !== conversationId) continue;
      if (!isForeground(call)) {
        collaborators.set(call.id, call);
        continue;
      }
      const messageId = lastReplies.get(call.id);
      if (!messageId) continue;
      const first = firstReplies.get(call.id);
      if (first && call.name)
        authors.set(
          first,
          call.kind === "report"
            ? `${call.name} · ${taskLabel[call.kind]}`
            : call.name,
        );
      if (isActive(call.status)) continue;
      if (first && ownerId && call.kind === "report")
        reports.set(first, { reportId: call.id, ownerId });
      const span = collaborationSpans([call], {}, noExpansions)[0];
      if (span?.start == null || span.end == null || span.end < span.start)
        continue;
      durations.set(messageId, span.end - span.start);
    }
    return { authors, durations, collaborators, reports };
  }, [graph.data.calls, conversationId, replyKeys, ownerId]);
  useLayoutEffect(() => {
    store.setState(labels);
  }, [store, labels]);
  return (
    <RequestContext.Provider value={store}>{children}</RequestContext.Provider>
  );
}

const emptyStore = requestStore();
export function useCollaborators() {
  const store = useContext(RequestContext) ?? emptyStore;
  return useStore(store, (state) => state.collaborators);
}
export function RequestAuthor() {
  const store = useContext(RequestContext) ?? emptyStore;
  const messageId = useAuiState((state) => state.message.id);
  const author = useStore(store, (state) => state.authors.get(messageId));
  const report = useStore(store, (state) => state.reports.get(messageId));
  return author ? (
    <div className="mb-2.5 flex items-center gap-1.5 text-sm font-semibold">
      {report && <ReportReadMarker {...report} />}
      <EntityIcon kind="agent" />
      <span className="min-w-0 wrap-anywhere">{author}</span>
    </div>
  ) : null;
}

const formatRequestDuration = (ms: number) =>
  `用时 ${durationLabel(ms, "human")}`;

/** One completion badge for all replies; native reasoning and tools keep their own UI. */
export function RequestTiming() {
  const store = useContext(RequestContext) ?? emptyStore;
  const messageId = useAuiState((state) => state.message.id);
  const duration = useStore(store, (state) => state.durations.get(messageId));
  return duration === undefined ? null : (
    <MessageTiming duration={duration} formatDuration={formatRequestDuration} />
  );
}
