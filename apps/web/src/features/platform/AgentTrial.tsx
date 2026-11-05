import { lazy, Suspense, useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { PanelRight, Pencil, RotateCcw } from "lucide-react";
import type { components } from "@/lib/api-schema";
import { platformRequest } from "@/lib/platform";
import { requestNavigation } from "@/lib/unsavedChanges";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { PageBack } from "@/components/page-back";
import { LoadingNotice } from "@/components/loading-notice";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Sheet, SheetContent } from "@/components/ui/sheet";
import { useChat } from "@/features/chat/store";
import { Workbench } from "@/features/workspace/Workbench";
import { useFiles } from "@/features/workspace/files";
import { useDetails } from "@/features/observation/detailsStore";
import { AgentEditor } from "./AgentEditor";
import { useCatalogAction, type Agent } from "./catalog";

const Chat = lazy(() =>
  import("@/features/chat/Chat").then((m) => ({ default: m.Chat })),
);

export function AgentTrial({
  agent,
  conversationId,
  ownerId,
  onUnauthorized,
  onClose,
  onRestarted,
}: {
  agent: Agent;
  conversationId: string;
  ownerId: string;
  onUnauthorized: () => void;
  onClose: () => void;
  onRestarted: (id: string) => void;
}) {
  const query = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [changed, setChanged] = useState(false);
  const running = useChat((state) => state.status === "running");
  const detailsOpen = useDetails(
    (state) => state.open && state.target?.conversationId === conversationId,
  );
  const { busy, error, action } = useCatalogAction();
  const detail = useQuery({
    queryKey: ["agents", "draft", agent.id],
    initialData: agent,
    queryFn: ({ signal }) =>
      platformRequest<Agent>(`/agents/${agent.id}`, "GET", undefined, signal),
  });
  const conversations = useQuery({
    queryKey: ["conversations", ownerId],
    queryFn: ({ signal }) =>
      platformRequest<components["schemas"]["ConversationRead"][]>(
        "/conversations",
        "GET",
        undefined,
        signal,
      ),
  });
  const current = detail.data;
  const conversation = conversations.data?.find(
    (item) => item.id === conversationId,
  );
  const directoryId = conversation?.directory_id ?? null;
  useEffect(() => {
    useFiles.getState().setProject(directoryId);
    return () => useFiles.getState().setProject(null);
  }, [directoryId, conversationId]);
  return (
    <section className="flex min-h-0 flex-1 flex-col" aria-label="草稿试运行">
      <PageBack onClick={() => requestNavigation(onClose)}>
        返回智能体库
      </PageBack>
      <div className="shrink-0 border-b px-4 py-4 sm:px-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="mb-2 flex items-center gap-2">
              <Badge variant="secondary">草稿试运行</Badge>
              <span className="text-xs text-muted-foreground">仅自己可用</span>
            </div>
            <h1 className="break-words text-lg font-medium">{current.name}</h1>
            <p className="mt-1 text-sm text-muted-foreground">
              测试当前已保存的草稿，确认效果后再发布。
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={busy || current.archived}
              onClick={() => setEditing(true)}
            >
              <Pencil />
              修改草稿
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={
                busy || running || !!current.draft_error || current.archived
              }
              onClick={() =>
                void action(async () => {
                  const created = await platformRequest<{ id: string }>(
                    "/conversations",
                    "POST",
                    { agent_id: `draft:${agent.id}` },
                  );
                  onRestarted(created.id);
                  setChanged(false);
                  await query.invalidateQueries({
                    queryKey: ["conversations", ownerId],
                  });
                })
              }
            >
              <RotateCcw />
              {busy ? "正在准备…" : "重新试运行"}
            </Button>
            <Button
              variant="outline"
              size="sm"
              aria-expanded={detailsOpen}
              aria-controls="conversation-details"
              data-details-trigger
              onClick={() =>
                detailsOpen
                  ? useDetails.getState().close()
                  : useDetails.getState().show({ conversationId })
              }
            >
              <PanelRight />
              详情
            </Button>
          </div>
        </div>
        <p className="mt-3 text-xs text-muted-foreground">
          重新试运行会开启新的测试对话，方便验证修改后的效果。
        </p>
        {changed && (
          <p role="status" className="mt-2 text-sm">
            草稿已保存，可以重新试运行验证修改。
          </p>
        )}
        {(error || detail.error || current.draft_error) && (
          <Alert variant="destructive" className="mt-3">
            <AlertDescription>
              {error || detail.error?.message || current.draft_error}
            </AlertDescription>
          </Alert>
        )}
      </div>
      <Workbench conversationId={conversationId}>
        <div className="flex h-full min-h-0 flex-col">
          <Suspense fallback={<LoadingNotice label="正在加载试运行对话…" />}>
            <Chat
              key={conversationId}
              id={conversationId}
              ownerId={ownerId}
              trial
              onUnauthorized={onUnauthorized}
              reasoning={conversation?.reasoning ?? "default"}
              modelId={conversation?.model_id}
            />
          </Suspense>
        </div>
      </Workbench>
      <Sheet
        open={editing}
        onOpenChange={(open) => {
          if (!open && !saving) requestNavigation(() => setEditing(false));
        }}
      >
        <SheetContent
          showCloseButton={false}
          className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-3xl"
        >
          {editing && (
            <AgentEditor
              agent={current}
              presentation="sheet"
              onBusyChange={setSaving}
              onSaved={() => setChanged(true)}
              onClose={() => setEditing(false)}
            />
          )}
        </SheetContent>
      </Sheet>
    </section>
  );
}
