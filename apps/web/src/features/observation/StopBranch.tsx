import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { buildForest } from "@/components/agent-tree/forest";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { platformRequest } from "@/lib/platform";
import { requestPreview } from "./detailsModel";
import { isActive, type Call } from "./model";

type Props = { call: Call; calls: Call[] };

/** Only active parent links propagate a stop. Wait and reuse links explain its impact. */
function StopImpact({ call, calls }: Props) {
  const active = calls.filter((item) => isActive(item.status));
  const forest = buildForest(
    active.map((item) => ({ ...item, parentId: item.parent_id })),
  );
  const descendants = forest.descendants(call.id);
  const branch = [call, ...descendants];
  const stopped = new Set(branch.map((item) => item.id));
  const dependencies = new Set(
    branch.flatMap((item) => [
      ...(item.reused_tasks ?? []),
      ...(item.waiting_for ?? []),
    ]),
  );
  const outside = active.filter(
    (item) => !stopped.has(item.id) && item.status !== "cancelling",
  );
  const waiting = (item: Call) =>
    item.waiting_for?.some((id) => stopped.has(id));
  const consumers = outside.filter(
    (item) => waiting(item) || item.reused_tasks?.some((id) => stopped.has(id)),
  );
  const continuing = outside.filter((item) => dependencies.has(item.id));
  const label = (item: Call) =>
    active.some((other) => other.id !== item.id && other.name === item.name)
      ? `${item.name}「${requestPreview(item)}」`
      : item.name;
  return (
    <AlertDialogDescription asChild>
      <div className="space-y-2 break-words">
        <p>将停止{branch.map(label).join("、")}。</p>
        {!!continuing.length && (
          <p>{continuing.map(label).join("、")}不受此次停止影响。</p>
        )}
        {!!consumers.length && (
          <p>
            {consumers
              .map(
                (item) =>
                  `${label(item)}（${waiting(item) ? "正在等待" : "已申请复用"}）`,
              )
              .join("、")}
            将继续执行，但可能拿不到本分支的结果。
          </p>
        )}
        <p>以上范围随执行进度更新。停止不会撤销已完成的操作。</p>
      </div>
    </AlertDialogDescription>
  );
}

export function StopBranch({ call, calls }: Props) {
  const [open, setOpen] = useState(false);
  const stop = useMutation({
    mutationFn: () =>
      platformRequest(
        `/conversations/${encodeURIComponent(call.conversation_id)}/stop`,
        "POST",
        { task_id: call.id },
      ),
    onSuccess: () => setOpen(false),
  });
  return (
    <AlertDialog
      open={open}
      onOpenChange={(next) => {
        if (stop.isPending) return;
        if (next) stop.reset();
        setOpen(next);
      }}
    >
      <AlertDialogTrigger asChild>
        <Button size="xs" variant="destructive" disabled={stop.isSuccess}>
          {stop.isSuccess ? "正在停止" : "停止分支"}
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent className="max-h-[85dvh] overflow-y-auto">
        <AlertDialogHeader>
          <AlertDialogTitle>停止此分支？</AlertDialogTitle>
          <StopImpact call={call} calls={calls} />
        </AlertDialogHeader>
        {stop.error && (
          <p role="alert" className="text-sm text-destructive">
            {stop.error.message}
          </p>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={stop.isPending}>
            继续执行
          </AlertDialogCancel>
          <Button
            variant="destructive"
            disabled={stop.isPending}
            onClick={() => stop.mutate()}
          >
            {stop.isPending ? "正在停止…" : "确认停止"}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
