import type { components } from "@/lib/api-schema";
import type { GraphNode, WorkflowGraph } from "./types";
import { createNode, typeNames } from "./nodes";

type Step = components["schemas"]["WorkflowStep"];
type Kind = NonNullable<GraphNode["result_kind"]>;
export type Extraction = {
  source: GraphNode;
  key: string;
  kind: Kind;
  raw: string;
};
export type TrialSample = {
  graph: WorkflowGraph;
  target: string;
  raw: string;
  origin: string;
};

export function appendExtraction(
  graph: WorkflowGraph,
  { source, key, kind }: Extraction,
) {
  const x = source.x > 999600 ? source.x - 384 : source.x + 384;
  const node = createNode("extract", x, source.y, graph.nodes);
  while (
    graph.nodes.some(
      (n) => Math.abs(n.x - x) < 335 && Math.abs(n.y - node.y) < 350,
    )
  ) {
    node.y = node.y > 999600 ? -1_000_000 : node.y + 384;
  }
  node.name = Array.from("提取 " + key)
    .slice(0, 100)
    .join("");
  node.content = key;
  node.result_kind = kind;
  node.fields = { source: source.id + ".result" };
  return {
    graph: { ...graph, nodes: [...graph.nodes, node] },
    target: node.id,
  };
}

export function ReceiptFields({
  source,
  step,
  add,
}: {
  source?: GraphNode;
  step: Step;
  add: (v: Extraction) => void;
}) {
  const raw = step.output?.result;
  const fields = Object.entries(step.json_fields ?? {});
  if (
    source?.operation !== "mcp" ||
    source.when ||
    step.status !== "succeeded" ||
    typeof raw !== "string" ||
    !fields.length
  )
    return null;
  let data: Record<string, unknown>;
  // The server chooses the keys and types with the runtime's strict parser.
  // Parse only to render previews. The node always reads the real receipt.
  try {
    data = JSON.parse(raw.replace(/^\uFEFF/, ""));
  } catch {
    return null;
  }
  return (
    <section className="mt-2 space-y-1 rounded-lg border p-2 text-xs">
      <strong>从 {source.name} 的回执提取</strong>
      {raw.length > 4000 && (
        <p>回执超过单测输入上限。可添加提取节点，再用较短的样例测试。</p>
      )}
      {fields.map(([key, kind]) => (
        <button
          type="button"
          aria-label={"使用字段 " + key}
          className="flex w-full items-center gap-2 rounded-md p-2 text-left hover:bg-muted focus:bg-muted"
          key={key}
          onClick={() => add({ source, key, kind, raw })}
        >
          <div className="min-w-0 flex-1">
            <code className="block truncate" title={key}>
              {key}
            </code>
            <span className="block truncate text-muted-foreground">
              {typeNames[kind]} · {String(data[key])}
            </span>
          </div>
          <span className="text-primary">用于下一步</span>
        </button>
      ))}
    </section>
  );
}
