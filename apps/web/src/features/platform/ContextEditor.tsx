import { useState } from "react";
import { EntityIcon } from "@/components/entity-icon";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { platformRequest } from "@/lib/platform";
import { requestNavigation, useUnsavedChanges } from "@/lib/unsavedChanges";

type Item = {
  id: string;
  content: string;
  title: string;
  enabled: boolean;
  agent_id: string | null;
};
export function ContextEditor({
  kind,
  row,
  onSaved,
}: {
  kind: "memory" | "knowledge";
  row?: Item;
  onSaved: () => Promise<unknown>;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [savedRow, setSavedRow] = useState(row);
  const [title, setTitle] = useState(row?.title ?? "");
  const [content, setContent] = useState(row?.content ?? "");
  const dirty =
    open &&
    (content !== (savedRow?.content ?? "") ||
      (kind === "knowledge" && title !== (savedRow?.title ?? "")));
  if (row !== savedRow && !dirty && !busy) {
    setSavedRow(row);
    setTitle(row?.title ?? "");
    setContent(row?.content ?? "");
  }
  useUnsavedChanges(dirty);
  const close = () => {
    if (busy) return;
    if (dirty) requestNavigation(() => setOpen(false));
    else setOpen(false);
  };
  return (
    <>
      <Button
        variant={row ? "outline" : "default"}
        size={row ? "sm" : "default"}
        onClick={() => {
          setError("");
          setSavedRow(row);
          setTitle(row?.title ?? "");
          setContent(row?.content ?? "");
          setOpen(true);
        }}
      >
        {row ? "编辑" : `添加${kind === "memory" ? "记忆" : "资料"}`}
      </Button>
      <Dialog
        open={open}
        onOpenChange={(value) => {
          if (!value) close();
        }}
      >
        <DialogContent className="max-h-[85vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <EntityIcon kind={kind} />
              {row ? "编辑" : "添加"}
              {kind === "memory" ? "记忆" : "资料"}
            </DialogTitle>
            <DialogDescription>
              {kind === "memory"
                ? "只保存长期偏好。每条最多 1024 个字符，优先使用当前助手的专属偏好。"
                : "修改后可用于草稿试运行。要更新已发布智能体使用的资料，请重新发布。"}
            </DialogDescription>
          </DialogHeader>
          {error && <p role="alert">{error}</p>}
          <form
            onSubmit={async (event) => {
              event.preventDefault();
              const data = new FormData(event.currentTarget);
              setBusy(true);
              setError("");
              try {
                await platformRequest(
                  row
                    ? `/context/${kind}/${row?.id ?? "new"}`
                    : `/context/${kind}`,
                  row ? "PUT" : "POST",
                  {
                    ...row,
                    title: String(data.get("title") || ""),
                    content: String(data.get("content")),
                  },
                );
                await onSaved();
                setOpen(false);
              } catch (cause) {
                setError((cause as Error).message);
              } finally {
                setBusy(false);
              }
            }}
          >
            <FieldGroup>
              {kind === "knowledge" && (
                <Field>
                  <FieldLabel htmlFor={`edit-title-${row?.id ?? "new"}`}>
                    标题
                  </FieldLabel>
                  <Input
                    id={`edit-title-${row?.id ?? "new"}`}
                    name="title"
                    value={title}
                    onChange={(event) => setTitle(event.target.value)}
                    disabled={busy}
                    required
                  />
                </Field>
              )}
              <Field>
                <FieldLabel htmlFor={`edit-content-${row?.id ?? "new"}`}>
                  内容
                </FieldLabel>
                <Textarea
                  id={`edit-content-${row?.id ?? "new"}`}
                  name="content"
                  value={content}
                  onChange={(event) => setContent(event.target.value)}
                  disabled={busy}
                  className="min-h-40"
                  maxLength={kind === "memory" ? 1024 : 32000}
                  required
                />
                {kind === "memory" && (
                  <p className="text-right text-xs text-muted-foreground">
                    {content.length} / 1024
                  </p>
                )}
              </Field>
              <div className="flex justify-end gap-2">
                <Button
                  variant="ghost"
                  type="button"
                  disabled={busy}
                  onClick={close}
                >
                  取消
                </Button>
                <Button type="submit" disabled={busy}>
                  {busy ? "保存中…" : "保存"}
                </Button>
              </div>
            </FieldGroup>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}
