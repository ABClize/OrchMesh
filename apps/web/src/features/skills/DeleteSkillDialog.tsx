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
import type { Draft } from "./authoring";
import type { InstalledSkill } from "./InstalledSkills";

type Target =
  | { kind: "published"; skill: Skill }
  | { kind: "draft"; skill: Draft }
  | { kind: "installation"; skill: InstalledSkill };

export function DeleteSkillDialog({
  target,
  returnFocus,
  onClose,
  onDeleted,
}: {
  target: Target;
  returnFocus: HTMLElement;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const query = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const { skill } = target;
  const verb = target.kind === "installation" ? "移除" : "删除";
  async function remove() {
    setBusy(true);
    setError("");
    try {
      const id = encodeURIComponent(skill.id);
      const path =
        target.kind === "published"
          ? `/skills/${id}?revision=${encodeURIComponent(target.skill.revision)}`
          : target.kind === "draft"
            ? `/skill-authoring/drafts/${id}?version=${target.skill.version}`
            : `/skill-installations/${id}`;
      await platformRequest(path, "DELETE");
      onDeleted();
      const listKey =
        target.kind === "published"
          ? "skills"
          : target.kind === "draft"
            ? "skill-drafts"
            : "skill-installations";
      query.setQueryData<{ id: string }[]>([listKey], (items) =>
        items?.filter((item) => item.id !== skill.id),
      );
      if (target.kind !== "installation")
        query.removeQueries({
          queryKey: [
            target.kind === "draft" ? "skill-draft" : "skill",
            skill.id,
          ],
          exact: true,
        });
      for (const key of [
        "skills",
        "skill-drafts",
        "skill-installations",
        "skill-submissions",
        "capabilities",
      ])
        void query.invalidateQueries({ queryKey: [key] });
      if (target.kind === "installation")
        void query.invalidateQueries({ queryKey: ["skill", skill.id] });
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : `${verb}失败，请重试。`,
      );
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
          <AlertDialogTitle>
            {verb}“{skill.name}”？
          </AlertDialogTitle>
          <AlertDialogDescription>
            {target.kind === "published"
              ? "删除后将从公共技能库移除，所有用户都不能再安装或添加到智能体。请先解除智能体草稿中的绑定；已发布版本和历史任务使用的技能快照保留。此操作无法撤销。"
              : target.kind === "draft"
                ? "删除后将从“我创建的”和对话技能菜单移除，待审核提交会一并撤回。已经发布的公共版本、审核记录和历史任务保留。此操作无法撤销。"
                : "仅从你的个人技能库移除，不会删除公共版本，也不会修改智能体已有绑定或历史任务。之后可以重新添加。"}
            {target.kind === "installation" &&
              !!target.skill.used_by.length &&
              `仍被以下智能体绑定：${target.skill.used_by.map((agent) => agent.name).join("、")}。`}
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
            {busy ? `正在${verb}…` : `确认${verb}`}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
