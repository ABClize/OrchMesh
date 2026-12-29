import { useAui, useAuiState } from "@assistant-ui/react";
import { Button } from "@/components/ui/button";

export function StoppedQuestion() {
  const stopped = useAuiState(
    (s) => s.message.metadata.custom.stopped === true,
  );
  if (!stopped) return null;
  return (
    <div className="col-span-full flex items-center justify-end gap-2 text-xs text-muted-foreground">
      <span>本轮已停止</span>
      <RestoreQuestion />
    </div>
  );
}

function RestoreQuestion() {
  const aui = useAui();
  const question = useAuiState((s) =>
    s.message.content
      .filter((part) => part.type === "text")
      .map((part) => part.text)
      .join("\n"),
  );
  const disabled = useAuiState((s) => s.thread.isDisabled);
  const action = useAuiState((s) => {
    const draft = s.thread.composer.text;
    if (draft === question || draft.endsWith("\n\n" + question))
      return "已放回输入框";
    return draft ? "追加到草稿" : "放回输入框";
  });
  if (disabled || !question) return null;
  return (
    <Button
      variant="link"
      size="xs"
      className="px-0"
      disabled={action === "已放回输入框"}
      aria-description="只放回问题文字，确认后再发送"
      onClick={(event) => {
        const composer = aui.thread.composer();
        const draft = composer.getState().text;
        if (draft === question || draft.endsWith("\n\n" + question)) return;
        composer.setText(draft ? draft + "\n\n" + question : question);
        event.currentTarget
          .closest(".aui-thread-root")
          ?.querySelector<HTMLElement>(
            '.aui-composer-input [contenteditable="true"]',
          )
          ?.focus({ preventScroll: true });
      }}
    >
      {action}
    </Button>
  );
}
