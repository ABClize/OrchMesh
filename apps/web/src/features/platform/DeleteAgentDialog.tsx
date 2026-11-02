import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { platformRequest } from "@/lib/platform";
import { useCatalogAction, type Agent } from "./catalog";

export function DeleteAgentDialog({
  agent,
  onClose,
  onDeleted,
}: {
  agent: Pick<Agent, "id" | "name">;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const { action, busy, error } = useCatalogAction();
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>删除“{agent.name}”？</DialogTitle>
          <DialogDescription>
            编号 {agent.id.slice(0, 8)}
            。删除后，该智能体将从智能体库移除，不能再用它发起新任务。已有对话和任务记录会保留。
          </DialogDescription>
        </DialogHeader>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="outline" disabled={busy} onClick={onClose}>
            取消
          </Button>
          <Button
            variant="destructive"
            disabled={busy}
            onClick={async () => {
              if (
                await action(() =>
                  platformRequest(`/agents/${agent.id}`, "DELETE"),
                )
              )
                onDeleted();
            }}
          >
            {busy ? "正在删除…" : "确认删除"}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
