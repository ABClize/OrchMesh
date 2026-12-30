import {
  CapabilityContext,
  useCapabilityChoices,
  selectedCapabilities,
  useSkillSelection,
} from "./capabilities";
import { addSkill } from "./CapabilityPicker";
import type { SkillExample } from "../skills/catalog";
import { skillDirective, skillSegments } from "./skillTokens";
import { useChatModels } from "./useChatModels";
import { ReasoningSettings } from "./ReasoningSettings";
import { useComposerDraft } from "./useComposerDraft";
import { useFirstMessage } from "./useFirstMessage";
import { useEffect, useEffectEvent, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  AssistantRuntimeProvider,
  useExternalStoreRuntime,
  type ThreadMessage,
} from "@assistant-ui/react";
import { Thread } from "@/components/assistant-ui/elements/thread.aui";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { ChatIntro, Welcome, CreatorWelcome } from "./Welcome";
import { McpAccess } from "@/features/platform/McpAccess";
import { AddTaskFiles } from "@/features/platform/TaskInputs";
import { useTaskUploads } from "@/features/platform/TaskUploads";
import type { AgentChatTarget } from "@/features/platform/catalog";

const messages: ThreadMessage[] = [];

export function DraftChat({
  ownerId,
  projectId,
  agent,
  creatorSkill = null,
  example,
  onStarted,
  onBusyChange,
}: {
  ownerId: string;
  projectId?: string | null;
  agent?: AgentChatTarget | null;
  example?: SkillExample;
  creatorSkill?: "agent-creator" | "skill-creator" | null;
  onStarted: (id: string) => void;
  onBusyChange: (busy: boolean) => void;
}) {
  const scope = example
    ? `new:example:${example.id}:${example.revision}`
    : creatorSkill
      ? `new:${creatorSkill}`
      : agent
        ? `new:agent:${agent.id}:${agent.published_version}${agent.blank ? ":blank" : ""}`
        : `new:${projectId ?? "default"}`;
  const [error, setError] = useState("");
  const first = useFirstMessage(ownerId, scope, projectId, agent ?? undefined);
  const { modelId, reasoning } = first;
  const capabilities = useCapabilityChoices();
  const creator = capabilities.data?.skills.find(
    (skill) =>
      skill.kind === "published" &&
      (example
        ? skill.id === example.id && skill.revision === example.revision
        : skill.name === creatorSkill),
  );
  const components = useMemo(
    () => ({
      Welcome: agent
        ? () => (
            <div className="chat-start">
              <ChatIntro
                name={agent.name}
                caption={`当前版本 ${agent.published_version.slice(0, 8)}`}
                description={agent.description}
              />
              <p className="text-sm text-muted-foreground">
                发送第一条消息后开始新对话。
                {agent.blank &&
                  "此对话不继承原有历史和文件，也不读写个人记忆。"}
              </p>
              {agent.requires_mcp && (
                <McpAccess agent={agent} onGranted={() => setError("")} />
              )}
            </div>
          )
        : example
          ? () => (
              <div className="chat-start">
                <ChatIntro
                  greeting=""
                  name={example.title}
                  caption="试用技能"
                  description={example.prepare}
                />
                <p className="text-sm text-muted-foreground">
                  可以修改下面的问题，发送后才会开始。
                </p>
              </div>
            )
          : creatorSkill
            ? () => <CreatorWelcome agent={creatorSkill === "agent-creator"} />
            : () => <Welcome suggest />,
    }),
    [agent, creatorSkill, example],
  );
  const [skillSelection, setSkillSelection] = useSkillSelection(ownerId, scope);
  const { draft, storageError, setStorageError } = useComposerDraft(
    ownerId,
    scope,
  );
  const sending = !!first.pending;
  // A return to this draft may overlap the original submission. Only the
  // currently visible composer should follow it into the new conversation.
  const [resuming] = useState(first.pending);
  const showConversation = useEffectEvent(onStarted);
  useEffect(() => {
    if (!resuming) return;
    let here = true;
    resuming.then(
      (id) => {
        if (here) showConversation(id);
      },
      (error: Error) => {
        if (here) setError(error.message);
      },
    );
    return () => {
      here = false;
    };
  }, [resuming]);
  const mounted = useRef(true);
  const query = useQueryClient();
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      onBusyChange(false);
    };
  }, [onBusyChange]);
  const uploads = useTaskUploads({
    draftFiles: first.draftFiles,
    disabled: sending,
    onRemove: () => setError(""),
  });
  const [creatorReady, setCreatorReady] = useState(!creatorSkill && !example);
  const catalog = useChatModels(modelId);
  const runtime = useExternalStoreRuntime({
    messages,
    isDisabled: sending || !creatorReady,
    isSendDisabled: uploads.blocked || !catalog.selected,
    onNew: async (message) => {
      const text = message.content
        .filter((p) => p.type === "text")
        .map((p) => p.text)
        .join("\n");
      setError("");
      onBusyChange(true);
      try {
        const id = await draft.send(text, () =>
          first.send(
            text,
            reasoning,
            modelId,
            selectedCapabilities(text, {
              skills: skillSelection,
            }),
            uploads.uploadPending,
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
        if (mounted.current) onBusyChange(false);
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
    if (example) {
      if (!text) {
        setSkillSelection([creator]);
        composer.setText(skillDirective(creator) + " " + example.example);
      }
      setCreatorReady(true);
      return;
    }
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
  }, [creator, creatorReady, composer, setSkillSelection, example]);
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
        {(creatorSkill || example) &&
          !creatorReady &&
          !capabilities.isPending && (
            <Alert variant="destructive">
              <AlertDescription>
                {capabilities.isError
                  ? "读取技能失败，请刷新页面重试。"
                  : example
                    ? "这个技能已更新或不可用，请回到技能库重新选择。"
                    : `请先在技能库添加并启用 ${creatorSkill}，然后重新打开创建入口。`}
              </AlertDescription>
            </Alert>
          )}
        <Thread
          components={components}
          composerHeader={
            uploads.header && (
              <>
                {uploads.header}
                {!sending && uploads.hasStoredInputs && (
                  <div className="flex flex-wrap items-center gap-x-2 px-2 text-xs text-muted-foreground">
                    重选不会删除原对话里的文件。
                    <Button
                      type="button"
                      variant="link"
                      size="sm"
                      onClick={() => {
                        first.resetAttachments();
                        setError("");
                      }}
                    >
                      换新对话，重选附件
                    </Button>
                  </div>
                )}
              </>
            )
          }
          composerActions={
            <>
              <AddTaskFiles
                disabled={sending || !creatorReady}
                onSelect={uploads.select}
              />
              <ReasoningSettings
                value={reasoning}
                catalog={catalog}
                onModelChange={first.setModelId}
                onChange={first.setReasoning}
                running={sending}
              />
            </>
          }
        />
      </AssistantRuntimeProvider>
    </CapabilityContext.Provider>
  );
}
