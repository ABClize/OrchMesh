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
  return (
    <ToolRenderer
      {...props}
      Fallback={NativeTool}
      inherited={typeof taskId !== "string" || !taskId}
    />
  );
};

// Register result cards as standalone UIs in the native grouping system.
// Tool definitions and execution remain owned by the server.
const standaloneTools = [
  "ask_user_question",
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
  // Pi keeps the error flag and content, but drops the server's isUnknown field.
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
