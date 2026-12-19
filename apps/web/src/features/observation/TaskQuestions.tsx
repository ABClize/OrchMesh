import { useState } from "react";
import {
  QuestionCard,
  type QuestionAnswers,
  type Question,
} from "@/features/chat/QuestionCard";
import { Button } from "@/components/ui/button";
import { toolLabel } from "@/lib/toolLabels";
import { platformRequest } from "@/lib/platform";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { record, type TaskDetail } from "./model";
export function parseQuestions(values: TaskDetail["questions"]) {
  return values.flatMap((value) => {
    if (typeof value.callId !== "string" || !Array.isArray(value.questions))
      return [];
    const review = value.review === true;
    const pauseId = typeof value.pauseId === "string" ? value.pauseId : "";
    const tool = typeof value.tool === "string" ? value.tool : "";
    const questions: Question[] = value.questions.flatMap((item) => {
      const q = record(item);
      if (typeof q.id !== "string" || typeof q.question !== "string") return [];
      return [
        {
          id: q.id,
          question: q.question,
          detail: typeof q.detail === "string" ? q.detail : undefined,
          multiSelect: q.multiSelect === true || q.multi_select === true,
          options: Array.isArray(q.options)
            ? q.options.flatMap((option) => {
                const o = record(option);
                return typeof o.label === "string"
                  ? [
                      {
                        label: o.label,
                        description:
                          typeof o.description === "string"
                            ? o.description
                            : undefined,
                      },
                    ]
                  : [];
              })
            : undefined,
        },
      ];
    });
    return questions.length || (review && tool)
      ? [{ callId: value.callId, pauseId, review, tool, questions }]
      : [];
  });
}
export function QuestionBatch({
  taskId,
  name,
  batch,
  readOnly,
  onAccepted,
  answers,
  onAnswersChange,
  submitted = false,
}: {
  taskId: string;
  name: string;
  batch: ReturnType<typeof parseQuestions>[number];
  readOnly: boolean;
  onAccepted?: () => void;
  answers?: QuestionAnswers;
  onAnswersChange?: (answers: QuestionAnswers) => void;
  submitted?: boolean;
}) {
  const [pending, setPending] = useState(false);
  const [accepted, setAccepted] = useState(false);
  const [error, setError] = useState("");
  const disabled =
    readOnly || pending || accepted || submitted || !batch.pauseId;
  async function submit(answer: Record<string, unknown>) {
    if (disabled) return false;
    setPending(true);
    setError("");
    try {
      await platformRequest(
        `/tasks/${encodeURIComponent(taskId)}/answers`,
        "POST",
        { pause_id: batch.pauseId, call_id: batch.callId, answer },
      );
      setAccepted(true);
      onAccepted?.();
      return true;
    } catch (cause) {
      setError((cause as Error).message);
      return false;
    } finally {
      setPending(false);
    }
  }
  return (
    <section className="flex flex-col gap-2">
      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      {batch.review ? (
        <div
          className="flex flex-col gap-3 rounded-xl border bg-background p-3 text-sm"
          aria-label="核实操作结果"
        >
          <p className="font-medium break-words">
            {name} 无法确认「{toolLabel(batch.tool)}」是否已经执行完成。
          </p>
          <p className="text-muted-foreground">
            请先核实操作结果。继续后，智能体会得知结果未知，系统不会自动重发这次操作。
          </p>
          <Button
            className="self-start"
            size="sm"
            disabled={disabled}
            onClick={() => void submit({ acknowledge: true })}
          >
            我已知晓，继续任务
          </Button>
        </div>
      ) : (
        <QuestionCard
          request={{
            id: `${taskId}:${batch.pauseId}:${batch.callId}`,
            questions: batch.questions,
          }}
          actor={name}
          disabled={disabled}
          answers={answers}
          onAnswersChange={onAnswersChange}
          act={(answer) => submit({ answers: answer.answers })}
        />
      )}
      {(accepted || submitted) && (
        <p role="status" className="text-sm text-muted-foreground">
          {batch.review
            ? "已确认，等待任务更新。"
            : "回答已提交，等待任务更新。"}
        </p>
      )}
      {readOnly && (
        <p className="text-sm text-muted-foreground">
          {batch.review
            ? "当前仅供查看，不能确认操作。"
            : "当前仅供查看，不能提交回答。"}
        </p>
      )}
    </section>
  );
}
export function TaskQuestions({
  task,
  readOnly,
}: {
  task: TaskDetail;
  readOnly: boolean;
}) {
  return (
    <div className="flex flex-col gap-3">
      {parseQuestions(task.questions).map((batch) => (
        <QuestionBatch
          key={`${task.id}:${batch.pauseId}:${batch.callId}`}
          taskId={task.id}
          name={task.name}
          batch={batch}
          readOnly={readOnly}
        />
      ))}
    </div>
  );
}
