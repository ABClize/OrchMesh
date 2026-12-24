import { useState, type PropsWithChildren } from "react";
import { useAuiState } from "@assistant-ui/react";
import {
  ToolGroupRoot,
  ToolGroupTrigger,
  ToolGroupContent,
} from "@/components/assistant-ui/elements/tool-group.aui";
import type { ThreadGroupPart } from "@/components/assistant-ui/elements/thread.aui";

/** Reveal ongoing work, errors and required actions until the user chooses a display state. */
export function ChatToolGroup({
  group,
  children,
}: PropsWithChildren<{ group: ThreadGroupPart }>) {
  const [open, setOpen] = useState<boolean>();
  const running = group.status.type === "running";
  const failed = useAuiState((state) =>
    group.indices.some((index) => {
      const part = state.message.content[index];
      return part?.type === "tool-call" && part.isError;
    }),
  );
  return (
    <ToolGroupRoot
      variant="ghost"
      open={open ?? (running || group.counts.requiresAction > 0 || failed)}
      onOpenChange={setOpen}
    >
      <ToolGroupTrigger count={group.indices.length} active={running} />
      <ToolGroupContent>{children}</ToolGroupContent>
    </ToolGroupRoot>
  );
}
