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
import type { Row } from "./types";

export type DeletionKind = "tasks" | "agents";

export function DeleteRecordsDialog({
  kind,
  rows,
  returnFocus,
  onClose,
  onDeleted,
}: {
  kind: DeletionKind;
  rows: Row[];
  returnFocus?: HTMLElement;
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
      const identifiers = rows.map((row) => row.id);
      await platformRequest(
        `/admin/${kind}/delete`,
        "POST",
        kind === "agents"
          ? { agent_ids: identifiers }
          : { task_ids: identifiers },
      );
      await query.invalidateQueries({
        predicate: (item) =>
          item.queryKey[0] === "admin" ||
          (kind === "agents" && item.queryKey[0] === "agents"),
      });
      onDeleted();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "删除失败，请重试。");
      void query.invalidateQueries({ queryKey: ["admin", kind] });
    } finally {
      setBusy(false);
    }
  }
  return (
    <AlertDialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <AlertDialogContent
        onCloseAutoFocus={(event) => {
          if (returnFocus?.isConnected) {
            event.preventDefault();
            returnFocus.focus();
          }
        }}
      >
        <AlertDialogHeader>
          <AlertDialogTitle>
            {kind === "agents"
              ? rows.length === 1
                ? "删除此智能体？"
                : `删除选中的 ${rows.length} 个智能体？`
              : rows.length === 1
                ? "删除此任务？"
                : `删除选中的 ${rows.length} 个主任务？`}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {kind === "agents"
              ? "删除后，所选智能体将从智能体库移除，不能再用它们发起新任务。已有对话和任务记录会保留，已接收的任务继续使用原版本。"
              : "所选主任务及其全部子任务将从管理列表和统计中移除，无法在此恢复。已有对话、交付文件和执行记录会保留。"}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <ul className="max-h-48 overflow-auto text-sm">
          {rows.map((row) => (
            <li key={row.id} className="flex flex-col gap-1 py-2">
              <span className="line-clamp-2">
                {kind === "agents" ? row.name : row.title || row.name}
              </span>
              <span className="text-xs text-muted-foreground">
                {row.owner} · {row.id.slice(0, 8)}
              </span>
            </li>
          ))}
        </ul>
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
