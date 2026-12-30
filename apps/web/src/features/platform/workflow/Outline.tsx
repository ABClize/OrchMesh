import { useMemo, type ComponentProps } from "react";
import { ArrowRightToLine, ChevronRight, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import type { Canvas } from "./Canvas";
import { ComponentIcon } from "./CanvasLibrary";
import { useLibraryPreferences } from "./LibraryPreferences";
import { FixedValues } from "./ToolAccess";
import { Source, stepLabel } from "./Inspector";
import {
  createNode,
  depends,
  issues,
  operations,
  previousResult,
  outputPorts,
  orderedFields,
  removeNodes,
  resolvedInputs,
  sourceOptions,
  titles,
  typeNames,
} from "./nodes";
import type { GraphNode, WorkflowGraph } from "./types";
import "./outline.css";

type Props = ComponentProps<typeof Canvas> & { mode: "steps" | "fields" };
type Step = Props["steps"][number];

// Equal numbers are eligible together. A condition still selects just one side.
function ordered(graph: WorkflowGraph) {
  const groups = new Map<string, number>();
  const pending = graph.nodes.filter((n) => n.operation !== "note");
  const ids = new Set(pending.map((n) => n.id));
  for (let i = 1; i <= pending.length; i++) {
    const ready = pending.filter(
      (n) =>
        !groups.has(n.id) &&
        depends(n).every((d) => !ids.has(d) || groups.has(d)),
    );
    if (!ready.length) break;
    for (const n of ready) groups.set(n.id, i);
  }
  return graph.nodes
    .map((n) => ({ node: n, order: groups.get(n.id) }))
    .sort((a, b) => (a.order ?? Infinity) - (b.order ?? Infinity));
}

function value(result: unknown) {
  return typeof result === "string" ? result : JSON.stringify(result);
}

function Mapping({
  editor,
  node,
  step,
  optionsFor,
}: {
  editor: Props;
  node: GraphNode;
  step?: Step;
  optionsFor: ReturnType<typeof sourceOptions>;
}) {
  const { graph, onChange, locked } = editor;
  const inputs = resolvedInputs(graph, node);
  const input = node.operation === "input";
  return (
    <div className="omfo-mapping">
      <FixedValues node={node} />
      {inputs.map((p) => {
        const observed = input ? step?.output?.[p.key] : step?.inputs?.[p.key];
        return (
          <div className="omfo-field" key={p.key}>
            <div>
              {p.label} {p.label !== p.key && <code>{p.key}</code>}
            </div>
            {input ? (
              <span>{typeNames[p.type]}</span>
            ) : (
              <Source
                editor={{ node, graph, onChange }}
                p={p}
                label={node.name + "的" + p.label + "来源"}
                disabled={locked}
                optionsFor={optionsFor}
              />
            )}
            {observed != null && <output>{value(observed)}</output>}
          </div>
        );
      })}
      {!input &&
        outputPorts(node)
          .filter((p) => p.type !== "control" && p.type !== "branch")
          .map((p) => (
            <div className="omfo-field" key={"out:" + p.key}>
              <div>
                {p.label} <code>{p.key}</code>
              </div>
              <span>输出 · {typeNames[p.type]}</span>
              {step?.output?.[p.key] != null && (
                <output>{value(step.output[p.key])}</output>
              )}
            </div>
          ))}
      {!inputs.length && node.operation === "output" && (
        <p>打开节点配置，添加交付字段。</p>
      )}
    </div>
  );
}
export function Outline(props: Props) {
  const {
    graph,
    mode,
    selected,
    onSelect,
    agents,
    onChange,
    locked,
    onRun,
    steps,
  } = props;
  const fields = mode === "fields";
  const preferences = useLibraryPreferences();
  const optionsFor = useMemo(
    () => (fields ? sourceOptions(graph) : null),
    [fields, graph],
  );
  const problems = issues(graph);
  const full = graph.nodes.length >= 64;
  const names = new Map(graph.nodes.map((n) => [n.id, n.name]));
  return (
    <div
      className="omfo"
      tabIndex={0}
      role="region"
      aria-label={fields ? "字段映射" : "执行步骤"}
    >
      <div className="omfo-body">
        <div className="omfo-head">
          <h2>{fields ? "字段映射" : "执行步骤"}</h2>
          <NativeSelect
            size="sm"
            aria-label="添加组件"
            value=""
            disabled={locked || full}
            onChange={(e) => {
              const op = operations.find((op) => op === e.target.value);
              if (!op) return;
              const x = graph.nodes.length
                ? Math.max(...graph.nodes.map((n) => n.x)) + 386
                : 0;
              const node = createNode(op, x, 120, graph.nodes);
              previousResult(graph, node, selected ? [selected] : []);
              onChange({ ...graph, nodes: [...graph.nodes, node] });
              preferences?.remember(op);
              onSelect(node.id);
            }}
          >
            <option value="">{full ? "已达 64 个节点" : "＋ 添加组件"}</option>
            {operations.map((op) => (
              <option
                key={op}
                value={op}
                disabled={
                  ["input", "output"].includes(op) &&
                  graph.nodes.some((n) => n.operation === op)
                }
              >
                {titles[op]}
              </option>
            ))}
          </NativeSelect>
        </div>
        <p>
          {fields
            ? "选择来源，试运行后核对每个字段的实际值。"
            : graph.nodes.some((n) => n.operation === "mcp")
              ? "独立的智能体可以并行，MCP 工具逐个调用。条件分支只执行命中项。"
              : "相同序号可以并行。“是”和“否”只执行命中的分支。"}
        </p>
        {!graph.nodes.length && (
          <div className="omfo-empty">
            从“添加组件”开始，先定义工作流输入，再连接处理步骤和交付结果。
          </div>
        )}
        {ordered(graph).map(({ node: n, order }) => {
          const { id, name, operation: op } = n;
          const step = steps.find((s) => s.id === id);
          const problem = problems.find((p) => p.id === id);
          const [gate, side] = n.when?.split(".") ?? [];
          const sources = [...new Set(depends(n))]
            .filter((d) => d !== gate)
            .map((d) => names.get(d) ?? d);
          const agent = agents.find((a) => a.id === n.binding?.agent_id);
          return (
            <section
              key={id}
              data-selected={selected === id}
              className="omfo-node"
            >
              <div className="omfo-heading">
                <button
                  type="button"
                  className="omfo-select"
                  aria-label={"配置 " + name}
                  onClick={() => onSelect(id)}
                >
                  <span>{order ? String(order).padStart(2, "0") : "—"}</span>
                  <ComponentIcon operation={op} />
                  <strong>{name || titles[op]}</strong>
                  {step && (
                    <small data-status={step.status}>{stepLabel(step)}</small>
                  )}
                  <ChevronRight size={14} />
                </button>
                {op !== "note" && (
                  <Button
                    title="从头跑到这一步"
                    size="icon-sm"
                    variant="ghost"
                    aria-label={"运行到 " + name}
                    onClick={() => onRun("until", id)}
                  >
                    <ArrowRightToLine />
                  </Button>
                )}
                {!locked && (
                  <Button
                    title="删除组件"
                    size="icon-sm"
                    variant="ghost"
                    aria-label={"删除 " + name}
                    onClick={() => {
                      onChange(removeNodes(graph, [id]));
                      if (selected === id) onSelect(null);
                    }}
                  >
                    <Trash2 />
                  </Button>
                )}
              </div>
              {op === "note" ? (
                <p>{n.content}</p>
              ) : (
                <>
                  {gate && (
                    <p className="omfo-route">
                      {names.get(gate) ?? gate} · {side === "yes" ? "是" : "否"}
                    </p>
                  )}
                  {n.binding && (
                    <p>
                      {agent?.name ?? "智能体"} ·{" "}
                      {n.binding.version_id.slice(0, 8)}
                    </p>
                  )}
                  {problem && <p className="omfo-error">{problem.message}</p>}
                  {optionsFor ? (
                    <Mapping
                      editor={props}
                      node={n}
                      step={step}
                      optionsFor={optionsFor}
                    />
                  ) : (
                    <>
                      {!!sources.length && <p>来自 {sources.join("、")}</p>}
                      {op === "condition" && (
                        <p>
                          {n.fields.value || "比较字段"} {n.operator}{" "}
                          {n.threshold ?? 0}
                        </p>
                      )}
                      {step?.output && (
                        <p className="omfo-value">
                          {orderedFields(step.output)
                            .map((key) => value(step.output?.[key]))
                            .join(" · ")}
                        </p>
                      )}
                    </>
                  )}
                  {step?.error && <p className="omfo-error">{step.error}</p>}
                </>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}
