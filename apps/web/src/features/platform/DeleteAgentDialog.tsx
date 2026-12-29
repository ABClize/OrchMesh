import { useState } from "react";
import { EmergencyStop } from "./EmergencyStop";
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
  unpublish = false,
  onClose,
  onDeleted,
}: {
  agent: Pick<Agent, "id" | "name" | "revision">;
  unpublish?: boolean;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const [emergency, setEmergency] = useState(false);
  const label = unpublish ? "下架" : "删除";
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
          <DialogTitle>
            {label}“{agent.name}”？
          </DialogTitle>
          <DialogDescription>
            编号 {agent.id.slice(0, 8)}。
            {unpublish
              ? "普通下架后不再接受新任务，已受理的工作流仍可使用原版本。你可以继续编辑草稿，重新试运行后再发布。"
              : "删除后，该智能体将从智能体库移除，不能再用它发起新任务。"}
            已有对话和任务记录会保留。
          </DialogDescription>
        </DialogHeader>
        {unpublish && (
          <EmergencyStop
            scope="依赖此智能体任一版本的活动任务"
            checked={emergency}
            disabled={busy}
            onChange={setEmergency}
          />
        )}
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
                  unpublish
                    ? platformRequest(
                        `/agents/${agent.id}/unpublish${emergency ? "?emergency=true" : ""}`,
                        "POST",
                        {
                          expected_revision: agent.revision,
                        },
                      )
                    : platformRequest(
                        `/agents/${agent.id}?expected_revision=${agent.revision}`,
                        "DELETE",
                      ),
                )
              )
                onDeleted();
            }}
          >
            {busy
              ? "正在" + label + "…"
              : emergency
                ? "紧急停用并停止任务"
                : "确认" + label}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
