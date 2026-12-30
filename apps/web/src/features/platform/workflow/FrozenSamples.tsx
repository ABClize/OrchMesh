import { createContext, useContext, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import type { components } from "@/lib/api-schema";
import { Bookmark, X } from "lucide-react";
import type { Draft, Trial } from "./documents";
import type { GraphNode, Port } from "./types";

type Step = components["schemas"]["WorkflowStep"];
type Sample = { name: string; trial: string; output: Record<string, unknown> };
type Samples = ReadonlyMap<string, Sample>;
const Freeze = createContext<{
  samples: Samples;
  trial?: string;
  wired: ReadonlySet<string>;
  capture: (step: Step) => void;
  release: (key?: string) => void;
}>({
  samples: new Map(),
  wired: new Set(),
  capture: () => {},
  release: () => {},
});

// Debug data is local to this open studio. The server's candidate changes
// after an executable edit, but not when the author moves a card.
export function FrozenSamples({
  doc,
  dirty,
  view,
  children,
}: {
  doc: Draft;
  dirty: boolean;
  view?: Trial;
  children: ReactNode;
}) {
  const candidate = doc.candidate_id;
  const wired = new Set(
    doc.graph.nodes.flatMap((n) => Object.values(n.fields)),
  );
  const [state, set] = useState<{ candidate: string; samples: Samples }>(
    () => ({ candidate, samples: new Map() }),
  );
  if (candidate !== state.candidate) set({ candidate, samples: new Map() });
  const samples: Samples =
    dirty || candidate !== state.candidate ? new Map() : state.samples;
  const trial =
    !dirty && view?.candidate_id === candidate ? view.id : undefined;
  const release = (id?: string) => {
    const next = new Map(samples);
    if (id) next.delete(id);
    else next.clear();
    set({ candidate, samples: next });
  };
  const capture = (step: Step) => {
    if (!trial || !eligible(step, wired)) return;
    set({
      candidate,
      samples: new Map(samples).set(step.id, {
        trial,
        name: step.name,
        output: Object.fromEntries(
          Object.entries(step.output).filter(([key]) =>
            wired.has(step.id + "." + key),
          ),
        ),
      }),
    });
  };
  return (
    <Freeze.Provider value={{ samples, trial, wired, release, capture }}>
      {children}
    </Freeze.Provider>
  );
}

function eligible(
  step: Step,
  wired: ReadonlySet<string>,
): step is Step & { output: Record<string, unknown> } {
  return (
    step.status === "succeeded" &&
    step.private_to_caller === false &&
    !!step.output &&
    Object.keys(step.output).some((key) => wired.has(step.id + "." + key))
  );
}

export function FreezeButton({ step }: { step: Step }) {
  const { samples, trial, wired, capture, release } = useContext(Freeze);
  if (step.private_to_caller)
    return (
      <p className="text-xs text-muted-foreground">
        含有私有答复，不能用作测试样例。
      </p>
    );
  if (!trial || !eligible(step, wired)) return null;
  const current = samples.get(step.id);
  const active = trial === current?.trial;
  const label = active
    ? "取消使用这次结果"
    : current
      ? "改用这次结果"
      : "用这次结果测试后续步骤";
  return (
    <Button
      type="button"
      size="xs"
      variant={active ? "secondary" : "outline"}
      title={label + " · 试跑 " + trial.slice(0, 8)}
      aria-pressed={active}
      aria-label={
        active
          ? "取消使用 " + step.name + " 的结果"
          : current
            ? "改用 " + step.name + " 的这次结果"
            : "用 " + step.name + " 的结果测试后续步骤"
      }
      onClick={() => (active ? release(step.id) : capture(step))}
    >
      <Bookmark />
      {label}
    </Button>
  );
}

export function SampleList({
  scope,
  used = [],
}: {
  scope?: Trial["scope"];
  used?: string[];
}) {
  const { samples, release } = useContext(Freeze);
  if (!samples.size) return null;
  return (
    <section className="space-y-2 rounded-lg border border-primary/25 bg-primary/5 p-3 text-xs [overflow-wrap:anywhere]">
      <div className="flex items-center gap-1 text-primary">
        <Bookmark size={14} />
        <strong>
          {scope && !used.length
            ? "本次不使用已选样例"
            : scope
              ? "本次使用 " + new Set(used).size + " 份样例"
              : "已选 " + samples.size + " 份测试样例"}
        </strong>
        <Button
          type="button"
          className="ml-auto"
          variant="ghost"
          size="xs"
          onClick={() => release()}
        >
          全部清除
        </Button>
      </div>
      <div className="max-h-44 space-y-1 overflow-auto">
        {Array.from(samples, ([id, sample]) => (
          <div className="flex items-start gap-1" key={id}>
            <details className="min-w-0 flex-1">
              <summary className="cursor-pointer leading-6">
                {scope && (used.includes(id) ? "使用 · " : "未用 · ")}
                {sample.name} · 试跑 {sample.trial.slice(0, 8)}
              </summary>
              <dl className="max-h-36 overflow-auto rounded-md bg-background p-2 whitespace-pre-wrap">
                {Object.entries(sample.output).map(([key, value]) => (
                  <div key={key}>
                    <dt title={key} className="text-muted-foreground">
                      {key}
                    </dt>
                    <dd>
                      {typeof value === "boolean"
                        ? value
                          ? "是"
                          : "否"
                        : typeof value === "object"
                          ? JSON.stringify(value)
                          : String(value)}
                    </dd>
                  </div>
                ))}
              </dl>
            </details>
            <Button
              className="ml-auto"
              type="button"
              variant="ghost"
              size="icon-xs"
              aria-label={"取消使用 " + sample.name}
              title="取消使用"
              onClick={() => release(id)}
            >
              <X />
            </Button>
          </div>
        ))}
      </div>
      <p className="leading-relaxed text-muted-foreground">
        {scope && scope !== "only"
          ? "本次会重新执行所需的步骤。样例仍保留，供单独测试时使用。"
          : "在接收这些结果的步骤选「只试这一步」即可自动填入。修改流程内容或退出编辑器后清除，完整试跑和发布不使用样例。"}
      </p>
    </section>
  );
}

function compatible(value: unknown, type: Port["type"]) {
  if (type === "boolean") return typeof value === "boolean";
  if (type === "text")
    return (
      typeof value === "string" && value.trim() !== "" && value.length <= 4000
    );
  return (
    (type === "integer" || type === "quantity") &&
    typeof value === "number" &&
    Number.isInteger(value) &&
    Math.abs(value) <= 1e9 &&
    (type === "integer" || value > 0)
  );
}

export function useFrozenInputs(
  node: GraphNode | undefined,
  fields: Port[],
): {
  values: Record<string, string>;
  origins: Record<string, string>;
  warnings: string[];
  used: string[];
} {
  const { samples } = useContext(Freeze);
  const values: Record<string, string> = {};
  const origins: Record<string, string> = {};
  const warnings: string[] = [];
  const used: string[] = [];
  if (node)
    for (const p of fields) {
      const ref = node.fields[p.key];
      if (!ref) continue;
      const [id, key] = ref.split(".");
      const sample = samples.get(id);
      if (!sample) continue;
      const value = sample.output[key];
      if (!Object.hasOwn(sample.output, key) || !compatible(value, p.type)) {
        warnings.push(p.label + " 无法使用这份样例，请手动填写。");
        continue;
      }
      values[p.key] = String(value);
      used.push(id);
      origins[p.key] = sample.name + " · " + key;
    }
  if (node?.operation === "merge" && Object.keys(values).length > 1) {
    warnings.push("两条分支都有样例，请取消一份或手动填写一项。");
    return { values: {}, origins: {}, warnings, used: [] };
  }
  return { values, origins, warnings, used };
}
