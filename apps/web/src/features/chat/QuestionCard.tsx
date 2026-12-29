import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  type PropsWithChildren,
} from "react";
import { createStore, useStore } from "zustand";
import { useActivity } from "../observation/useActivity";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { components } from "@/lib/api-schema";

type Question = components["schemas"]["QuestionItem"];
type Answer = components["schemas"]["Choice"];

// One in-memory draft per task, pause and tool call across all three surfaces.
// The workspace owns it so signing out drops even abandoned answers.
const newDrafts = () => createStore<Record<string, Answer[]>>(() => ({}));
const Drafts = createContext<ReturnType<typeof newDrafts> | null>(null);
export function QuestionDrafts({
  children,
  ownerId,
}: PropsWithChildren<{ ownerId: string }>) {
  const [store] = useState(newDrafts);
  const { data } = useActivity(ownerId, false);
  const previous = useRef(new Set<string>());
  useEffect(() => {
    if (!data) return;
    const open = new Set<string>();
    for (const item of data)
      for (const group of item.pending_actions)
        for (const action of group.actions)
          if (action.kind === "question")
            open.add(
              JSON.stringify([group.task_id, action.pause_id, action.call_id]),
            );
    // A card can arrive on the chat stream before the first activity refresh.
    // Only remove drafts for questions that we actually observed closing.
    const drafts = { ...store.getState() };
    for (const key of previous.current) {
      if (!open.has(key)) delete drafts[key];
    }
    previous.current = open;
    store.setState(drafts, true);
  }, [data, store]);
  return <Drafts.Provider value={store}>{children}</Drafts.Provider>;
}

export function QuestionCard({
  request,
  actor,
  disabled,
  act,
}: {
  request: { id: string; questions: Question[]; shared?: boolean };
  actor: string;
  disabled: boolean;
  act: (body: components["schemas"]["Answers"]) => Promise<void>;
}) {
  const shared = useContext(Drafts);
  const [store] = useState(() => shared ?? newDrafts());
  const answers =
    useStore(store, (s) => s[request.id]) ??
    request.questions.map<Answer>(({ id }) => ({ id, selected: [] }));
  const [share, setShare] = useState(false);
  const multiple = answers.length > 1;
  const missing = answers.flatMap((answer, index) =>
    answer.selected?.length || answer.custom?.trim() ? [] : [index],
  );
  function update(answer: Answer) {
    store.setState({
      [request.id]: answers.map((item) =>
        item.id === answer.id ? answer : item,
      ),
    });
  }
  return (
    <form
      className="flex min-w-0 flex-col gap-3"
      aria-label="等待你的回答"
      onSubmit={(e) => {
        e.preventDefault();
        if (disabled || missing.length) return;
        void act({
          kind: "question",
          answers,
          share_answer: !!request.shared && share,
        });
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
            <legend
              tabIndex={-1}
              className="mb-2 scroll-mt-4 rounded-sm font-medium focus-visible:outline-2 focus-visible:outline-ring"
            >
              {multiple && (
                <span className="mr-2 text-primary">{index + 1}.</span>
              )}
              {q.question}
            </legend>
            {q.options.map((o) => (
              <label
                key={o.label}
                className="flex cursor-pointer items-start gap-2 rounded-lg px-2 py-1 hover:bg-muted has-checked:bg-selection"
              >
                <input
                  className="mt-1 shrink-0 accent-primary"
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
      {request.shared && (
        <div className="rounded-lg bg-muted/60 p-3 text-sm">
          <label className="flex items-start gap-2 font-medium">
            <input
              type="checkbox"
              className="mt-1 shrink-0"
              checked={share}
              disabled={disabled}
              onChange={(event) => setShare(event.target.checked)}
            />
            允许其他协作者领取可能包含本次回答的成果
          </label>
          <p className="mt-1 text-xs text-muted-foreground">
            默认只交给原委派方。若不勾选，本任务及上级任务将停止向其他分支共享成果。勾选后，后续加入的协作者也可能看到回答。
          </p>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {multiple && (
          <>
            <span
              className="mr-auto text-xs text-muted-foreground"
              aria-live="polite"
            >
              已答 {answers.length - missing.length} / {answers.length}
            </span>
            {missing.length > 0 && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="text-primary"
                disabled={disabled}
                onClick={(e) =>
                  e.currentTarget.form
                    ?.querySelectorAll("legend")
                    .item(missing[0])
                    ?.focus()
                }
              >
                前往第 {missing[0] + 1} 题
              </Button>
            )}
          </>
        )}
        <Button
          type="submit"
          size="sm"
          className={multiple ? "" : "w-full"}
          disabled={disabled || missing.length > 0}
        >
          提交回答
        </Button>
      </div>
    </form>
  );
}
