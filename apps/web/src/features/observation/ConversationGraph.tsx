import { createContext, useContext, type PropsWithChildren } from "react";
import { useAgentGraph } from "./hooks";

type SharedGraph = {
  conversationId: string;
  feed: ReturnType<typeof useAgentGraph>;
};
const ConversationGraphContext = createContext<SharedGraph | null>(null);

function GraphSource({
  conversationId,
  active,
  children,
}: PropsWithChildren<{ conversationId: string; active: boolean }>) {
  const feed = useAgentGraph(conversationId, active);
  return (
    <ConversationGraphContext.Provider value={{ conversationId, feed }}>
      {children}
    </ConversationGraphContext.Provider>
  );
}

export function ConversationGraphProvider({
  conversationId,
  active,
  children,
}: PropsWithChildren<{ conversationId?: string | null; active: boolean }>) {
  return (
    <GraphSource
      key={conversationId ?? "draft"}
      conversationId={conversationId ?? ""}
      active={active && !!conversationId}
    >
      {children}
    </GraphSource>
  );
}

// Standalone readers can still own their feed. The chat workbench supplies one
// shared source so opening details does not start a second graph subscription.
export function useConversationGraph(conversationId: string, enabled: boolean) {
  const source = useContext(ConversationGraphContext);
  const shared = source?.conversationId === conversationId ? source.feed : null;
  const fallback = useAgentGraph(conversationId, enabled && !shared);
  return shared ?? fallback;
}
