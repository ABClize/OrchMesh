import { SkillDraftCard, savedSkill } from "@/features/skills/SkillDraftCard";
import { AgentDraftCard, savedAgent } from "@/features/platform/AgentDraftCard";
import { Delivery } from "../workspace/Delivery";
import type {
  ToolCallMessagePartComponent,
  ToolCallMessagePartProps,
} from "@assistant-ui/react";
import { useAui, useAuiState } from "@assistant-ui/react";
import { useLayoutEffect, useState } from "react";
import { CopyIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ToolIcon } from "@/components/entity-icon";
import { ToolCallCard } from "@/components/ui/tool-call-card-clean";
import {
  ToolFallback,
  formatUnknownValue,
} from "@/components/assistant-ui/elements/tool-fallback.aui";
import { toolLabel } from "@/lib/toolLabels";
import { useCapabilities } from "./capabilities";
import { useTrialConversations } from "@/features/platform/catalog";
import { CollaborationWait } from "./CollaborationWait";
import { ChatQuestionTool } from "./ChatQuestions";
import { toolResult } from "./toolResult";

// The details panel keeps its existing cards; chat uses the native Elements renderer.
export const AffectTool: ToolCallMessagePartComponent = (props) => (
  <ToolRenderer {...props} />
);
export const ChatTool: ToolCallMessagePartComponent = (props) => {
  // A fork retains the original receipt, but not its Task provenance.
  const taskId = useAuiState(
    (state) => state.optional.message?.metadata.custom.orchmeshTaskId,
  );
  if (
    typeof taskId === "string" &&
    taskId &&
    props.toolName === "list_agent_drafts" &&
    props.status.type === "complete" &&
    !props.isError
  ) {
    const saved = savedAgent(props.result);
    if (saved?.action === "trial")
      return (
        <TrialCard
          key={saved.card_id}
          saved={saved}
          toolCallId={props.toolCallId}
        />
      );
  }
  return (
    <ToolRenderer
      {...props}
      Fallback={NativeTool}
      inherited={typeof taskId !== "string" || !taskId}
    />
  );
};

// An early publish request can return a second trial form for the same save.
// Never move a trial to another receipt or hide an independently run sample.
function TrialCard({
  saved,
  toolCallId,
}: {
  saved: NonNullable<ReturnType<typeof savedAgent>>;
  toolCallId: string;
}) {
  const ownerId = useCapabilities()?.authorId;
  const duplicate = useAuiState((state) => {
    for (const part of state.message.content) {
      if (part.type !== "tool-call") continue;
      if (part.toolCallId === toolCallId) break;
      if (part.toolName !== "save_agent_draft" || part.isError) continue;
      const prior = savedAgent(part.result);
      if (
        prior?.id === saved.id &&
        prior.revision === saved.revision &&
        prior.candidate === saved.candidate &&
        (!saved.example || prior.example === saved.example)
      )
        return true;
    }
    return false;
  });
  const trials = useTrialConversations(ownerId ?? "", duplicate && !!ownerId);
  if (
    duplicate &&
    !trials.error &&
    !trials.data?.some(
      (t) => t.agent_id === saved.id && t.trial_card_id === saved.card_id,
    )
  )
    return null;
  return <AgentDraftCard saved={saved} />;
}

// Register result cards as standalone UIs in the native grouping system.
// Tool definitions and execution remain owned by the server.
const standaloneTools = [
  "ask_user_question",
  "answer_background_question",
  "send_background_message",
  "list_agent_drafts",
  "save_agent_draft",
  "save_skill_draft",
  "present",
  "present_files",
];
export function ChatToolUIs() {
  const aui = useAui();
  useLayoutEffect(() => {
    const cleanups = standaloneTools.map((name) =>
      aui.tools.setToolUI(name, ChatTool, { standalone: true }),
    );
    return () => cleanups.forEach((cleanup) => cleanup());
  }, [aui]);
  return null;
}

function ToolRenderer(
  props: ToolCallMessagePartProps & {
    Fallback?: ToolCallMessagePartComponent;
    inherited?: boolean;
  },
) {
  const { Fallback } = props;
  const { toolName, argsText, result, status, isError } = props;
  // A missing receipt is distinct from a confirmed tool failure.
  if (isError) {
    const receipt = toolResult(result);
    if (receipt.kind === "orchmesh.unknown.v1" && receipt.unknown === true)
      return (
        <details className="min-w-0 text-sm">
          <summary className="cursor-pointer text-muted-foreground">
            {toolLabel(toolName)} · 当时结果未知
          </summary>
          <ToolFallback.Result result={result} />
        </details>
      );
    if (
      Fallback &&
      toolName === "list_agent_drafts" &&
      typeof result === "string" &&
      result.startsWith("INVALID_DRAFT_ACTION:")
    )
      return (
        <div className="min-w-0 text-sm">
          <p>
            助手当时未能打开操作卡。可在「智能体库」的「我的智能体」中查看已保存的草稿。
          </p>
          <details className="mt-1 text-muted-foreground">
            <summary className="cursor-pointer">查看错误详情</summary>
            <pre className="mt-1 wrap-anywhere whitespace-pre-wrap text-xs">
              {result}
            </pre>
          </details>
        </div>
      );
  }
  if (
    Fallback &&
    status.type === "complete" &&
    !isError &&
    (toolName === "answer_background_question" ||
      toolName === "send_background_message")
  ) {
    const receipt = toolResult(result);
    const submitted = toolName === "answer_background_question";
    const matches = submitted
      ? receipt.status === "accepted" &&
        typeof receipt.request_id === "string" &&
        receipt.request_id === props.args.request_id
      : receipt.status === "recorded" && receipt.task_id === props.args.task_id;
    if (matches && typeof receipt.task_id === "string" && receipt.task_id) {
      const title = typeof receipt.title === "string" ? receipt.title : "";
      return (
        <details className="min-w-0 text-sm text-muted-foreground">
          <summary className="cursor-pointer wrap-anywhere">
            {props.inherited ? "历史回执 · " : ""}
            {title && `${title} · `}
            {submitted ? "回答已提交" : "补充已记录，下次调用模型时读取"}
          </summary>
          <ToolFallback.Args argsText={argsText} />
          <ToolFallback.Result result={result} />
        </details>
      );
    }
  }
  const draft =
    (toolName === "save_agent_draft" || toolName === "list_agent_drafts") &&
    !isError &&
    status.type === "complete" &&
    savedAgent(result);
  // Preserve the original renderer for interruption/approval states that the
  // three-state AffectUI card cannot represent faithfully.
  return (
    <div className="flex items-start gap-1">
      <div className="min-w-0 flex-1">
        {toolName === "ask_user_question" ? (
          <ChatQuestionTool {...props} />
        ) : toolName === "save_skill_draft" &&
          !isError &&
          status.type === "complete" &&
          savedSkill(result) ? (
          <SkillDraftCard {...props} />
        ) : draft ? (
          <AgentDraftCard
            key={draft.card_id}
            saved={draft}
            inherited={props.inherited}
          />
        ) : props.toolName === "present_files" ||
          props.toolName === "present" ? (
          <Delivery {...props} />
        ) : Fallback ? (
          <Fallback {...props} />
        ) : status.type === "requires-action" ||
          status.type === "incomplete" ? (
          <ToolFallback {...props} />
        ) : (
          <ToolCallCard
            name={toolLabel(toolName)}
            icon={<ToolIcon name={toolName} />}
            args={argsText}
            result={result}
            status={
              isError
                ? "error"
                : status.type === "running"
                  ? "running"
                  : "success"
            }
            summary={
              isError
                ? "执行失败"
                : status.type === "running"
                  ? "正在执行"
                  : "执行完成"
            }
            error={isError ? "工具返回错误，请查看结果。" : undefined}
          />
        )}
      </div>
    </div>
  );
}

const NativeTool: ToolCallMessagePartComponent = (props) => {
  const [open, setOpen] = useState(!!props.isError);
  const [previousError, setPreviousError] = useState(!!props.isError);
  if (!!props.isError !== previousError) {
    setPreviousError(!!props.isError);
    if (props.isError) setOpen(true);
  }
  if (
    (props.toolName === "wait_for_tasks" ||
      props.toolName === "get_task_result") &&
    !props.approval &&
    !props.interrupt &&
    !props.isError &&
    (props.status.type === "running" || props.status.type === "requires-action")
  )
    return <CollaborationWait args={props.args} />;
  if (
    props.approval ||
    props.status.type === "requires-action" ||
    props.status.type === "incomplete"
  )
    return <ToolFallback {...props} />;
  const status = props.isError
    ? {
        type: "incomplete" as const,
        reason: "error" as const,
        error: "工具返回错误，请查看结果。",
      }
    : props.status;
  return (
    <ToolFallback.Root open={open} onOpenChange={setOpen}>
      <ToolFallback.Trigger toolName={props.toolName} status={status} />
      <ToolFallback.Content>
        {props.isError && (
          <p role="alert" className="text-sm text-destructive">
            执行失败
          </p>
        )}
        <ToolFallback.Args argsText={props.argsText} />
        <ToolFallback.Result result={props.result} />
        {props.result !== undefined && (
          <Button
            variant="ghost"
            size="sm"
            className="w-fit"
            onClick={() => {
              void navigator.clipboard.writeText(
                formatUnknownValue(props.result, 2),
              );
            }}
          >
            <CopyIcon data-icon="inline-start" />
            复制执行结果
          </Button>
        )}
      </ToolFallback.Content>
    </ToolFallback.Root>
  );
};
