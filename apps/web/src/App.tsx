import { McpLibrary } from "@/features/mcp/McpLibrary";
import { requestNavigation } from "@/lib/unsavedChanges";
import { BrandMark } from "@/components/brand-mark";
import { initializeTheme } from "@/features/workspace/ThemeToggle";
import { SkillLibrary } from "@/features/skills/SkillLibrary";
import { AdminPanel } from "@/features/admin/AdminPanel";
import {
  PersonalSettings,
  type SettingsSection,
} from "@/features/settings/PersonalSettings";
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
import { SidebarLayout } from "@/features/workspace/SidebarLayout";
import { Workbench } from "@/features/workspace/Workbench";
import { AccountMenu } from "@/features/workspace/AccountMenu";
import { useFiles } from "@/features/workspace/files";
import { useDetails } from "@/features/observation/detailsStore";
import { lazy, Suspense, useState, useEffect } from "react";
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
import { useChat } from "@/features/chat/store";

initializeTheme();

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
});

function Workspace() {
  const query = useQueryClient();
  const [settingsSection, setSettingsSection] =
    useState<SettingsSection>("general");
  const [page, setPage] = useState<
    "chat" | "agents" | "context" | "settings" | "admin" | "skills" | "mcp"
  >("chat");
  const [pageTrail, setPageTrail] = useState<(typeof page)[]>([]);
  function activatePage(value: typeof page) {
    if (value !== page)
      setPageTrail((trail) => (value === "chat" ? [] : [...trail, page]));
    setPage(value);
    setShowConversations(false);
    useDetails.getState().close();
  }
  function navigate(value: typeof page, changeSelection?: () => void) {
    requestNavigation(() => {
      if (value === "agents") setAgentDraftId(null);
      activatePage(value);
      changeSelection?.();
    });
  }
  function backPage() {
    requestNavigation(() => {
      setPage(pageTrail.at(-1) ?? "chat");
      setPageTrail((trail) => trail.slice(0, -1));
      setShowConversations(false);
      useDetails.getState().close();
    });
  }
  const [skillDraftId, setSkillDraftId] = useState<string | null>(null);
  const [agentDraftId, setAgentDraftId] = useState<string | null>(null);
  const [draftAgent, setDraftAgent] = useState<AgentChatTarget | null>(null);
  const [creatorSkill, setCreatorSkill] = useState<
    "agent-creator" | "skill-creator" | null
  >(null);
  const [creatorInvocation, setCreatorInvocation] = useState(0);
  const [projectId, setProjectId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [showConversations, setShowConversations] = useState(false);
  const detailsOpen = useDetails((s) => s.open);
  const [starting, setStarting] = useState(false);
  const running = useChat((s) => s.status === "running");
  const historyReadOnly = useChat((s) => !!s.read_only);
  const { me, signIn } = useAuth();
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
  useEffect(() => {
    // Artifact selection belongs to a conversation, even when directories match.
    useFiles.setState({ open: false, path: null, tabs: [] });
    useDetails.getState().reset();
  }, [id]);
  useEffect(() => {
    function draft(event: Event) {
      const value = (event as CustomEvent<string>).detail;
      requestNavigation(() => {
        setSkillDraftId(value);
        setPageTrail(["chat"]);
        setPage("skills");
        setShowConversations(false);
        useDetails.getState().close();
      });
    }
    function agentDraft(event: Event) {
      requestNavigation(() => {
        setAgentDraftId((event as CustomEvent<string>).detail);
        setPageTrail(["chat"]);
        setPage("agents");
        setShowConversations(false);
        useDetails.getState().close();
      });
    }
    function creator(event: Event) {
      requestNavigation(() => {
        setCreatorInvocation((value) => value + 1);
        setDraftAgent(null);
        setCreatorSkill(
          event.type === "orchmesh:agent-creator"
            ? "agent-creator"
            : "skill-creator",
        );
        setError("");
        setId(null);
        setProjectId(null);
        setPageTrail([]);
        setPage("chat");
        setShowConversations(false);
        useChat.getState().reset();
        useDetails.getState().close();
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
  }, [setId]);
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
    setDraftAgent(null);
    useChat.getState().reset();
    useDetails.getState().reset();
    query.setQueryData(["me"], null);
  }
  const busy = signIn.isPending || starting;
  const newChat = (agent: AgentChatTarget | null = null) => {
    requestNavigation(() => {
      setCreatorSkill(null);
      setDraftAgent(agent);
      setError("");
      activatePage("chat");
      setId(null);
      setProjectId(null);
      useChat.getState().reset();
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
  return (
    <div
      className="workspace-layout"
      data-sidebar-open={showConversations}
      data-details-open={detailsOpen}
    >
      <SidebarLayout
        showConversations={showConversations}
        hideSidebar={page === "admin"}
        sidebar={
          <aside id="conversations" className="workspace-sidebar">
            <div className="sidebar-brand">
              <BrandMark className="brand-mark" />
              <span>OrchMesh</span>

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
              disabled={running || busy}
              onClick={() => newChat()}
            >
              新对话
            </AffectButton>
            <nav
              aria-label="工作空间导航"
              className="flex flex-col gap-1 px-2 pb-3"
            >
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
              conversations={conversations.data ?? []}
              loading={conversations.isPending}
              failed={conversations.isError}
              id={page === "chat" ? id : null}
              onSelect={(conversation) => {
                navigate("chat", () => {
                  setError("");
                  setDraftAgent(null);
                  setId(conversation.id);
                  setProjectId(conversation.project_id);
                });
              }}
              onArchive={(archivedId) => {
                if (id === archivedId) {
                  setDraftAgent(null);
                  setId(null);
                  useChat.getState().reset();
                }
              }}
            />
            <AccountMenu
              email={me.data.email}
              isAdmin={me.data.is_superuser}
              onSettings={() =>
                navigate("settings", () => setSettingsSection("general"))
              }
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
                  onClick={() =>
                    navigate("settings", () => setSettingsSection("archived"))
                  }
                >
                  返回归档列表
                </BackButton>
              ) : null}
              <Button
                variant="ghost"
                size="icon"
                className="workbench-nav-toggle"
                aria-label="切换对话列表"
                aria-expanded={showConversations}
                aria-controls="conversations"
                onClick={() => setShowConversations(!showConversations)}
              >
                <PanelLeft />
              </Button>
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
              {page === "chat" && !needsUpgrade && published?.requires_mcp && (
                <McpAccess agent={published} />
              )}
              {page === "chat" && (
                <Button
                  variant="outline"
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
              />
            )}
            {page === "mcp" && <McpLibrary />}
            {page === "context" && <ContextLibrary />}
            {page === "settings" && (
              <PersonalSettings
                section={settingsSection}
                onSectionChange={setSettingsSection}
                conversations={conversations.data ?? []}
                loading={conversations.isPending}
                failed={conversations.isError}
                onRetry={() => void conversations.refetch()}
                onOpen={(conversation) =>
                  navigate("chat", () => {
                    setError("");
                    setDraftAgent(null);
                    setId(conversation.id);
                    setProjectId(conversation.project_id);
                  })
                }
                onDeleted={(deletedId) => {
                  if (id === deletedId) {
                    setDraftAgent(null);
                    setId(null);
                    useChat.getState().reset();
                  }
                }}
              />
            )}
            {page === "admin" && me.data?.is_superuser && <AdminPanel />}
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
                        id,
                        currentConversation?.archived,
                        live?.agent_version,
                      ])}
                      id={id}
                      ownerId={me.data.id}
                      reasoning={currentConversation?.reasoning ?? "default"}
                      modelId={currentConversation?.model_id}
                      archived={!!currentConversation?.archived}
                      active={page === "chat"}
                      onUnauthorized={clearSession}
                    />
                  </Suspense>
                ) : (
                  <Suspense fallback={<p className="p-6">正在准备工作空间…</p>}>
                    <DraftChat
                      key={`${me.data.id}:${projectId ?? "default"}:${draftAgent?.published_version ?? "default"}:${draftAgent?.blank ? "blank" : "normal"}:${creatorSkill ? `${creatorSkill}:${creatorInvocation}` : "ordinary"}`}
                      ownerId={me.data.id}
                      projectId={projectId}
                      agent={draftAgent}
                      creatorSkill={creatorSkill}
                      onBusyChange={setStarting}
                      onStarted={(conversationId) => {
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
}
export default function App() {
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
