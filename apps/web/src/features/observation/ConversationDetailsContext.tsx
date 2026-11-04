import { createContext, useContext, type PropsWithChildren } from "react";
import { useConversationDetails } from "./useConversationDetails";

type DetailsModel = {
  conversationId: string;
  model: ReturnType<typeof useConversationDetails>;
};
const DetailsContext = createContext<DetailsModel | null>(null);

/** Request navigation and native-page caches outlive either responsive panel surface. */
function ConversationDetailsSource({
  conversationId,
  enabled,
  children,
}: PropsWithChildren<{ conversationId: string; enabled: boolean }>) {
  const model = useConversationDetails(conversationId, enabled);
  return (
    <DetailsContext.Provider value={{ conversationId, model }}>
      {children}
    </DetailsContext.Provider>
  );
}

/** A conversation boundary resets view state together with its native readers. */
export function ConversationDetailsProvider({
  conversationId,
  enabled,
  children,
}: PropsWithChildren<{ conversationId: string; enabled: boolean }>) {
  return (
    <ConversationDetailsSource
      key={conversationId}
      conversationId={conversationId}
      enabled={enabled}
    >
      {children}
    </ConversationDetailsSource>
  );
}

export function useConversationDetailsContext(conversationId: string) {
  const context = useContext(DetailsContext);
  if (!context || context.conversationId !== conversationId)
    throw new Error(
      "ConversationDetails requires its conversation's ConversationDetailsProvider.",
    );
  return context.model;
}
