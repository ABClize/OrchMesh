import {
  CapabilityContext,
  useCapabilityChoices,
  selectedCapabilities,
  useSkillSelection,
} from "./capabilities";
import { addSkill } from "./CapabilityPicker";
import { skillDirective, skillSegments } from "./skillTokens";
import { ReasoningSettings } from "./ReasoningSettings";
import { useComposerDraft } from "./useComposerDraft";
import { useEffect, useMemo, useRef, useState } from "react";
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
import { McpAccess } from "@/features/platform/McpAccess";
import type { AgentChatTarget } from "@/features/platform/catalog";

const messages: ThreadMessage[] = [];

export function DraftChat({
  ownerId,
  projectId,
  agent,
  creatorSkill = null,
  onStarted,
  onBusyChange,
}: {
  ownerId: string;
  projectId?: string | null;
  agent?: AgentChatTarget | null;
  creatorSkill?: "agent-creator" | "skill-creator" | null;
  onStarted: (id: string) => void;
  onBusyChange: (busy: boolean) => void;
}) {
  const scope = creatorSkill
    ? `new:${creatorSkill}`
    : agent
      ? `new:agent:${agent.id}:${agent.published_version}${agent.blank ? ":blank" : ""}`
      : `new:${projectId ?? "default"}`;
  const [error, setError] = useState("");
  const components = useMemo(
    () => ({
      Welcome: agent
        ? () => (
            <div className="chat-welcome">
              <h1 className="text-2xl font-medium">{agent.name}</h1>
              <p>{agent.description}</p>
              <p>
                当前版本 {agent.published_version.slice(0, 8)}
                ，发送第一条消息后开始新对话。
                {agent.blank &&
                  "此对话不继承原有历史和文件，也不读写个人记忆。"}
              </p>
              {agent.requires_mcp && (
                <McpAccess agent={agent} onGranted={() => setError("")} />
              )}
            </div>
          )
        : Welcome,
    }),
    [agent],
  );
  const capabilities = useCapabilityChoices();
  const [skillSelection, setSkillSelection] = useSkillSelection(ownerId, scope);
  const { draft, storageError, setStorageError } = useComposerDraft(
    ownerId,
    scope,
  );
  // Retain the newly created conversation if sending fails: retry must not
  // create another empty conversation. Sending is only triggered by the user.
  const sender = useRef(createDraftSender(projectId, agent ?? undefined));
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
  const [creatorReady, setCreatorReady] = useState(!creatorSkill);
  const creator = capabilities.data?.skills.find(
    (skill) => skill.name === creatorSkill && skill.kind === "published",
  );
  const runtime = useExternalStoreRuntime({
    messages,
    suggestions: agent ? [] : suggestions,
    isDisabled: sending || !creatorReady,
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
        if (agent)
          void query.invalidateQueries({ queryKey: ["agents", "market"] });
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
  useEffect(() => {
    if (!creator || creatorReady) return;
    const text = composer.getState().text;
    const existing = skillSegments(text).some(
      (segment) =>
        segment.kind === "mention" &&
        segment.type === "skill" &&
        segment.label === creator.name,
    );
    if (!existing) {
      setSkillSelection((previous) => addSkill(previous, creator));
      const gesture = new RegExp(`(^|\\s)/${creator.name}(?=\\s|$)`);
      composer.setText(
        gesture.test(text)
          ? text.replace(
              gesture,
              (_, space: string) => `${space}${skillDirective(creator)}`,
            )
          : `${skillDirective(creator)} ${text}`,
      );
    }
    setCreatorReady(true);
  }, [creator, creatorReady, composer, setSkillSelection]);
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
        {creatorSkill && !creatorReady && !capabilities.isPending && (
          <Alert variant="destructive">
            <AlertDescription>
              {capabilities.isError
                ? "读取技能失败，请刷新页面重试。"
                : `请先在技能库添加并启用 ${creatorSkill}，然后重新打开创建入口。`}
            </AlertDescription>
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
