import { useState } from "react";
import { X } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetDescription,
} from "@/components/ui/sheet";
import { useAgentGraph } from "@/features/observation/hooks";
import { scopeGraph } from "@/features/observation/model";
import {
  ObservationWorkspace,
  type Selection,
} from "@/features/observation/ObservationWorkspace";
import type { Row } from "./types";

export function TaskReview({
  task,
  onBack,
}: {
  task: Row;
  onBack: () => void;
}) {
  const graph = useAgentGraph(task.conversation_id!, true);
  const [selection, setSelection] = useState<Selection>({
    kind: "task",
    id: task.id,
  });
  return (
    <Sheet open onOpenChange={(open) => !open && onBack()}>
      <SheetContent
        showCloseButton={false}
        className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-[90vw]"
      >
        <SheetHeader className="shrink-0 border-b px-6 py-4">
          <div className="flex items-start justify-between gap-3">
            <div className="flex flex-col gap-1">
              <SheetTitle>任务详情</SheetTitle>
              <SheetDescription>
                {task.title || task.name} · {task.owner} · 只读查看
              </SheetDescription>
            </div>
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="关闭任务详情"
              onClick={onBack}
            >
              <X />
            </Button>
          </div>
        </SheetHeader>
        <div className="flex min-h-0 flex-1 flex-col">
          {graph.error && (
            <p role="alert" className="p-4 text-destructive">
              {graph.error}
            </p>
          )}
          {graph.connection === "connecting" && !graph.data.calls.length ? (
            <p className="p-6">正在加载任务…</p>
          ) : (
            <ObservationWorkspace
              graph={scopeGraph(
                graph.data,
                graph.data.calls.find((call) => call.id === task.id)?.root_id ??
                  null,
              )}
              readOnly
              active
              selection={selection}
              onSelect={setSelection}
            />
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}
