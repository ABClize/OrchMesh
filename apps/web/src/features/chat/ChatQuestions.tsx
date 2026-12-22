import {
  useAuiState,
  type ToolCallMessagePartComponent,
} from "@assistant-ui/react";
import { MessageCircleQuestion } from "lucide-react";
import { isActive, record } from "@/features/observation/model";
import { useChat } from "./store";
import { toolResult } from "./toolResult";

// Transcripts are read-only. Only the server's current pending actions render controls.
export const ChatQuestionTool: ToolCallMessagePartComponent = (props) => {
  const taskId = useAuiState(
    (state) => state.optional.message?.metadata.custom.orchmeshTaskId,
  );
  const pending = useChat(
    (state) =>
      isActive(state.status) &&
      state.status !== "cancelling" &&
      state.pending_actions?.some(
        (task) =>
          task.task_id === taskId &&
          task.actions.some(
            (action) =>
              action.kind === "question" && action.call_id === props.toolCallId,
          ),
      ),
  );
  if (pending && props.result === undefined) return null;
  const questions: Record<string, unknown>[] = Array.isArray(
    props.args.questions,
  )
    ? props.args.questions.map(record)
    : [];
  const result = toolResult(props.result);
  const answers = Array.isArray(result.answers)
    ? result.answers.map(record)
    : [];
  return (
    <div className="rounded-xl border p-3 text-sm">
      <p className="flex items-center gap-2 font-medium">
        <MessageCircleQuestion className="size-4" />
        {props.isError
          ? "提问未能完成"
          : answers.length
            ? "已回答"
            : props.status.type === "running"
              ? "正在读取问题…"
              : "提问已结束"}
      </p>

      {questions.map(
        (question, index) =>
          typeof question.question === "string" && (
            <p
              key={index}
              className="mt-2 whitespace-pre-wrap text-muted-foreground"
            >
              {question.question}
              {answers
                .filter((answer) => answer.id === question.id)
                .map((answer, i) => (
                  <span key={i} className="mt-1 block text-foreground">
                    {[
                      ...(Array.isArray(answer.selected)
                        ? answer.selected.filter(
                            (value): value is string =>
                              typeof value === "string",
                          )
                        : []),
                      ...(typeof answer.custom === "string" && answer.custom
                        ? [answer.custom]
                        : []),
                    ].join("；")}
                  </span>
                ))}
            </p>
          ),
      )}
    </div>
  );
};

export function ChatRunIndicator() {
  const pending = useChat(
    (state) =>
      state.status === "cancelling" ||
      state.pending_actions?.some((group) => group.actions.length),
  );
  if (pending) return null;
  return (
    <span
      data-slot="aui_assistant-message-indicator"
      className="animate-pulse font-sans"
      aria-label="助手正在回复"
    >
      {"●"}
    </span>
  );
}
