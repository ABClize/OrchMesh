import { SkillDraftCard, savedSkill } from "@/features/skills/SkillDraftCard";
import { Delivery } from "../workspace/Delivery";
import type { ToolCallMessagePartComponent } from "@assistant-ui/react";
import { ToolIcon } from "@/components/entity-icon";
import { ToolCallCard } from "@/components/ui/tool-call-card-clean";
import { ToolFallback } from "@/components/assistant-ui/elements/tool-fallback.aui";
import { toolLabel } from "@/lib/toolLabels";
import { ChatQuestionTool } from "./ChatQuestions";

export const AffectTool: ToolCallMessagePartComponent = (props) => {
  const { toolName, argsText, result, status, isError } = props;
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
        ) : props.toolName === "present_files" ||
          props.toolName === "present" ? (
          <Delivery {...props} />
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
};
