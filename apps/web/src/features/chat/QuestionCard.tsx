import { useState, type SetStateAction } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
export type Question = {
  id: string;
  question: string;
  detail?: string;
  multiSelect?: boolean;
  options?: { label: string; description?: string }[];
};

type Answer = { id: string; selected: string[]; custom?: string };

export type QuestionAnswers = Record<
  string,
  { selected: string[]; custom: string }
>;

export function QuestionCard({
  request,
  actor,
  disabled,
  act,
  answers: controlledAnswers,
  onAnswersChange,
}: {
  request: { id: string; questions: Question[] };
  actor?: string;
  disabled: boolean;
  act: (body: { answers: Answer[] }) => Promise<boolean>;
  answers?: QuestionAnswers;
  onAnswersChange?: (answers: QuestionAnswers) => void;
}) {
  const [localAnswers, setLocalAnswers] = useState<QuestionAnswers>({});
  const answers = controlledAnswers ?? localAnswers;
  const setAnswers = (update: SetStateAction<QuestionAnswers>) => {
    if (onAnswersChange)
      onAnswersChange(typeof update === "function" ? update(answers) : update);
    else setLocalAnswers(update);
  };
  const getAnswer = (id: string) =>
    Object.hasOwn(answers, id) ? answers[id] : undefined;
  return (
    <div
      className="flex flex-col gap-3 rounded-xl border bg-background p-3"
      aria-label="等待你的回答"
    >
      {actor && (
        <p className="text-xs text-muted-foreground">提问者：{actor}</p>
      )}
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          void act({
            answers: request.questions.map((q) => ({
              id: q.id,
              selected: getAnswer(q.id)?.selected || [],
              custom: getAnswer(q.id)?.custom || undefined,
            })),
          });
        }}
      >
        <p className="font-medium">等待你的回答</p>
        {request.questions.map((q) => (
          <fieldset
            key={q.id}
            disabled={disabled}
            className="flex min-w-0 flex-col gap-2"
          >
            <legend className="font-medium">{q.question}</legend>
            {q.detail && (
              <p className="whitespace-pre-wrap text-muted-foreground">
                {q.detail}
              </p>
            )}
            {q.options?.map((o) => (
              <label key={o.label} className="flex items-start gap-2">
                <input
                  type={q.multiSelect ? "checkbox" : "radio"}
                  name={`${request.id}-${q.id}`}
                  checked={getAnswer(q.id)?.selected.includes(o.label) || false}
                  onChange={(e) =>
                    setAnswers((prev) => ({
                      ...prev,
                      [q.id]: {
                        custom:
                          (Object.hasOwn(prev, q.id) ? prev[q.id] : undefined)
                            ?.custom || "",
                        selected: q.multiSelect
                          ? e.target.checked
                            ? [
                                ...((Object.hasOwn(prev, q.id)
                                  ? prev[q.id]
                                  : undefined
                                )?.selected || []),
                                o.label,
                              ]
                            : (
                                (Object.hasOwn(prev, q.id)
                                  ? prev[q.id]
                                  : undefined
                                )?.selected || []
                              ).filter((x) => x !== o.label)
                          : [o.label],
                      },
                    }))
                  }
                />
                <span>
                  {o.label}
                  {o.description && (
                    <span className="block text-xs text-muted-foreground">
                      {o.description}
                    </span>
                  )}
                </span>
              </label>
            ))}
            <Input
              aria-label={`补充回答：${q.question}`}
              placeholder="也可以输入自己的回答"
              value={getAnswer(q.id)?.custom || ""}
              onChange={(e) =>
                setAnswers((prev) => ({
                  ...prev,
                  [q.id]: {
                    selected: q.multiSelect
                      ? (Object.hasOwn(prev, q.id) ? prev[q.id] : undefined)
                          ?.selected || []
                      : [],
                    custom: e.target.value,
                  },
                }))
              }
            />
          </fieldset>
        ))}
        <Button
          size="sm"
          disabled={
            disabled ||
            request.questions.some(
              (q) =>
                !getAnswer(q.id)?.selected.length &&
                !getAnswer(q.id)?.custom.trim(),
            )
          }
        >
          提交回答
        </Button>
      </form>
    </div>
  );
}
