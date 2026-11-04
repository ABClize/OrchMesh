import {
  CapabilityContext,
  useCapabilityChoices,
  selectedCapabilities,
  useSkillSelection,
} from "./capabilities";
import { addSkill } from "./CapabilityPicker";
import { ReasoningSettings } from "./ReasoningSettings";
import { useComposerDraft } from "./useComposerDraft";
import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  AssistantRuntimeProvider,
  useExternalStoreRuntime,
  type ThreadMessage,
} from "@assistant-ui/react";
import { Thread } from "@/components/assistant-ui/elements/thread.aui";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { createDraftSender } from "./commands";
import { Welcome, suggestions } from "./Welcome";

const messages: ThreadMessage[] = [];
const components = { Welcome };

export function DraftChat({
  ownerId,
  projectId,
  onStarted,
  onBusyChange,
}: {
  ownerId: string;
  projectId?: string | null;
  onStarted: (id: string) => void;
  onBusyChange: (busy: boolean) => void;
}) {
  const capabilities = useCapabilityChoices();
  const [skillSelection, setSkillSelection] = useSkillSelection(
    ownerId,
    `new:${projectId ?? "default"}`,
  );
  const { draft, storageError, setStorageError } = useComposerDraft(
    ownerId,
    `new:${projectId ?? "default"}`,
  );
  // Retain the newly created conversation if sending fails: retry must not
  // create another empty conversation. Sending is only triggered by the user.
  const sender = useRef(createDraftSender(projectId));
  const mounted = useRef(true);
  const query = useQueryClient();
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      onBusyChange(false);
    };
  }, [onBusyChange]);
  const [modelId, setModelId] = useState<string>();
  const [reasoning, setReasoning] = useState("default");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const runtime = useExternalStoreRuntime({
    messages,
    suggestions,
    isDisabled: sending,
    onNew: async (message) => {
      const text = message.content
        .filter((p) => p.type === "text")
        .map((p) => p.text)
        .join("\n");
      setError("");
      onBusyChange(true);
      setSending(true);
      try {
        const id = await draft.send(text, () =>
          sender.current(
            text,
            false,
            reasoning,
            modelId,
            selectedCapabilities(text, {
              skills: skillSelection,
            }),
          ),
        );
        setSkillSelection([]);
        void query.invalidateQueries({ queryKey: ["conversations", ownerId] });
        if (mounted.current) onStarted(id);
      } catch (cause) {
        if (mounted.current) setError((cause as Error).message);
        throw cause;
      } finally {
        if (mounted.current) {
          onBusyChange(false);
          setSending(false);
        }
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
        choices: capabilities.data,
        loading: capabilities.isPending,
        failed: capabilities.isError,
        selectSkill: (item) =>
          setSkillSelection((previous) => addSkill(previous, item)),
      }}
    >
      <AssistantRuntimeProvider runtime={runtime}>
        {storageError && (
          <Alert>
            <AlertDescription>
              浏览器无法保存草稿，刷新前请先复制输入内容。
            </AlertDescription>
          </Alert>
        )}
        {error && (
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        <Thread
          components={components}
          composerActions={
            <ReasoningSettings
              value={reasoning}
              modelId={modelId}
              onModelChange={setModelId}
              onChange={setReasoning}
              running={sending}
            />
          }
        />
      </AssistantRuntimeProvider>
    </CapabilityContext.Provider>
  );
}
