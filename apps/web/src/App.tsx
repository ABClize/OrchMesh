import { McpLibrary } from "@/features/mcp/McpLibrary";
import { requestNavigation } from "@/lib/unsavedChanges";
import { BrandMark } from "@/components/brand-mark";
import { initializeTheme } from "@/features/workspace/ThemeToggle";
import type { SkillExample } from "@/features/skills/catalog";
import { SkillLibrary } from "@/features/skills/SkillLibrary";
import { AdminPanel, adminSection } from "@/features/admin/AdminPanel";
import { PersonalSettings } from "@/features/settings/PersonalSettings";
import { ContextLibrary } from "@/features/platform/ContextLibrary";
import { Library } from "@/features/platform/Library";
import {
  usePublishedAgents,
  type AgentChatTarget,
} from "@/features/platform/catalog";
import { McpAccess } from "@/features/platform/McpAccess";
import { AgentUpgrade } from "@/features/platform/AgentUpgrade";
import { Navigation } from "@/features/conversations/Navigation";
import { useConversationSelection } from "@/features/conversations/useConversationSelection";
import {
  useWorkspacePage,
  type Destination,
} from "@/features/workspace/useWorkspacePage";
import { SidebarLayout, useSidebar } from "@/features/workspace/SidebarLayout";
import { Workbench } from "@/features/workspace/Workbench";
import { AccountMenu } from "@/features/workspace/AccountMenu";
import { useFiles } from "@/features/workspace/files";
import { useDetails } from "@/features/observation/detailsStore";
import { QuestionDrafts } from "@/features/chat/QuestionCard";
import { ActivityMenu } from "@/features/observation/Activity";
import {
  lazy,
  Suspense,
  useState,
  useEffect,
  useCallback,
  useRef,
} from "react";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { PanelRight, PanelLeft, SquarePen } from "lucide-react";
import { EntityIcon } from "@/components/entity-icon";
import { api } from "@/lib/api";
import { setToken, watchSession } from "@/lib/session";
import { Button } from "@/components/ui/button";
import { BackButton } from "@/components/back-button";
import { PageBackButton, PageBackProvider } from "@/components/page-back";
import { Button as AffectButton } from "@/components/ui/button-clean";
import { ThinkingLoader } from "@/components/ui/thinking-loader";
import { Input } from "@/components/ui/input";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
  CardFooter,
} from "@/components/ui/card";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { TooltipProvider } from "@/components/ui/tooltip";
const AgentTrial = lazy(() =>
  import("@/features/platform/AgentTrial").then((m) => ({
    default: m.AgentTrial,
  })),
);
const Chat = lazy(() =>
  import("@/features/chat/Chat").then((m) => ({ default: m.Chat })),
);
const DraftChat = lazy(() =>
  import("@/features/chat/DraftChat").then((m) => ({ default: m.DraftChat })),
);
import { useAuth, resetAuthCache } from "@/features/auth/useAuth";
import { chatBusy, useChat } from "@/features/chat/store";

initializeTheme();

function Workspace() {
  const query = useQueryClient();
  const { me, signIn } = useAuth();
  const detailsOpen = useDetails((s) => s.open);
  const {
    size,
    visible,
    toggle,
    setOpened: setShowConversations,
  } = useSidebar(detailsOpen);
  const closePanels = useCallback(() => {
    setShowConversations(false);
    useDetails.getState().close();
  }, [setShowConversations]);
  const { page, destination, activatePage, backPage } = useWorkspacePage(
    me.data?.is_superuser,
    closePanels,
  );
  function navigate(value: Destination, changeSelection?: () => void) {
    requestNavigation(() => {
      if (value === "agents") setAgentDraftId(null);
      activatePage(value);
      changeSelection?.();
    });
  }
  const [skillDraftId, setSkillDraftId] = useState<string | null>(null);
  const [agentDraftId, setAgentDraftId] = useState<string | null>(null);
  const [draftAgent, setDraftAgent] = useState<AgentChatTarget | null>(null);
  const [example, setExample] = useState<SkillExample>();
  const [creatorSkill, setCreatorSkill] = useState<
    "agent-creator" | "skill-creator" | null
  >(null);
  const [creatorInvocation, setCreatorInvocation] = useState(0);
  const [projectId, setProjectId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [starting, setStarting] = useState(false);
  const running = useChat(chatBusy);
  const waitingForInput = useChat(
    (s) => s.status === "waiting" && (s.pending_actions?.length ?? 0) > 0,
  );
  const historyReadOnly = useChat((s) => !!s.read_only);
  const conversations = useQuery({
    queryKey: ["conversations", me.data?.id],
    enabled: !!me.data,
    queryFn: async ({ signal }) => {
      const { data, error } = await api.GET("/api/conversations", { signal });
      if (error) throw new Error("加载对话列表失败");
      return data ?? [];
    },
  });
  const { id, setId, restoring } = useConversationSelection(
    me.data?.id ?? null,
    conversations.data,
  );
  const activityTarget = useRef<{
    conversationId: string;
    taskId: string;
  } | null>(null);
  useEffect(() => {
    // Artifact selection belongs to a conversation, even when directories match.
    useFiles.setState({ open: false, path: null, tabs: [] });
    useDetails.getState().reset();
    const target = activityTarget.current;
    activityTarget.current = null;
    if (target && target.conversationId === id)
      useDetails.getState().show(target);
  }, [id]);
  useEffect(() => {
    function draft(event: Event) {
      const value = (event as CustomEvent<string>).detail;
      requestNavigation(() => {
        setSkillDraftId(value);
        activatePage("skills");
      });
    }
    function agentDraft(event: Event) {
      requestNavigation(() => {
        setAgentDraftId((event as CustomEvent<string>).detail);
        activatePage("agents");
      });
    }
    function creator(event: Event) {
      requestNavigation(() => {
        setCreatorInvocation((value) => value + 1);
        setExample(undefined);
        setDraftAgent(null);
        setCreatorSkill(
          event.type === "orchmesh:agent-creator"
            ? "agent-creator"
            : "skill-creator",
        );
        setError("");
        setId(null);
        setProjectId(null);
        activatePage("chat");
      });
    }
    window.addEventListener("orchmesh:skill-creator", creator);
    window.addEventListener("orchmesh:agent-creator", creator);
    window.addEventListener("orchmesh:agent-draft", agentDraft);
    window.addEventListener("orchmesh:skill-draft", draft);
    return () => {
      window.removeEventListener("orchmesh:skill-creator", creator);
      window.removeEventListener("orchmesh:agent-creator", creator);
      window.removeEventListener("orchmesh:agent-draft", agentDraft);
      window.removeEventListener("orchmesh:skill-draft", draft);
    };
  }, [setId, activatePage]);
  const currentConversation = conversations.data?.find((c) => c.id === id);
  const editableAgent =
    page === "chat" &&
    currentConversation?.agent_id &&
    !currentConversation.archived &&
    !currentConversation.read_only
      ? currentConversation
      : null;
  const trial = editableAgent?.trial_revision != null ? editableAgent : null;
  const live = trial ? null : editableAgent;
  const market = usePublishedAgents(!!live);
  const published = market.data?.find((agent) => agent.id === live?.agent_id);
  const needsUpgrade =
    !!live && published?.published_version !== live.agent_version;
  const workspaceId = id
    ? (currentConversation?.directory_id ?? null)
    : projectId;
  useEffect(() => {
    useFiles.getState().setProject(workspaceId);
  }, [workspaceId, page]);
  useEffect(
    () =>
      watchSession(() => {
        setProjectId(null);
        setSkillDraftId(null);
        setAgentDraftId(null);
        setExample(undefined);
        setDraftAgent(null);
        setCreatorSkill(null);
        setStarting(false);
        useChat.getState().reset();
        useDetails.getState().reset();
        void resetAuthCache(query);
      }),
    [query],
  );
  function clearSession() {
    setStarting(false);
    setToken(null);
    setProjectId(null);
    setExample(undefined);
    setDraftAgent(null);
    useChat.getState().reset();
    useDetails.getState().reset();
    query.setQueryData(["me"], null);
  }
  const busy = signIn.isPending || starting;
  const newChat = (
    agent: AgentChatTarget | null = null,
    sample?: SkillExample,
  ) => {
    requestNavigation(() => {
      setCreatorSkill(null);
      setExample(sample);
      setDraftAgent(agent);
      setError("");
      activatePage("chat");
      setId(null);
      setProjectId(null);
    });
  };
  if (me.isError)
    return (
      <main className="grid min-h-dvh place-items-center">
        <Alert className="max-w-md" variant="destructive">
          <AlertDescription>
            无法连接服务，请检查服务状态后重试。
          </AlertDescription>
          <Button onClick={() => void me.refetch()}>重试</Button>
        </Alert>
      </main>
    );
  if (me.isLoading)
    return (
      <main className="grid min-h-dvh place-items-center">
        <ThinkingLoader phases={["正在连接 OrchMesh"]} phase={0} />
      </main>
    );
  if (!me.data)
    return (
      <main className="grid min-h-dvh place-items-center bg-sidebar p-6">
        <Card className="login-card w-full max-w-md">
          <CardHeader>
            <CardTitle className="text-2xl">
              <h1 className="flex items-center gap-3">
                <BrandMark className="size-10" />
                OrchMesh
              </h1>
            </CardTitle>
            <CardDescription>从这里，继续你的工作。</CardDescription>
          </CardHeader>
          <CardContent>
            <form
              id="login"
              onSubmit={(e) => {
                e.preventDefault();
                const form = new FormData(e.currentTarget);
                signIn.mutate({
                  email: String(form.get("email")),
                  password: String(form.get("password")),
                });
              }}
            >
              <FieldGroup>
                <Field>
                  <FieldLabel htmlFor="email">邮箱</FieldLabel>
                  <Input
                    autoComplete="username"
                    id="email"
                    name="email"
                    type="email"
                    required
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="password">密码</FieldLabel>
                  <Input
                    autoComplete="current-password"
                    id="password"
                    name="password"
                    type="password"
                    required
                  />
                </Field>
                {signIn.error && (
                  <Alert variant="destructive">
                    <AlertDescription>{signIn.error.message}</AlertDescription>
                  </Alert>
                )}
              </FieldGroup>
            </form>
          </CardContent>
          <CardFooter className="flex flex-col gap-4">
            <AffectButton
              size="lg"
              loading={busy}
              className="w-full"
              form="login"
              type="submit"
              disabled={busy}
            >
              {busy ? "正在登录…" : "登录工作空间"}
            </AffectButton>
            <p className="text-xs text-muted-foreground">
              仅限已由管理员创建的账号。
            </p>
          </CardFooter>
        </Card>
      </main>
    );
  const workspace = (
    <div className="workspace-layout">
      <SidebarLayout
        size={size}
        visible={page !== "admin" && visible}
        sidebar={
          <aside id="conversations" className="workspace-sidebar">
            <div className="sidebar-brand">
              <BrandMark className="brand-mark" />
              <span>
                Orch<span className="text-primary">Mesh</span>
              </span>

              <Button
                variant="ghost"
                size="icon"
                className="ml-auto md:hidden"
                aria-label="关闭对话列表"
                onClick={() => setShowConversations(false)}
              >
                <PanelLeft />
              </Button>
            </div>
            <AffectButton
              variant="secondary"
              size="lg"
              className="sidebar-new"
              icon={<SquarePen />}
              disabled={(running && !waitingForInput) || busy}
              onClick={() => newChat()}
            >
              新对话
            </AffectButton>
            <nav aria-label="工作空间导航" className="flex flex-col gap-0.5">
              <Button
                variant={page === "agents" ? "selected" : "ghost"}
                aria-current={page === "agents" ? "page" : undefined}
                className="justify-start"
                onClick={() => navigate("agents")}
              >
                <EntityIcon kind="agent" />
                智能体库
              </Button>
              <Button
                variant={page === "skills" ? "selected" : "ghost"}
                aria-current={page === "skills" ? "page" : undefined}
                className="justify-start"
                onClick={() => navigate("skills")}
              >
                <EntityIcon kind="skill" />
                技能库
              </Button>
              <Button
                variant={page === "mcp" ? "selected" : "ghost"}
                aria-current={page === "mcp" ? "page" : undefined}
                className="justify-start"
                onClick={() => navigate("mcp")}
              >
                <EntityIcon kind="mcp" />
                MCP
              </Button>
              <Button
                variant={page === "context" ? "selected" : "ghost"}
                aria-current={page === "context" ? "page" : undefined}
                className="justify-start"
                onClick={() => navigate("context")}
              >
                <EntityIcon kind="knowledge" />
                知识与记忆
              </Button>
            </nav>
            <Navigation
              ownerId={me.data.id}
              key={me.data.id}
              conversations={conversations.data ?? []}
              loading={conversations.isPending}
              failed={conversations.isError}
              id={page === "chat" ? id : null}
              onSelect={(conversation) => {
                navigate("chat", () => {
                  setError("");
                  setExample(undefined);
                  setDraftAgent(null);
                  setId(conversation.id);
                  setProjectId(conversation.project_id);
                });
              }}
              onArchive={(archivedId) => {
                if (id === archivedId) {
                  setExample(undefined);
                  setDraftAgent(null);
                  setId(null);
                }
              }}
            />
            <AccountMenu
              email={me.data.email}
              isAdmin={me.data.is_superuser}
              onSettings={() => navigate("settings")}
              onAdmin={() => navigate("admin")}
              onLogout={() => requestNavigation(clearSession)}
            />
          </aside>
        }
      >
        <Workbench
          conversationId={id}
          active={page === "chat"}
          readOnly={historyReadOnly || !!currentConversation?.archived}
        >
          <main className="workspace-main">
            <header
              className="chat-header"
              data-resource-page={
                ["agents", "skills", "mcp", "context"].includes(page) ||
                undefined
              }
            >
              {page !== "chat" ? (
                <PageBackButton onFallback={backPage} />
              ) : !id && draftAgent ? (
                <BackButton size="sm" onClick={() => navigate("agents")}>
                  返回智能体库
                </BackButton>
              ) : currentConversation?.archived ? (
                <BackButton
                  size="sm"
                  onClick={() => navigate("settings/archived")}
                >
                  返回归档列表
                </BackButton>
              ) : null}
              {page !== "admin" && (
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label="切换对话列表"
                  aria-expanded={visible}
                  aria-controls="conversations"
                  onClick={toggle}
                >
                  <PanelLeft />
                </Button>
              )}
              <span className="workspace-page-title min-w-0 flex-1 truncate">
                {page === "admin"
                  ? "管理后台"
                  : page === "settings"
                    ? "设置"
                    : page === "chat" && draftAgent
                      ? draftAgent.name
                      : page === "chat" && id
                        ? (conversations.data?.find((c) => c.id === id)
                            ?.title ?? "新对话")
                        : "工作空间"}
              </span>
              {page !== "admin" && (
                <ActivityMenu
                  ownerId={me.data.id}
                  onSelect={(conversationId, taskId) => {
                    navigate("chat", () => {
                      setError("");
                      setExample(undefined);
                      setDraftAgent(null);
                      setProjectId(
                        conversations.data?.find((c) => c.id === conversationId)
                          ?.project_id ?? null,
                      );
                      const target = { conversationId, taskId };
                      if (id === conversationId)
                        useDetails.getState().show(target);
                      else {
                        activityTarget.current = target;
                        setId(conversationId);
                      }
                    });
                  }}
                />
              )}
              {page === "chat" && !needsUpgrade && published?.requires_mcp && (
                <McpAccess agent={published} />
              )}
              {page === "chat" && (
                <Button
                  variant="ghost"
                  size="sm"
                  aria-expanded={detailsOpen}
                  aria-controls="conversation-details"
                  data-details-trigger
                  disabled={!id}
                  onClick={() =>
                    detailsOpen
                      ? useDetails.getState().close()
                      : id && useDetails.getState().show({ conversationId: id })
                  }
                >
                  <PanelRight />
                  详情
                </Button>
              )}
            </header>
            {(error || conversations.error) && (
              <Alert variant="destructive">
                <AlertDescription>
                  {error || conversations.error?.message}
                </AlertDescription>
                {conversations.error && (
                  <Button
                    variant="outline"
                    onClick={() => void conversations.refetch()}
                  >
                    重新读取对话
                  </Button>
                )}
              </Alert>
            )}
            {page === "agents" && (
              <Library
                key={agentDraftId ?? "catalog"}
                initialDraftId={agentDraftId}
                ownerId={me.data.id}
                onUnauthorized={clearSession}
                onStart={newChat}
              />
            )}
            {page === "skills" && (
              <SkillLibrary
                key={skillDraftId ?? "catalog"}
                initialDraftId={skillDraftId}
                onTry={(sample) => newChat(null, sample)}
              />
            )}
            {page === "mcp" && <McpLibrary />}
            {page === "context" && <ContextLibrary />}
            {page === "settings" && (
              <PersonalSettings
                ownerId={me.data.id}
                key={me.data.id}
                section={
                  destination === "settings/archived" ? "archived" : "general"
                }
                onSectionChange={(section) =>
                  navigate(
                    section === "archived" ? "settings/archived" : "settings",
                  )
                }
                conversations={conversations.data ?? []}
                loading={conversations.isPending}
                failed={conversations.isError}
                onRetry={() => void conversations.refetch()}
                onOpen={(conversation) =>
                  navigate("chat", () => {
                    setError("");
                    setExample(undefined);
                    setDraftAgent(null);
                    setId(conversation.id);
                    setProjectId(conversation.project_id);
                  })
                }
                onDeleted={(deletedId) => {
                  if (id === deletedId) {
                    setExample(undefined);
                    setDraftAgent(null);
                    setId(null);
                  }
                }}
              />
            )}
            {page === "admin" && me.data?.is_superuser && (
              <AdminPanel
                section={adminSection(destination)}
                onSectionChange={(next) =>
                  activatePage(next === "overview" ? "admin" : `admin/${next}`)
                }
              />
            )}
            {page === "chat" && (
              <div className="chat-page min-h-0 flex-1 flex-col">
                {restoring && !conversations.error ? (
                  <p className="p-6">正在恢复对话…</p>
                ) : trial?.agent_id ? (
                  <Suspense fallback={<p className="p-6">正在加载试运行…</p>}>
                    <AgentTrial
                      key={trial.id}
                      agentId={trial.agent_id}
                      conversationId={trial.id}
                      ownerId={me.data.id}
                      onUnauthorized={clearSession}
                      onRestarted={setId}
                    />
                  </Suspense>
                ) : id ? (
                  <Suspense fallback={<p className="p-6">正在加载对话…</p>}>
                    {live && needsUpgrade && !running && (
                      <AgentUpgrade
                        key={live.id}
                        conversationId={live.id}
                        version={live.agent_version}
                        published={published}
                        loading={market.isPending}
                        failed={market.isError}
                        onStart={(agent) => newChat({ ...agent, blank: true })}
                      />
                    )}
                    <Chat
                      versionBlocked={
                        (!currentConversation || needsUpgrade) && !running
                      }
                      expectedVersion={live?.agent_version}
                      canDelegate={
                        !live || !!published?.tools?.includes("collaboration")
                      }
                      key={JSON.stringify([
                        me.data.id,
                        id,
                        currentConversation?.archived,
                        live?.agent_version,
                      ])}
                      id={id}
                      ownerId={me.data.id}
                      reasoning={currentConversation?.reasoning ?? "default"}
                      modelId={currentConversation?.model_id}
                      archived={!!currentConversation?.archived}
                      onUnauthorized={clearSession}
                    />
                  </Suspense>
                ) : (
                  <Suspense fallback={<p className="p-6">正在准备工作空间…</p>}>
                    <DraftChat
                      key={`${me.data.id}:${example?.id ?? ""}:${example?.revision ?? ""}:${projectId ?? "default"}:${draftAgent?.published_version ?? "default"}:${draftAgent?.blank ? "blank" : "normal"}:${creatorSkill ? `${creatorSkill}:${creatorInvocation}` : "ordinary"}`}
                      ownerId={me.data.id}
                      projectId={projectId}
                      agent={draftAgent}
                      creatorSkill={creatorSkill}
                      example={example}
                      onBusyChange={setStarting}
                      onStarted={(conversationId) => {
                        setExample(undefined);
                        setCreatorSkill(null);
                        setId(conversationId);
                        setShowConversations(false);
                        void query.invalidateQueries({
                          queryKey: ["conversations"],
                        });
                      }}
                    />
                  </Suspense>
                )}
              </div>
            )}
          </main>
        </Workbench>
      </SidebarLayout>
    </div>
  );
  return (
    <QuestionDrafts key={me.data.id} ownerId={me.data.id}>
      {workspace}
    </QuestionDrafts>
  );
}
export default function App() {
  // Mounted queries and mutations must share a cache across Fast Refresh.
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: { retry: false, refetchOnWindowFocus: false },
        },
      }),
  );
  return (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <PageBackProvider>
          <Workspace />
        </PageBackProvider>
      </TooltipProvider>
    </QueryClientProvider>
  );
}
