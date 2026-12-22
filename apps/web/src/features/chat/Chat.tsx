import {
  CapabilityContext,
  useCapabilityChoices,
  selectedCapabilities,
  useSkillSelection,
} from "./capabilities";
import { addSkill } from "./CapabilityPicker";
import { ReasoningSettings } from "./ReasoningSettings";
import { RequestTiming, RequestTimingProvider } from "./RequestTiming";
import { useComposerDraft } from "./useComposerDraft";
import { TaskInputs } from "../platform/TaskInputs";
import { ChatRunIndicator } from "./ChatQuestions";
import { TaskActions } from "@/features/observation/TaskActions";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  AssistantRuntimeProvider,
  useExternalStoreRuntime,
} from "@assistant-ui/react";
import { useIsMutating, useQueryClient } from "@tanstack/react-query";
import { Welcome, suggestions } from "./Welcome";
import { ChatTool, ChatToolUIs } from "./AffectTool";
import { ChatToolGroup } from "./ChatToolGroup";
import { messageQuote } from "./quotes";
import { sendPrompt } from "./commands";
import { Thread } from "@/components/assistant-ui/elements/thread.aui";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { api } from "@/lib/api";
import { connectEvents } from "@/lib/events";
import { toThreadMessages, useChat, type Snapshot } from "./store";

class HistoryBusy extends Error {}

const components = {
  Welcome,
  ToolFallback: ChatTool,
  ToolGroup: ChatToolGroup,
  AssistantMessageIndicator: ChatRunIndicator,
  AssistantMessageFooter: RequestTiming,
};

function TrialWelcome() {
  return (
    <div className="chat-welcome">
      <h2 className="text-2xl font-medium">用一个实际任务测试草稿</h2>
      <p>检查回答、工具调用和技能是否符合预期，再继续修改草稿。</p>
    </div>
  );
}
const trialComponents = { ...components, Welcome: TrialWelcome };

export function Chat({
  id,
  ownerId,
  onUnauthorized,
  archived = false,
  reasoning = "default",
  modelId,
  trial = false,
  canDelegate = true,
  versionBlocked = false,
  expectedVersion,
}: {
  id: string;
  ownerId: string;
  onUnauthorized: () => void;
  active?: boolean;
  archived?: boolean;
  reasoning?: string;
  modelId?: string | null;
  trial?: boolean;
  canDelegate?: boolean;
  versionBlocked?: boolean;
  expectedVersion?: string | null;
}) {
  const capabilities = useCapabilityChoices(id);
  const [skillSelection, setSkillSelection] = useSkillSelection(ownerId, id);
  const [delegableIds, setDelegableIds] = useState<string[]>([]);
  const { draft, storageError, setStorageError } = useComposerDraft(
    ownerId,
    id,
  );
  const state = useChat();
  const savingModel =
    useIsMutating({ mutationKey: ["model-preference", id] }) > 0;
  const readOnly = !!state.read_only || archived;
  const mounted = useRef(true);
  const admission = useRef<Promise<string> | null>(null);
  const query = useQueryClient();
  const source = useRef<AbortController | null>(null);
  const [loading, setLoading] = useState(true);
  const [connectionError, setConnectionError] = useState(false);
  const notice =
    state.error ||
    (connectionError && "连接中断，正在重新获取任务进度。") ||
    (state.stopping && "正在停止，等待任务清理完成。") ||
    (state.status === "expired" && "等待已超时。可发送新消息继续。") ||
    (state.status === "cancelled" && "已停止。已经发生的外部操作无法撤销。");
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
        if (value.type === "snapshot" || value.type === "task") {
          if (value.type === "snapshot") useChat.getState().snapshot(value);
          else useChat.getState().updateTask(value);
          if (value.status !== "running") {
            void query.invalidateQueries({ queryKey: ["workspace"] });
            void query.invalidateQueries({ queryKey: ["conversations"] });
            void query.invalidateQueries({ queryKey: ["capabilities"] });
            return true;
          }
        }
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
    suggestions: messages.length === 0 && !trial ? suggestions : [],
    convertMessage: (message) => message,
    isRunning: state.status === "running",
    isLoading: loading,
    isDisabled: readOnly || savingModel || versionBlocked,
    onNew: async (message) => {
      const text = message.content
        .filter((p) => p.type === "text")
        .map((p) => p.text)
        .join("\n");
      useChat.setState({
        status: "running",
        error: null,
        stopping: false,
        run_id: null,
        pending_actions: [],
      });
      try {
        admission.current = draft.send(text, () =>
          sendPrompt(
            id,
            text,
            selectedCapabilities(text, {
              skills: skillSelection,
            }),
            messageQuote(message.metadata),
            expectedVersion,
            canDelegate ? delegableIds : [],
          ),
        );
        const taskId = await admission.current;
        if (!mounted.current) return;
        useChat.setState({ run_id: taskId });
        setSkillSelection([]);
        setDelegableIds([]);
        if (trial) void query.invalidateQueries({ queryKey: ["agents"] });
        void query.invalidateQueries({ queryKey: ["conversations", ownerId] });
        subscribe();
      } catch (error) {
        if (!mounted.current) return;
        void query.invalidateQueries({ queryKey: ["agents"] });
        useChat.setState({ status: "failed", error: (error as Error).message });
        throw error;
      } finally {
        admission.current = null;
      }
    },
    onCancel: async () => {
      // Capture this submission before awaiting. A later snapshot may point to
      // a different task, even if the user stays in the same conversation.
      const taskId = admission.current
        ? await admission.current.catch(() => null)
        : useChat.getState().run_id;
      if (!taskId || useChat.getState().stopping) return;
      try {
        const { data, error } = await api.POST(
          "/api/conversations/{conversation_id}/stop",
          {
            params: { path: { conversation_id: id } },
            body: { task_id: taskId },
          },
        );
        if (error) throw error;
        const latest = useChat.getState();
        if (
          mounted.current &&
          data?.status === "cancelling" &&
          latest.run_id === taskId &&
          latest.status === "running"
        )
          useChat.setState({
            stopping: true,
            error: null,
            pending_actions: [],
          });
      } catch {
        const latest = useChat.getState();
        if (
          mounted.current &&
          latest.run_id === taskId &&
          latest.status === "running"
        )
          useChat.setState({ error: "停止请求失败，请重试。" });
      }
    },
  });
  const composer = runtime.thread.composer;
  useEffect(
    () => draft.attach(composer, setStorageError),
    [draft, composer, setStorageError],
  );
  return (
    <CapabilityContext.Provider
      value={{
        authorId:
          readOnly || trial || expectedVersion || versionBlocked
            ? undefined
            : ownerId,
        choices: capabilities.data,
        loading: capabilities.isPending,
        failed: capabilities.isError,
        selectSkill: (item) =>
          setSkillSelection((previous) => addSkill(previous, item)),
      }}
    >
      <AssistantRuntimeProvider runtime={runtime}>
        <ChatToolUIs />
        <RequestTimingProvider conversationId={id}>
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
            {notice && (
              <Alert className="mx-auto mt-3 max-w-3xl">
                <AlertDescription>{notice}</AlertDescription>
              </Alert>
            )}
            <div className="chat-conversation-view flex min-h-0 flex-1 flex-col">
              <Thread
                components={trial ? trialComponents : components}
                readOnly={readOnly || versionBlocked}
                messagesFooter={
                  <TaskActions
                    groups={
                      state.status === "running" && !state.stopping
                        ? state.pending_actions
                        : []
                    }
                    notices={state.notices}
                    readOnly={readOnly || connectionError || !!state.error}
                  />
                }
                composerActions={
                  !readOnly ? (
                    <>
                      <TaskInputs
                        id={id}
                        disabled={loading || state.status === "running"}
                        selected={canDelegate ? delegableIds : []}
                        onSelect={canDelegate ? setDelegableIds : undefined}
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
        </RequestTimingProvider>
      </AssistantRuntimeProvider>
    </CapabilityContext.Provider>
  );
}
