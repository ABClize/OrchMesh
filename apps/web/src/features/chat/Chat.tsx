import { ReasoningSettings } from "./ReasoningSettings";
import { useComposerDraft } from "./useComposerDraft";
import { TaskInputs } from "../platform/TaskInputs";
import { Button } from "@/components/ui/button";
import { useConversationGraph } from "@/features/observation/ConversationGraph";
import { scopeGraph } from "@/features/observation/model";
import { FeedNotice } from "@/features/observation/Feedback";
import { useDetails } from "@/features/observation/detailsStore";
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type PropsWithChildren,
} from "react";
import {
  AssistantRuntimeProvider,
  useExternalStoreRuntime,
} from "@assistant-ui/react";
import { useIsMutating, useQueryClient } from "@tanstack/react-query";
import { Welcome, suggestions } from "./Welcome";
import { AffectTool } from "./AffectTool";
import { sendPrompt } from "./commands";
import { Thread } from "@/components/assistant-ui/elements/thread.aui";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { api } from "@/lib/api";
import { connectEvents } from "@/lib/events";
import { toThreadMessages, useChat, type Snapshot } from "./store";
import {
  DetailsActionsProvider,
  ReplyDetailsAction,
} from "./ReplyDetailsAction";

class HistoryBusy extends Error {}

function ToolCards({ children }: PropsWithChildren) {
  return <div className="flex flex-col gap-2">{children}</div>;
}
const components = {
  Welcome,
  ToolFallback: AffectTool,
  ToolGroup: ToolCards,
  AssistantMessageFooter: ReplyDetailsAction,
};

export function Chat({
  id,
  ownerId,
  onUnauthorized,
  active = true,
  archived = false,
  reasoning = "default",
  modelId,
}: {
  id: string;
  ownerId: string;
  onUnauthorized: () => void;
  active?: boolean;
  archived?: boolean;
  reasoning?: string;
  modelId?: string | null;
}) {
  const { draft, storageError, setStorageError } = useComposerDraft(
    ownerId,
    id,
  );
  const state = useChat();
  const savingModel =
    useIsMutating({ mutationKey: ["model-preference", id] }) > 0;
  const readOnly = !!state.read_only || archived;
  const graph = useConversationGraph(id, active);
  const latestRoot = graph.data.calls.filter((c) => !c.parent_id).at(-1);
  const latest = scopeGraph(graph.data, latestRoot?.id ?? null);
  const waiting = latest.calls.filter((c) => c.activity === "waiting_user");
  const mounted = useRef(true);
  const query = useQueryClient();
  const source = useRef<AbortController | null>(null);
  const [loading, setLoading] = useState(true);
  const [connectionError, setConnectionError] = useState(false);
  const messages = useMemo(
    () => toThreadMessages(state.messages, state.status),
    [state.messages, state.status],
  );

  function subscribe() {
    if (!mounted.current) return;
    source.current?.abort();
    source.current = connectEvents(`/api/conversations/${id}/events`, {
      update(data) {
        setConnectionError(false);
        const value = JSON.parse(data);
        if (value.type === "snapshot") {
          useChat.getState().snapshot(value);
          if (value.status !== "running") {
            void query.invalidateQueries({ queryKey: ["workspace"] });
            void query.invalidateQueries({ queryKey: ["conversations"] });
            return true;
          }
        } else if (value.type === "agent")
          useChat.getState().event(value.event);
        return false;
      },
      disconnected: () => setConnectionError(true),
      failed: (message) => {
        setConnectionError(false);
        useChat.setState({ error: message });
      },
      unauthorized: onUnauthorized,
    });
  }

  useEffect(() => {
    let alive = true;
    mounted.current = true;
    useChat.getState().reset();
    setLoading(true);
    void query
      .fetchQuery({
        queryKey: ["snapshot", id],
        staleTime: 0,
        retry: (count, error) => error instanceof HistoryBusy && count < 3,
        retryDelay: 1000,
        queryFn: async ({ signal }) => {
          const { data, error, response } = await api.GET(
            "/api/conversations/{conversation_id}",
            { params: { path: { conversation_id: id } }, signal },
          );
          if (response.status === 409)
            throw new HistoryBusy("执行环境正在读取，请重新打开对话。");
          if (error) throw new Error("读取对话失败，请稍后重试。");
          return data as Snapshot;
        },
      })
      .then((data) => {
        if (!alive) return;
        useChat.getState().snapshot(data);
        if (data.status === "running") subscribe();
      })
      .catch((error: Error) => {
        if (alive) useChat.setState({ error: error.message });
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
      mounted.current = false;
      source.current?.abort();
      useChat.getState().reset();
    };
    // Chat is keyed by conversation, keeping subscription ownership local.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  const runtime = useExternalStoreRuntime({
    messages,
    suggestions: messages.length === 0 ? suggestions : [],
    convertMessage: (message) => message,
    isRunning: state.status === "running",
    isLoading: loading,
    isDisabled: readOnly || savingModel,
    onNew: async (message) => {
      const text = message.content
        .filter((p) => p.type === "text")
        .map((p) => p.text)
        .join("\n");
      useChat.setState({ status: "running", error: null });
      try {
        await draft.send(text, () => sendPrompt(id, text));
        void query.invalidateQueries({ queryKey: ["conversations", ownerId] });
        if (!mounted.current) return;
        subscribe();
      } catch (error) {
        if (!mounted.current) return;
        useChat.setState({ status: "failed", error: (error as Error).message });
        throw error;
      }
    },
    onCancel: async () => {
      const { error } = await api.POST(
        "/api/conversations/{conversation_id}/stop",
        { params: { path: { conversation_id: id } } },
      );
      if (error && mounted.current)
        useChat.setState({ error: "停止请求失败，请重试。" });
    },
  });
  const composer = runtime.thread.composer;
  useEffect(
    () => draft.attach(composer, setStorageError),
    [draft, composer, setStorageError],
  );
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <DetailsActionsProvider conversationId={id}>
        <div className="flex min-h-0 flex-1 flex-col">
          {storageError && (
            <Alert className="mx-auto mt-3 max-w-3xl">
              <AlertDescription>
                浏览器无法保存草稿，刷新前请先复制输入内容。
              </AlertDescription>
            </Alert>
          )}
          {readOnly && (
            <Alert className="mx-auto mt-3 max-w-3xl">
              <AlertDescription>
                {archived
                  ? "此对话已归档，恢复后可继续。"
                  : "此对话仅供查看。要继续，请从菜单选择「在新对话继续」。"}
              </AlertDescription>
            </Alert>
          )}
          {state.history_notice && (
            <Alert className="mx-auto mt-3 max-w-3xl">
              <AlertDescription>{state.history_notice}</AlertDescription>
            </Alert>
          )}
          {(state.error || connectionError || state.status === "stopped") && (
            <Alert className="mx-auto mt-3 max-w-3xl">
              <AlertDescription>
                {state.error ||
                  (connectionError
                    ? "连接中断，正在重连；任务仍在后台运行。"
                    : "已停止。已经完成的文件操作不会回滚。")}
              </AlertDescription>
            </Alert>
          )}
          {waiting.length > 0 && (
            <div className="px-4 pt-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() =>
                  useDetails.getState().show({
                    conversationId: id,
                    taskId: waiting[0].id,
                    tab: "process",
                  })
                }
              >
                {waiting.length} 个任务待回答
              </Button>
            </div>
          )}
          <div className="px-4 pt-2">
            <FeedNotice {...graph} />
          </div>
          <div className="chat-conversation-view flex min-h-0 flex-1 flex-col">
            <Thread
              components={components}
              readOnly={readOnly}
              composerActions={
                !readOnly ? (
                  <>
                    <TaskInputs
                      id={id}
                      disabled={loading || state.status === "running"}
                    />
                    <ReasoningSettings
                      id={id}
                      value={reasoning}
                      modelId={modelId}
                      running={loading || state.status === "running"}
                    />
                  </>
                ) : undefined
              }
            />
          </div>
        </div>
      </DetailsActionsProvider>
    </AssistantRuntimeProvider>
  );
}
