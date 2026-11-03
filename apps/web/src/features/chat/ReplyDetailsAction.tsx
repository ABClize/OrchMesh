import { createContext, useContext, type PropsWithChildren } from "react";
import { useAuiState } from "@assistant-ui/react";
import { PanelRightOpen } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useDetails } from "@/features/observation/detailsStore";

const ConversationDetailsContext = createContext<string | null>(null);

export function DetailsActionsProvider({
  conversationId,
  children,
}: PropsWithChildren<{ conversationId: string }>) {
  return (
    <ConversationDetailsContext.Provider value={conversationId}>
      {children}
    </ConversationDetailsContext.Provider>
  );
}

export function useMessageDetailsTarget() {
  const conversationId = useContext(ConversationDetailsContext);
  const role = useAuiState((state) => state.optional.message?.role);
  const taskId = useAuiState(
    (state) => state.optional.message?.metadata.custom.orchmeshTaskId,
  );
  return conversationId &&
    role === "assistant" &&
    typeof taskId === "string" &&
    taskId.trim()
    ? { conversationId, taskId }
    : null;
}

export function ReplyDetailsAction() {
  const target = useMessageDetailsTarget();
  if (!target) return null;
  return (
    <Button
      variant="ghost"
      size="sm"
      className="h-7 text-xs text-muted-foreground"
      onClick={() => useDetails.getState().show({ ...target, tab: "process" })}
    >
      <PanelRightOpen className="size-3.5" />
      查看本次详情
    </Button>
  );
}
