import { Delivery } from "../workspace/Delivery";
import type { ToolCallMessagePartComponent } from "@assistant-ui/react";
import { Terminal, FileText, Wrench } from "lucide-react";
import { ToolCallCard } from "@/components/ui/tool-call-card-clean";
import { ToolFallback } from "@/components/assistant-ui/elements/tool-fallback.aui";
import { toolLabel } from "@/lib/toolLabels";
import { ToolDetailsAction } from "./ToolDetailsAction";

export const AffectTool: ToolCallMessagePartComponent = (props) => {
  const { toolName, argsText, result, status, isError } = props;
  // Preserve the original renderer for interruption/approval states that the
  // three-state AffectUI card cannot represent faithfully.
  const Icon =
    toolName === "bash"
      ? Terminal
      : /read|write|edit/.test(toolName)
        ? FileText
        : Wrench;
  return (
    <div className="flex items-start gap-1">
      <div className="min-w-0 flex-1">
        {props.toolName === "present_files" || props.toolName === "present" ? (
          <Delivery {...props} />
        ) : status.type === "requires-action" ||
          status.type === "incomplete" ? (
          <ToolFallback {...props} />
        ) : (
          <ToolCallCard
            name={toolLabel(toolName)}
            icon={<Icon />}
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
      <ToolDetailsAction toolCallId={props.toolCallId} />
    </div>
  );
};
