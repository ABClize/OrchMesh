import { DeleteAgentDialog } from "./DeleteAgentDialog";
import { lazy, Suspense, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { Button } from "@/components/ui/button";
import { Plus, Search } from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { ResourceEmpty } from "@/components/resource-empty";
import { PageBack } from "@/components/page-back";
import { Input } from "@/components/ui/input";
import { LoadingNotice } from "@/components/loading-notice";
import { AgentCard } from "./AgentCard";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { AgentEditor } from "./AgentEditor";
import { AgentComments } from "./AgentComments";
import { useCatalogAction, type Agent, type AgentChatTarget } from "./catalog";
const AgentTrial = lazy(() =>
  import("./AgentTrial").then((m) => ({ default: m.AgentTrial })),
);
export function Library({
  onStart,
  initialDraftId,
  ownerId,
  onUnauthorized,
}: {
  onStart: (agent: AgentChatTarget) => Promise<void>;
  initialDraftId?: string | null;
  ownerId: string;
  onUnauthorized: () => void;
}) {
  const [trial, setTrial] = useState<{
    agent: Agent;
    conversationId: string;
  } | null>(null);
  const [opening, setOpening] = useState(initialDraftId ?? null);
  const detail = useQuery({
    queryKey: ["agents", "draft", opening],
    enabled: !!opening,
    queryFn: ({ signal }) =>
      platformRequest<Agent>(`/agents/${opening}`, "GET", undefined, signal),
  });
  const [deleting, setDeleting] = useState<Agent | null>(null);
  const [search, setSearch] = useState("");
  const [tab, setTab] = useState(initialDraftId ? "mine" : "market");
  const [notice, setNotice] = useState("");
  const [comments, setComments] = useState<Agent | null>(null);
  const [editing, setEditing] = useState<Agent | null>(null);
  const editor = editing ?? (opening ? detail.data : null);
  const [publishing, setPublishing] = useState<Agent | null>(null);
  const { busy, error, action } = useCatalogAction();
  const mine = useQuery({
    queryKey: ["agents", "mine"],
    queryFn: ({ signal }) =>
      platformRequest<Agent[]>("/agents?mine=true", "GET", undefined, signal),
  });
  const market = useQuery({
    queryKey: ["agents", "market"],
    queryFn: ({ signal }) =>
      platformRequest<Agent[]>("/agents", "GET", undefined, signal),
  });
  const matchesSearch = (agent: Agent) =>
    `${agent.name} ${agent.description} ${agent.id}`
      .toLowerCase()
      .includes(search.trim().toLowerCase());
  if (trial)
    return (
      <Suspense fallback={<LoadingNotice label="正在准备草稿试运行…" />}>
        <AgentTrial
          agent={trial.agent}
          conversationId={trial.conversationId}
          ownerId={ownerId}
          onUnauthorized={onUnauthorized}
          onClose={() => setTrial(null)}
          onRestarted={(conversationId) =>
            setTrial({ ...trial, conversationId })
          }
        />
      </Suspense>
    );
  return (
    <section className="platform-page">
      {opening && !editor && (
        <PageBack onClick={() => setOpening(null)}>返回智能体库</PageBack>
      )}
      {deleting && (
        <DeleteAgentDialog
          agent={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={() => setDeleting(null)}
        />
      )}
      <div className="platform-page-inner agent-library">
        {opening && detail.isPending ? (
          <LoadingNotice label="正在读取智能体…" />
        ) : opening && detail.error ? (
          <Alert variant="destructive">
            <AlertDescription>{detail.error.message}</AlertDescription>
            <Button variant="outline" onClick={() => void detail.refetch()}>
              重新读取
            </Button>
          </Alert>
        ) : editor ? (
          <AgentEditor
            key={editor.id}
            agent={editor}
            onClose={() => {
              setEditing(null);
              setOpening(null);
            }}
            onSaved={() => setNotice("草稿已保存，可试运行确认后再发布。")}
          />
        ) : (
          <div className="flex flex-col gap-6">
            <PageHeader
              kind="agent"
              title="智能体库"
              description="选择一个智能体开始对话，或创建自己的智能体。"
              actions={
                <Button
                  disabled={busy}
                  onClick={() =>
                    window.dispatchEvent(new Event("orchmesh:agent-creator"))
                  }
                >
                  <Plus data-icon="inline-start" />
                  创建智能体
                </Button>
              }
            />
            {error && (
              <Alert variant="destructive">
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}
            {notice && (
              <p role="status" className="text-sm text-muted-foreground">
                {notice}
              </p>
            )}
            <Tabs value={tab} onValueChange={setTab}>
              <div className="agent-library-toolbar">
                <TabsList aria-label="智能体来源">
                  <TabsTrigger value="market">智能体广场</TabsTrigger>
                  <TabsTrigger value="mine">我的智能体</TabsTrigger>
                </TabsList>
                <div className="agent-library-search">
                  <Search aria-hidden="true" />
                  <Input
                    aria-label="搜索智能体"
                    placeholder="搜索名称、简介或编号…"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                </div>
              </div>
              {(
                [
                  ["market", market],
                  ["mine", mine],
                ] as const
              ).map(([kind, request]) => (
                <TabsContent
                  key={kind}
                  value={kind}
                  className="flex flex-col gap-4"
                >
                  {request.isLoading && (
                    <LoadingNotice
                      label="正在读取智能体…"
                      className="min-h-16"
                    />
                  )}
                  {request.error && (
                    <Alert variant="destructive">
                      <AlertDescription>
                        {request.error.message}
                      </AlertDescription>
                      <Button
                        variant="outline"
                        onClick={() => void request.refetch()}
                      >
                        重新读取
                      </Button>
                    </Alert>
                  )}
                  {request.data && (
                    <>
                      <p
                        className="text-xs text-muted-foreground"
                        role="status"
                      >
                        {request.data.filter(matchesSearch).length} 个智能体
                        {search.trim() ? "符合搜索" : ""}
                      </p>
                      <div className="agent-library-grid">
                        {request.data.filter(matchesSearch).map((agent) => (
                          <AgentCard
                            key={agent.id}
                            agent={agent}
                            onDelete={() => setDeleting(agent)}
                            mine={kind === "mine"}
                            busy={busy}
                            onStart={(draft) =>
                              void action(() =>
                                draft
                                  ? platformRequest<{ id: string }>(
                                      "/conversations",
                                      "POST",
                                      { agent_id: `draft:${agent.id}` },
                                    ).then((conversation) => {
                                      setTrial({
                                        agent,
                                        conversationId: conversation.id,
                                      });
                                    })
                                  : (async () => {
                                      const published = market.data?.find(
                                        (item) => item.id === agent.id,
                                      );
                                      if (!published)
                                        throw new Error(
                                          "无法读取已发布的智能体，请刷新列表后重试。",
                                        );
                                      await onStart(published);
                                    })(),
                              )
                            }
                            onEdit={() => {
                              setNotice("");
                              setEditing(agent);
                            }}
                            onPublish={() => setPublishing(agent)}
                            onComments={() => setComments(agent)}
                          />
                        ))}
                      </div>
                      {!request.data.some(matchesSearch) && (
                        <ResourceEmpty
                          kind="agent"
                          title={
                            search.trim()
                              ? "没有找到匹配的智能体"
                              : kind === "mine"
                                ? "还没有自己的智能体"
                                : "暂无已发布的智能体"
                          }
                          description={
                            search.trim()
                              ? "换个关键词，或清空搜索查看全部"
                              : "描述它负责的工作，开始创建你的智能体"
                          }
                          action={
                            search.trim() ? (
                              <Button
                                variant="outline"
                                onClick={() => setSearch("")}
                              >
                                清空搜索
                              </Button>
                            ) : (
                              <Button
                                variant="outline"
                                onClick={() =>
                                  window.dispatchEvent(
                                    new Event("orchmesh:agent-creator"),
                                  )
                                }
                              >
                                开始创建
                              </Button>
                            )
                          }
                        />
                      )}
                    </>
                  )}
                </TabsContent>
              ))}
            </Tabs>
          </div>
        )}
        <Dialog
          open={!!comments}
          onOpenChange={(open) => {
            if (!open) setComments(null);
          }}
        >
          <DialogContent className="max-h-[80vh] overflow-y-auto">
            <DialogHeader>
              <DialogTitle>{comments?.name} · 评论</DialogTitle>
              <DialogDescription>查看使用反馈与讨论。</DialogDescription>
            </DialogHeader>
            {comments && <AgentComments agentId={comments.id} />}
          </DialogContent>
        </Dialog>
        <Dialog
          open={!!publishing}
          onOpenChange={(value) => {
            if (!value && !busy) setPublishing(null);
          }}
        >
          <DialogContent className="max-h-[85dvh] overflow-y-auto">
            <DialogHeader>
              <DialogTitle>
                确认发布 {publishing?.name} · {publishing?.id.slice(0, 8)}
              </DialogTitle>
              <DialogDescription>
                先试运行，确认结果符合预期后再发布。其他用户将能使用这个版本；之后编辑草稿不会改变已发布的内容。
              </DialogDescription>
            </DialogHeader>
            <p className="whitespace-pre-wrap break-words text-sm">
              {publishing?.draft.instructions}
            </p>
            {!!publishing?.draft.mcps?.length && (
              <Alert>
                <AlertDescription>
                  已绑定 {publishing.draft.mcps.length} 个
                  MCP。发布后，所有使用者将共用这些连接，并使用连接账户的权限。
                </AlertDescription>
              </Alert>
            )}
            {error && (
              <Alert variant="destructive">
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}
            <Button
              disabled={busy}
              onClick={() => {
                if (publishing)
                  void action(async () => {
                    await platformRequest(
                      `/agents/${publishing.id}/publish`,
                      "POST",
                      { confirm: true },
                    );
                    setPublishing(null);
                    setNotice("已发布。之后开始的新对话将使用这个版本。");
                  });
              }}
            >
              确认发布
            </Button>
          </DialogContent>
        </Dialog>
      </div>
    </section>
  );
}
