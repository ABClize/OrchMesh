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
import { MessageTiming } from "@/components/assistant-ui/elements/message-timing.aui";
import { durationLabel } from "@/components/trace-waterfall/TraceWaterfall";
import { useConversationGraph } from "@/features/observation/ConversationGraph";
import { collaborationSpans } from "@/features/observation/fullTraceModel";
import { isActive } from "@/features/observation/model";

const timingStore = () =>
  createStore<{ durations: ReadonlyMap<string, number> }>(() => ({
    durations: new Map(),
  }));
const RequestTimingContext = createContext<ReturnType<
  typeof timingStore
> | null>(null);
const noExpansions = new Set<string>();
/** Index shared trace timing once; completed messages subscribe only to their label. */
export function RequestTimingProvider({
  conversationId,
  children,
}: PropsWithChildren<{ conversationId: string }>) {
  const [store] = useState(timingStore);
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
  const durations = useMemo(() => {
    const identities: [string, string][] = JSON.parse(replyKeys);
    const lastReplies = new Map(identities);
    const next = new Map<string, number>();
    for (const call of graph.data.calls) {
      const messageId = lastReplies.get(call.id);
      if (
        !messageId ||
        call.conversation_id !== conversationId ||
        call.parent_id !== null ||
        isActive(call.status)
      )
        continue;
      const span = collaborationSpans([call], {}, noExpansions)[0];
      if (span?.start == null || span.end == null || span.end < span.start)
        continue;
      next.set(messageId, span.end - span.start);
    }
    return next;
  }, [graph.data.calls, conversationId, replyKeys]);
  useLayoutEffect(() => {
    store.setState({ durations });
  }, [store, durations]);
  return (
    <RequestTimingContext.Provider value={store}>
      {children}
    </RequestTimingContext.Provider>
  );
}

const emptyStore = timingStore();
const formatRequestDuration = (ms: number) =>
  `用时 ${durationLabel(ms, "human")}`;

/** One completion badge for all replies; native reasoning and tools keep their own UI. */
export function RequestTiming() {
  const store = useContext(RequestTimingContext) ?? emptyStore;
  const messageId = useAuiState((state) => state.message.id);
  const duration = useStore(store, (state) => state.durations.get(messageId));
  return duration === undefined ? null : (
    <MessageTiming duration={duration} formatDuration={formatRequestDuration} />
  );
}
