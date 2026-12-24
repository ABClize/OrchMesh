import {
  useAuiState,
  type ToolCallMessagePartProps,
} from "@assistant-ui/react";
import { LoaderCircle } from "lucide-react";
import { isActive } from "@/features/observation/model";
import { useCollaborators } from "./RequestTiming";

export function CollaborationWait({
  args,
}: Pick<ToolCallMessagePartProps, "args">) {
  const root = useAuiState(
    (state) => state.message.metadata.custom.orchmeshTaskId,
  );
  const calls = useCollaborators();
  const ids = new Set(
    Array.isArray(args.task_ids) ? args.task_ids : [args.task_id],
  );
  const targets = [...ids].flatMap((id) => {
    const call = typeof id === "string" && calls.get(id);
    return call && root && call.root_id === root ? [call] : [];
  });
  const pending = targets.filter((call) => isActive(call.status));
  const names = [...new Set(pending.map((call) => call.name))].join("、");
  const known = targets.length > 0 && targets.length === ids.size;
  const any = args.mode === "any";
  const ended = targets.length - pending.length;
  const receiving = known && (any ? ended > 0 : pending.length === 0);
  return (
    <div
      role="status"
      aria-label="协作进度"
      className="flex items-center gap-2 py-1 text-sm text-muted-foreground"
    >
      <LoaderCircle
        aria-hidden
        className="size-4 shrink-0 text-primary motion-safe:animate-spin"
      />
      <span className="min-w-0 wrap-anywhere">
        {receiving
          ? "正在获取协作结果"
          : !known
            ? "正在等待协作结果"
            : any && pending.length > 1
              ? `正在等待${names}中的任一任务结束`
              : `正在等待${names}`}
      </span>
      {known && !any && targets.length > 1 && (
        <span className="shrink-0 text-xs tabular-nums">
          已结束 {ended} / {targets.length}
        </span>
      )}
    </div>
  );
}
