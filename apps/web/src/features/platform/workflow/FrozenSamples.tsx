import { createContext, useContext, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import type { components } from "@/lib/api-schema";
import { Snowflake, X } from "lucide-react";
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

export function FreezeButton({
  step,
  compact = false,
}: {
  step: Step;
  compact?: boolean;
}) {
  const { samples, trial, wired, capture, release } = useContext(Freeze);
  if (step.private_to_caller)
    return compact ? null : (
      <p className="text-xs text-muted-foreground">
        包含私有答复，无法冻结或回填。
      </p>
    );
  if (!trial || !eligible(step, wired)) return null;
  const current = samples.get(step.id);
  const active = trial === current?.trial;
  const label = active ? "解冻" : current ? "替换冻结结果" : "冻结输出";
  return (
    <Button
      type="button"
      size={compact ? "icon-sm" : "xs"}
      variant={active ? "secondary" : compact ? "ghost" : "outline"}
      className={current ? "text-primary" : undefined}
      title={label + " · 试跑 " + trial.slice(0, 8)}
      aria-pressed={active}
      aria-label={
        compact
          ? label + " · " + step.name
          : active
            ? "解冻 " + step.name + " 的输出"
            : current
              ? "替换 " + step.name + " 的冻结结果"
              : "冻结 " + step.name + " 的输出"
      }
      onClick={() => (active ? release(step.id) : capture(step))}
    >
      <Snowflake />
      {!compact && label}
    </Button>
  );
}

export function SampleList({ scope }: { scope?: Trial["scope"] }) {
  const { samples, release } = useContext(Freeze);
  if (!samples.size) return null;
  return (
    <section className="space-y-2 rounded-lg border border-primary/25 bg-primary/5 p-3 text-xs [overflow-wrap:anywhere]">
      <div className="flex items-center gap-1 text-primary">
        <Snowflake size={14} />
        <strong>已冻结 {samples.size} 个节点</strong>
        <Button
          type="button"
          className="ml-auto"
          variant="ghost"
          size="xs"
          onClick={() => release()}
        >
          全部解冻
        </Button>
      </div>
      <div className="max-h-44 space-y-1 overflow-auto">
        {Array.from(samples, ([id, sample]) => (
          <div className="flex items-start gap-1" key={id}>
            <details className="min-w-0 flex-1">
              <summary className="cursor-pointer leading-6">
                {sample.name} · 试跑 {sample.trial.slice(0, 8)}
              </summary>
              <pre className="max-h-36 overflow-auto rounded-md bg-background p-2 whitespace-pre-wrap">
                {JSON.stringify(sample.output, null, 2)}
              </pre>
            </details>
            <Button
              className="ml-auto"
              type="button"
              variant="ghost"
              size="icon-xs"
              aria-label={"解冻 " + sample.name}
              title="解冻"
              onClick={() => release(id)}
            >
              <X />
            </Button>
          </div>
        ))}
      </div>
      <p className="leading-relaxed text-muted-foreground">
        {scope && scope !== "only"
          ? "本次将实际运行上游，不使用冻结结果。"
          : "仅测下游节点时按连线填入。更换候选或退出编辑器后清除。整图和发布不使用冻结结果。"}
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
} {
  const { samples } = useContext(Freeze);
  const values: Record<string, string> = {};
  const origins: Record<string, string> = {};
  const warnings: string[] = [];
  if (node)
    for (const p of fields) {
      const ref = node.fields[p.key];
      if (!ref) continue;
      const [id, key] = ref.split(".");
      const sample = samples.get(id);
      if (!sample) continue;
      const value = sample.output[key];
      if (!Object.hasOwn(sample.output, key) || !compatible(value, p.type)) {
        warnings.push(
          p.label + " 与冻结输出的类型或试跑输入限制不符，请手动填写。",
        );
        continue;
      }
      values[p.key] = String(value);
      origins[p.key] = sample.name + " · " + key;
    }
  if (node?.operation === "merge" && Object.keys(values).length > 1) {
    warnings.push("两条分支都已冻结，请解冻其中一条或自行填写一项。");
    return { values: {}, origins: {}, warnings };
  }
  return { values, origins, warnings };
}
