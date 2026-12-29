import {
  CapabilityContext,
  useCapabilityChoices,
  selectedCapabilities,
  useSkillSelection,
} from "./capabilities";
import { addSkill } from "./CapabilityPicker";
import { useChatModels } from "./useChatModels";
import { ReasoningSettings } from "./ReasoningSettings";
import {
  RequestAuthor,
  RequestTiming,
  RequestTimingProvider,
} from "./RequestTiming";
import { useComposerDraft } from "./useComposerDraft";
import {
  TaskInputs,
  UserUploads,
  type SelectedFile,
} from "../platform/TaskInputs";
import { StoppedQuestion } from "./StoppedQuestion";
import { useTaskUploads } from "../platform/TaskUploads";
import { ChatRunIndicator } from "./ChatQuestions";
import { BackgroundQuestions } from "@/features/observation/Activity";
import { TaskActions } from "@/features/observation/TaskActions";
import { useEffect, useRef, useState } from "react";
import {
  AssistantRuntimeProvider,
  useExternalStoreRuntime,
} from "@assistant-ui/react";
import { useIsMutating, useQueryClient } from "@tanstack/react-query";
import { Welcome } from "./Welcome";
import { ChatTool, ChatToolUIs } from "./AffectTool";
import { ChatToolGroup } from "./ChatToolGroup";
import { messageQuote } from "./quotes";
import { sendPrompt } from "./commands";
import { Thread } from "@/components/assistant-ui/elements/thread.aui";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { api } from "@/lib/api";
import { getToken } from "@/lib/session";
import { Button } from "@/components/ui/button";
import { isActive } from "@/features/observation/model";
import { chatBusy, convertMessage, useChat } from "./store";
import { useChatStream } from "./useChatStream";

const components = {
  Welcome,
  ToolFallback: ChatTool,
  ToolGroup: ChatToolGroup,
  AssistantMessageIndicator: ChatRunIndicator,
  UserMessageHeader: UserUploads,
  UserMessageFooter: StoppedQuestion,
  AssistantMessageHeader: RequestAuthor,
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
  const [transfers, setTransfers] = useState<SelectedFile[]>([]);
  const { draft, storageError, setStorageError } = useComposerDraft(
    ownerId,
    id,
  );
  const state = useChat();
  const savingModel =
    useIsMutating({ mutationKey: ["model-preference", id] }) > 0;
  const readOnly = !!state.read_only || archived;
  const { connection, mounted, refresh, readBack } = useChatStream(
    id,
    onUnauthorized,
  );
  const admission = useRef<Promise<string> | null>(null);
  const pendingStop = useRef<string | null>(null);
  const query = useQueryClient();
  const [sendError, setSendError] = useState<string | null>(null);
  const ready = connection === "ready";
  const busy = chatBusy(state);
  const uploads = useTaskUploads({
    id,
    disabled: !ready || busy,
    transfers: canDelegate ? transfers : [],
    onCancelTransfer: (fileId) =>
      setTransfers((current) => current.filter((file) => file.id !== fileId)),
  });
  const stopping = state.status === "cancelling";
  const notice =
    (typeof connection === "object" && connection.error) ||
    (connection === "reconnecting" && "连接中断，正在重新获取任务进度。") ||
    sendError ||
    state.error ||
    (stopping && "正在停止，等待任务清理完成。") ||
    (state.status === "expired" && "等待已超时。可发送新消息继续。") ||
    (state.status === "cancelled" &&
      "已停止。本轮问题不会自动带入下一轮。已发生的外部操作无法撤销。");

  const catalog = useChatModels(modelId, !readOnly);
  const runtime = useExternalStoreRuntime({
    messages: state.messages,
    convertMessage,
    isRunning: busy,
    activeRunId: isActive(state.status)
      ? (state.task_id ?? undefined)
      : undefined,
    isLoading: connection === "loading",
    isSendDisabled: !ready || busy || uploads.blocked || !catalog.selected,
    isDisabled: readOnly || savingModel || versionBlocked,
    onNew: async (message) => {
      const text = message.content
        .filter((p) => p.type === "text")
        .map((p) => p.text)
        .join("\n");
      let reloaded = false;
      setSendError(null);
      useChat.setState({ submitting: true });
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
            canDelegate ? transfers.map((file) => file.id) : [],
            () => {
              reloaded = true;
              return readBack();
            },
          ),
        );
        const taskId = await admission.current;
        if (!mounted.current) return;
        // A receipt recovered from SSE already has authoritative task state.
        if (!reloaded) {
          useChat.setState({
            task_id: taskId,
            status: "accepted",
            error: null,
            pending_actions: [],
          });
          refresh();
        }
        setSkillSelection((current) =>
          current === skillSelection ? [] : current,
        );
        setTransfers((current) => (current === transfers ? [] : current));
        uploads.clear();
        if (trial) void query.invalidateQueries({ queryKey: ["agents"] });
        void query.invalidateQueries({ queryKey: ["conversations", ownerId] });
      } catch (error) {
        if (!mounted.current) return;
        void query.invalidateQueries({ queryKey: ["agents"] });
        setSendError((error as Error).message);
        throw error;
      } finally {
        if (mounted.current) useChat.setState({ submitting: false });
        admission.current = null;
      }
    },
    onCancel: async () => {
      // Capture this submission before awaiting. A later snapshot may point to
      // a different task, even if the user stays in the same conversation.
      const token = getToken();
      const submitted = admission.current;
      const taskId = submitted
        ? await submitted.catch(() => null)
        : useChat.getState().task_id;
      const canStop = () => {
        const latest = useChat.getState();
        return (
          mounted.current &&
          latest.task_id === taskId &&
          isActive(latest.status) &&
          latest.status !== "cancelling"
        );
      };
      // Navigation can detach this page while the original POST is pending.
      // The stop still belongs to that submission and the same login.
      const detached = submitted && token && !mounted.current;
      if (
        !taskId ||
        getToken() !== token ||
        pendingStop.current === taskId ||
        (!detached && !canStop())
      )
        return;
      pendingStop.current = taskId;
      try {
        const { data, error } = await api.POST(
          "/api/conversations/{conversation_id}/stop",
          {
            params: { path: { conversation_id: id } },
            body: { task_id: taskId },
          },
        );
        if (error) throw error;
        if (data?.status === "cancelling" && canStop())
          useChat.setState({
            status: "cancelling",
            error: null,
            pending_actions: [],
          });
      } catch {
        if (canStop()) useChat.setState({ error: "停止请求失败，请重试。" });
      } finally {
        if (pendingStop.current === taskId) pendingStop.current = null;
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
        <RequestTimingProvider conversationId={id} ownerId={ownerId}>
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
                <AlertDescription>
                  {notice}
                  {(typeof connection === "object" ||
                    connection === "reconnecting") && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => refresh()}
                    >
                      重新连接
                    </Button>
                  )}
                </AlertDescription>
              </Alert>
            )}
            <div className="chat-conversation-view flex min-h-0 flex-1 flex-col">
              <Thread
                components={trial ? trialComponents : components}
                readOnly={readOnly || versionBlocked}
                composerHeader={
                  <>
                    {uploads.header}
                    {!readOnly &&
                      state.status === "waiting" &&
                      (state.pending_actions?.length ?? 0) > 0 && (
                        <p
                          role="status"
                          className="px-3 py-1 text-xs text-muted-foreground"
                        >
                          请先处理上方待办再发送，已输入的内容会保留。也可以新建对话。
                        </p>
                      )}
                  </>
                }
                messagesFooter={
                  <>
                    <TaskActions
                      groups={
                        isActive(state.status) && !stopping
                          ? state.pending_actions
                          : []
                      }
                      notices={state.notices}
                      readOnly={readOnly || !ready}
                    />
                    {!readOnly && (
                      <BackgroundQuestions
                        ownerId={ownerId}
                        conversationId={id}
                      />
                    )}
                  </>
                }
                composerActions={
                  !readOnly ? (
                    <>
                      <TaskInputs
                        id={id}
                        disabled={!ready || busy || uploads.uploading}
                        uploading={uploads.uploading}
                        onUpload={uploads.select}
                        uploadedIds={uploads.uploadedIds}
                        selected={canDelegate ? transfers : []}
                        onSelect={canDelegate ? setTransfers : undefined}
                      />
                      <ReasoningSettings
                        id={id}
                        value={reasoning}
                        catalog={catalog}
                        running={!ready || busy}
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
