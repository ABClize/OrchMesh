import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogCancel,
} from "@/components/ui/alert-dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { platformRequest } from "@/lib/platform";
import type { Skill } from "./catalog";

export function DeleteSkillDialog({
  skill,
  returnFocus,
  onClose,
  onDeleted,
}: {
  skill: Skill;
  returnFocus: HTMLElement;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const query = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function remove() {
    setBusy(true);
    setError("");
    try {
      await platformRequest(
        `/skills/${encodeURIComponent(skill.id)}?revision=${encodeURIComponent(skill.revision)}`,
        "DELETE",
      );
      onDeleted();
      query.setQueryData<Skill[]>(["skills"], (items) =>
        items?.filter((item) => item.id !== skill.id),
      );
      query.removeQueries({ queryKey: ["skill", skill.id], exact: true });
      void query.invalidateQueries({ queryKey: ["skills"] });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "删除失败，请重试。");
      void query.invalidateQueries({ queryKey: ["skills"] });
      void query.invalidateQueries({ queryKey: ["skill", skill.id] });
    } finally {
      setBusy(false);
    }
  }
  return (
    <AlertDialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <AlertDialogContent
        onCloseAutoFocus={(event) => {
          if (returnFocus.isConnected) {
            event.preventDefault();
            returnFocus.focus();
          }
        }}
      >
        <AlertDialogHeader>
          <AlertDialogTitle>删除“{skill.name}”？</AlertDialogTitle>
          <AlertDialogDescription>
            删除后将从技能库移除，不能再添加到智能体。请先解除智能体草稿中的绑定；已发布版本和已接收任务使用的技能快照会保留。此操作无法撤销。
          </AlertDialogDescription>
        </AlertDialogHeader>
        {error && (
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>取消</AlertDialogCancel>
          <Button
            variant="destructive"
            disabled={busy}
            onClick={() => void remove()}
          >
            {busy ? "正在删除…" : "确认删除"}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
