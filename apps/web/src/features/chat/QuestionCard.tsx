import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { components } from "@/lib/api-schema";

type Question = components["schemas"]["QuestionItem"];
type Answer = components["schemas"]["Choice"];

export function QuestionCard({
  request,
  actor,
  disabled,
  act,
}: {
  request: { id: string; questions: Question[] };
  actor: string;
  disabled: boolean;
  act: (body: components["schemas"]["Answers"]) => Promise<void>;
}) {
  const [answers, setAnswers] = useState<Answer[]>(() =>
    request.questions.map(({ id }) => ({ id, selected: [] })),
  );
  function update(answer: Answer) {
    setAnswers((prev) =>
      prev.map((item) => (item.id === answer.id ? answer : item)),
    );
  }
  return (
    <form
      className="flex min-w-0 flex-col gap-3"
      aria-label="等待你的回答"
      onSubmit={(e) => {
        e.preventDefault();
        void act({ kind: "question", answers });
      }}
    >
      <p className="font-medium">{actor} 等待你的回答</p>
      {request.questions.map((q, index) => {
        const { selected = [], custom } = answers[index];
        return (
          <fieldset
            key={q.id}
            disabled={disabled}
            className="flex min-w-0 flex-col gap-2"
          >
            <legend className="font-medium">{q.question}</legend>
            {q.options.map((o) => (
              <label key={o.label} className="flex items-start gap-2">
                <input
                  type={q.multi_select ? "checkbox" : "radio"}
                  name={JSON.stringify([request.id, q.id])}
                  checked={selected.includes(o.label)}
                  onChange={(e) =>
                    update({
                      id: q.id,
                      selected: !q.multi_select
                        ? [o.label]
                        : e.target.checked
                          ? [...selected, o.label]
                          : selected.filter((label) => label !== o.label),
                    })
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
              placeholder="或输入自己的回答"
              maxLength={16000}
              value={custom ?? ""}
              onChange={(e) =>
                update({ id: q.id, selected: [], custom: e.target.value })
              }
            />
          </fieldset>
        );
      })}
      <Button
        size="sm"
        disabled={
          disabled ||
          answers.some((a) => !a.selected?.length && !a.custom?.trim())
        }
      >
        提交回答
      </Button>
    </form>
  );
}
