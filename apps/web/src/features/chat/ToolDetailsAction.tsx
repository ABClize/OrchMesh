import { Button } from "@/components/ui/button";
import { useDetails } from "@/features/observation/detailsStore";
import { useMessageDetailsTarget } from "./ReplyDetailsAction";

export function ToolDetailsAction({ toolCallId }: { toolCallId: string }) {
  const target = useMessageDetailsTarget();
  if (!target || !toolCallId.trim()) return null;
  return (
    <Button
      variant="ghost"
      size="sm"
      className="h-11 shrink-0 self-start text-xs text-muted-foreground"
      onClick={() =>
        useDetails.getState().show({ ...target, toolCallId, tab: "process" })
      }
    >
      查看详情
    </Button>
  );
}
