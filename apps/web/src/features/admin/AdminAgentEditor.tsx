import { useQuery } from "@tanstack/react-query";
import { AgentEditor } from "@/features/platform/AgentEditor";
import type { Agent } from "@/features/platform/catalog";
import { platformRequest } from "@/lib/platform";
import { Button } from "@/components/ui/button";
import { PageBack } from "@/components/page-back";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { cn } from "cn";
import { useState } from "react";
import { requestNavigation } from "@/lib/unsavedChanges";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetDescription,
  SheetFooter,
} from "@/components/ui/sheet";
export function AdminAgentEditor({
  id,
  onClose,
  backLabel = "返回智能体列表",
  presentation = "page",
}: {
  id: string;
  backLabel?: string;
  onClose: () => void;
  presentation?: "page" | "sheet";
}) {
  const [busy, setBusy] = useState(false);
  const ErrorFooter = presentation === "sheet" ? SheetFooter : "div";
  const query = useQuery({
    queryKey: ["agents", "edit", id],
    queryFn: ({ signal }) =>
      platformRequest<Agent>(
        `/agents/${encodeURIComponent(id)}`,
        "GET",
        undefined,
        signal,
      ),
  });
  const content = (
    <div
      className={
        presentation === "sheet"
          ? "flex min-h-0 flex-1 flex-col"
          : "flex flex-col gap-5 p-6"
      }
    >
      {presentation === "page" && (query.isPending || query.error) && (
        <PageBack onClick={() => requestNavigation(onClose)}>
          {backLabel}
        </PageBack>
      )}
      {query.isPending ? (
        presentation === "sheet" ? (
          <SheetHeader>
            <SheetTitle>编辑智能体</SheetTitle>
            <SheetDescription>正在读取智能体…</SheetDescription>
          </SheetHeader>
        ) : (
          <p>正在读取智能体…</p>
        )
      ) : query.error ? (
        <>
          {presentation === "sheet" && (
            <SheetHeader>
              <SheetTitle>无法读取智能体</SheetTitle>
              <SheetDescription>请重试或关闭编辑。</SheetDescription>
            </SheetHeader>
          )}
          <Alert
            variant="destructive"
            className={cn(presentation === "sheet" && "m-6 w-auto")}
          >
            <AlertDescription>{query.error.message}</AlertDescription>
          </Alert>
          <ErrorFooter className="flex flex-row justify-end gap-2">
            {presentation === "sheet" && (
              <Button variant="outline" onClick={onClose}>
                关闭
              </Button>
            )}
            <Button onClick={() => void query.refetch()}>重试</Button>
          </ErrorFooter>
        </>
      ) : (
        <AgentEditor
          key={id}
          agent={query.data}
          onClose={onClose}
          backLabel={backLabel}
          presentation={presentation}
          onBusyChange={setBusy}
        />
      )}
    </div>
  );
  return presentation === "sheet" ? (
    <Sheet
      open
      onOpenChange={(open) => {
        if (!open && !busy) requestNavigation(onClose);
      }}
    >
      <SheetContent
        showCloseButton={false}
        className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-3xl"
      >
        {content}
        {query.isPending && (
          <SheetFooter>
            <Button variant="outline" onClick={onClose}>
              取消
            </Button>
          </SheetFooter>
        )}
      </SheetContent>
    </Sheet>
  ) : (
    content
  );
}
