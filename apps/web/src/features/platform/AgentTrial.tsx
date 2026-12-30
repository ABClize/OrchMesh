import { lazy, Suspense, useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { PanelRight, Pencil, RotateCcw } from "lucide-react";
import { platformRequest } from "@/lib/platform";
import { requestNavigation } from "@/lib/unsavedChanges";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { PageBack } from "@/components/page-back";
import { LoadingNotice } from "@/components/loading-notice";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Sheet, SheetContent } from "@/components/ui/sheet";
import { chatBusy, useChat } from "@/features/chat/store";
import { Workbench } from "@/features/workspace/Workbench";
import { useFiles } from "@/features/workspace/files";
import { useDetails } from "@/features/observation/detailsStore";
import { AgentEditor } from "./AgentEditor";
import {
  startTrial,
  useTrialConversations,
  type Agent,
  type AgentDetail,
} from "./catalog";
import { PublishAgentDialog } from "./PublishAgentDialog";

const Chat = lazy(() =>
  import("@/features/chat/Chat").then((m) => ({ default: m.Chat })),
);

export function AgentTrial({
  agentId,
  conversationId,
  ownerId,
  onUnauthorized,
  onClose,
  onRestarted,
}: {
  agentId: string;
  conversationId: string;
  ownerId: string;
  onUnauthorized: () => void;
  onClose?: () => void;
  onRestarted: (id: string) => void;
}) {
  const query = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const running = useChat(chatBusy);
  const detailsOpen = useDetails(
    (state) => state.open && state.target?.conversationId === conversationId,
  );
  const succeeded = useChat((chat) =>
    chat.status === "succeeded" ? chat.task_id : null,
  );
  const [review, setReview] = useState<{
    agent: AgentDetail;
    trialId: string;
  } | null>(null);
  const [missingTrial, setMissingTrial] = useState<string>();
  const {
    mutate: restart,
    isPending: busy,
    error,
  } = useMutation({
    mutationFn: startTrial,
    onSuccess: () =>
      query.invalidateQueries({ queryKey: ["conversations", ownerId] }),
    onError: () => query.invalidateQueries({ queryKey: ["agents"] }),
  });
  const detail = useQuery({
    queryKey: ["agents", "draft", agentId],
    queryFn: ({ signal }) =>
      platformRequest<AgentDetail>(
        `/agents/${agentId}`,
        "GET",
        undefined,
        signal,
      ),
  });
  const conversations = useTrialConversations(ownerId, !!onClose);
  const current =
    detail.data ??
    query
      .getQueryData<Agent[]>(["agents", "mine"])
      ?.find((agent) => agent.id === agentId);
  const conversation = conversations.data?.find(
    (item) => item.id === conversationId,
  );
  const stale =
    current &&
    conversation?.trial_revision != null &&
    (conversation.trial_revision !== current.revision ||
      (conversation.agent_version != null &&
        conversation.agent_version !== current.candidate_version));
  const published =
    !!conversation?.agent_version &&
    conversation.agent_version === current?.published_version;
  const canReview =
    succeeded &&
    !running &&
    !stale &&
    !published &&
    conversation?.agent_id === agentId &&
    conversation.trial_revision != null &&
    current?.candidate_version &&
    conversation.agent_version === current.candidate_version &&
    current.has_unpublished_changes &&
    !current.archived &&
    !current.draft_error;

  async function reviewTrial() {
    if (!canReview || !succeeded) return;
    const fresh = await detail.refetch();
    if (!fresh.isSuccess) return;
    const agent = fresh.data;
    if (
      agent.id !== agentId ||
      agent.owner_id !== ownerId ||
      agent.revision !== current.revision ||
      agent.candidate_version !== current.candidate_version ||
      !agent.successful_trials.some(
        (t) => t.id === succeeded && t.conversation_id === conversationId,
      )
    ) {
      setMissingTrial(succeeded);
      return;
    }
    setMissingTrial(undefined);
    setReview({ agent, trialId: succeeded });
  }
  const directoryId = conversation?.directory_id ?? null;
  const inLibrary = !!onClose;
  useEffect(() => {
    if (!inLibrary) return;
    useFiles.getState().setProject(directoryId);
    return () => useFiles.getState().setProject(null);
  }, [directoryId, conversationId, inLibrary]);
  const chat = (
    <Suspense fallback={<LoadingNotice label="正在加载试运行对话…" />}>
      <Chat
        key={JSON.stringify([ownerId, conversationId])}
        id={conversationId}
        ownerId={ownerId}
        trial
        canDelegate={!!current?.draft?.tools?.includes("collaboration")}
        versionBlocked={(!current || detail.isError || stale) && !running}
        onUnauthorized={onUnauthorized}
        reasoning={conversation?.reasoning ?? "default"}
        modelId={conversation?.model_id}
      />
    </Suspense>
  );
  return (
    <section className="flex min-h-0 flex-1 flex-col" aria-label="草稿试运行">
      {onClose && (
        <PageBack onClick={() => requestNavigation(onClose)}>
          返回智能体库
        </PageBack>
      )}
      <div className="shrink-0 border-b px-4 py-4 sm:px-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="mb-2 flex items-center gap-2">
              <Badge variant="secondary">草稿试运行</Badge>
              <span className="text-xs text-muted-foreground">仅自己可用</span>
            </div>
            <h1 className="break-words text-lg font-medium">
              {current?.name ?? "草稿试运行"}
            </h1>
            <p className="mt-1 text-sm text-muted-foreground">
              {conversation?.agent_version
                ? "试运行版本 " + conversation.agent_version.slice(0, 8)
                : "发送首条示例后，将固定试运行版本。"}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={busy || !current || detail.isError || current.archived}
              onClick={() => setEditing(true)}
            >
              <Pencil />
              修改草稿
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={
                busy ||
                running ||
                !current ||
                detail.isError ||
                !!current.draft_error ||
                current.archived
              }
              onClick={() => {
                if (current)
                  restart(current, { onSuccess: ({ id }) => onRestarted(id) });
              }}
            >
              <RotateCcw />
              {busy ? "正在准备…" : "重新试运行"}
            </Button>
            {inLibrary && (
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
            )}
            {canReview && (
              <Button
                size="sm"
                disabled={busy || detail.isFetching}
                onClick={reviewTrial}
              >
                核对发布
              </Button>
            )}
          </div>
        </div>
        <p className="mt-3 text-xs text-muted-foreground">
          试运行使用独立对话，不读写个人记忆。修改草稿后，请重新试运行。
        </p>
        {published && (
          <p role="status" className="mt-2 text-sm">
            此试运行版本已发布。可在智能体广场使用。
          </p>
        )}
        {canReview && missingTrial === succeeded && (
          <p role="alert" className="mt-2 text-sm text-destructive">
            未找到本次试运行的发布依据，请重新试运行或在智能体库核对其他记录。
          </p>
        )}
        {stale && !published && (
          <p role="status" className="mt-2 text-sm">
            当前草稿已变更。请重新试运行，已有示例仍可查看。
          </p>
        )}
        {(error || detail.error || current?.draft_error) && (
          <Alert variant="destructive" className="mt-3">
            <AlertDescription>
              {error?.message || detail.error?.message || current?.draft_error}
            </AlertDescription>
          </Alert>
        )}
      </div>
      {inLibrary ? (
        <Workbench conversationId={conversationId}>
          <div className="flex h-full min-h-0 flex-col">{chat}</div>
        </Workbench>
      ) : (
        chat
      )}
      {review && canReview && review.trialId === succeeded && (
        <PublishAgentDialog
          agent={review.agent}
          trialId={review.trialId}
          onClose={() => setReview(null)}
          onPublished={() => setReview(null)}
        />
      )}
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
          {editing && current && (
            <AgentEditor
              agent={current}
              presentation="sheet"
              onBusyChange={setSaving}
              onClose={() => setEditing(false)}
            />
          )}
        </SheetContent>
      </Sheet>
    </section>
  );
}
