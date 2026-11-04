import {
  createContext,
  useContext,
  useState,
  type PropsWithChildren,
} from "react";
import {
  useAuiState,
  type ToolCallMessagePartComponent,
} from "@assistant-ui/react";
import { MessageCircleQuestion } from "lucide-react";
import {
  parseQuestions,
  QuestionBatch,
} from "@/features/observation/TaskQuestions";
import type { Snapshot, toThreadMessages } from "./store";
import type { QuestionAnswers } from "./ActivityCards";
import { record } from "@/features/observation/model";
type Batch = ReturnType<typeof parseQuestions>[number];
type PendingQuestion = { taskId: string; name: string; batch: Batch };
const keyFor = (taskId: string, callId: string) =>
  JSON.stringify([taskId, callId]);
const ChatQuestionsContext = createContext<{
  pending: PendingQuestion[];
  readOnly: boolean;
  answered: Set<string>;
  drafts: Record<string, QuestionAnswers>;
  updateDraft: (key: string, answers: QuestionAnswers) => void;
  accept: (key: string) => void;
} | null>(null);

export function ChatQuestionsProvider({
  pendingQuestions,
  readOnly,
  children,
}: PropsWithChildren<{
  pendingQuestions: Snapshot["pending_questions"];
  readOnly: boolean;
}>) {
  const [answered, setAnswered] = useState<Set<string>>(() => new Set());
  const [drafts, setDrafts] = useState<Record<string, QuestionAnswers>>({});
  const pending = (pendingQuestions ?? []).flatMap((task): PendingQuestion[] =>
    parseQuestions(task.questions).map((batch) => ({
      taskId: task.task_id,
      name: task.name,
      batch,
    })),
  );
  return (
    <ChatQuestionsContext.Provider
      value={{
        pending,
        readOnly,
        answered,
        drafts,
        updateDraft: (key, answers) =>
          setDrafts((previous) => ({ ...previous, [key]: answers })),
        accept: (key) => {
          setAnswered((previous) => new Set([...previous, key]));
        },
      }}
    >
      {children}
    </ChatQuestionsContext.Provider>
  );
}

function PendingQuestionCard({ item }: { item: PendingQuestion }) {
  const context = useContext(ChatQuestionsContext)!;
  const key = keyFor(item.taskId, item.batch.callId);
  return (
    <QuestionBatch
      taskId={item.taskId}
      name={item.name}
      batch={item.batch}
      readOnly={context.readOnly}
      answers={context.drafts[key] ?? {}}
      onAnswersChange={(answers) => context.updateDraft(key, answers)}
      submitted={context.answered.has(key)}
      onAccepted={() => context.accept(key)}
    />
  );
}

// The server's pending batch authorizes answering; streamed model arguments never do.
export const ChatQuestionTool: ToolCallMessagePartComponent = (props) => {
  const context = useContext(ChatQuestionsContext);
  const taskId = useAuiState(
    (state) => state.optional.message?.metadata.custom.orchmeshTaskId,
  );
  const pending = context?.pending.find(
    (item) => item.taskId === taskId && item.batch.callId === props.toolCallId,
  );
  if (pending) return <PendingQuestionCard item={pending} />;
  const questions = parseQuestions([
    { callId: props.toolCallId, questions: props.args.questions },
  ]);
  let result: Record<string, unknown> = {};
  try {
    const text =
      typeof props.result === "string"
        ? props.result
        : Array.isArray(props.result)
          ? props.result
              .filter((part) => part?.type === "text")
              .map((part) => part.text)
              .join("")
          : "";
    result = record(JSON.parse(text));
  } catch {
    /* Missing or interrupted results are not answered questions. */
  }
  const answers = Array.isArray(result.answers)
    ? result.answers.map(record)
    : [];
  const submitted =
    typeof taskId === "string" &&
    context?.answered.has(keyFor(taskId, props.toolCallId));
  return (
    <div className="rounded-xl border p-3 text-sm">
      <p className="flex items-center gap-2 font-medium">
        <MessageCircleQuestion className="size-4" />
        {props.isError
          ? "提问未能完成"
          : result.pending === true
            ? "等待你的消息"
            : answers.length
              ? "已回答"
              : submitted
                ? "回答已提交"
                : props.status.type === "running"
                  ? "正在读取问题…"
                  : "提问已结束"}
      </p>
      {result.pending === true && (
        <p className="mt-2 text-muted-foreground">
          本次提问等待已结束，可以直接发送消息继续。
        </p>
      )}
      {questions
        .flatMap((batch) => batch.questions)
        .map((question) => (
          <p
            key={question.id}
            className="mt-2 whitespace-pre-wrap text-muted-foreground"
          >
            {question.question}
            {answers
              .filter((answer) => answer.id === question.id)
              .map((answer) => (
                <span key={question.id} className="mt-1 block text-foreground">
                  {[
                    ...(Array.isArray(answer.selected)
                      ? answer.selected.filter(
                          (value): value is string => typeof value === "string",
                        )
                      : []),
                    ...(typeof answer.custom === "string" && answer.custom
                      ? [answer.custom]
                      : []),
                  ].join("；")}
                </span>
              ))}
          </p>
        ))}
    </div>
  );
};

// Child calls and batches not yet present in the message stream remain answerable here.
export function PendingChatQuestions({
  messages,
}: {
  messages: ReturnType<typeof toThreadMessages>;
}) {
  const context = useContext(ChatQuestionsContext);
  if (!context) return null;
  const rendered = new Set(
    messages.flatMap((message) =>
      message.role === "assistant" &&
      typeof message.content !== "string" &&
      typeof message.metadata?.custom?.orchmeshTaskId === "string"
        ? message.content.flatMap((part) =>
            part.type === "tool-call" &&
            part.toolName === "ask_user_question" &&
            typeof part.toolCallId === "string"
              ? [
                  keyFor(
                    String(message.metadata?.custom?.orchmeshTaskId),
                    part.toolCallId,
                  ),
                ]
              : [],
          )
        : [],
    ),
  );
  return (
    <div className="flex flex-col gap-3 empty:hidden">
      {context.pending
        .filter((item) => !rendered.has(keyFor(item.taskId, item.batch.callId)))
        .map((item) => (
          <PendingQuestionCard
            key={keyFor(item.taskId, item.batch.callId)}
            item={item}
          />
        ))}
    </div>
  );
}

export function ChatRunIndicator() {
  const context = useContext(ChatQuestionsContext);
  if (
    context?.pending.some(
      (item) => !context.answered.has(keyFor(item.taskId, item.batch.callId)),
    )
  )
    return null;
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
