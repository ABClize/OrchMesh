import dagre from "@dagrejs/dagre";
import { MarkerType, type Connection, type Edge } from "@xyflow/react";
import {
  ancestors,
  createNode,
  inputPorts,
  outputPorts,
  connectionError,
  operations,
} from "./nodes";
import type { GraphNode, Port, WorkflowGraph } from "./types";
import { presetOp, presetToken, type Preset } from "./resourcePicker";

export type Socket = { nodeId: string; side: "source" | "target"; key: string };
export function newConnection(
  socket: Socket,
  id: string,
  key: string,
): [string, string, string, string] {
  return socket.side === "source"
    ? [socket.nodeId, socket.key, id, key]
    : [id, key, socket.nodeId, socket.key];
}

// Use the same port validation for a proposed component as for a wire
// between existing components. Each compatible parameter is an explicit choice.
export function matches(
  graph: WorkflowGraph,
  socket: Socket,
  presets: Preset[] = [],
) {
  const options = new Map<string, Port[]>();
  function check(token: string, node: GraphNode) {
    const draft = { ...graph, nodes: [...graph.nodes, node] };
    const ports =
      socket.side === "source" ? inputPorts(node) : outputPorts(node);
    options.set(
      token,
      ports.filter(
        (port) =>
          !connectionError(draft, ...newConnection(socket, node.id, port.key)),
      ),
    );
  }
  for (const op of operations) {
    if (
      (op === "input" || op === "output") &&
      graph.nodes.some((n) => n.operation === op)
    )
      continue;
    check(op, createNode(op, 0, 0, graph.nodes));
  }
  for (const preset of presets) {
    const op = presetOp(preset);
    const token = presetToken(preset);
    // Published assistants use the same dynamic ports as a new agent node.
    if (op === "agent") options.set(token, options.get(op) ?? []);
    else check(token, { ...createNode(op, 0, 0, graph.nodes), ...preset });
  }
  return options;
}

export const cardWidth = 272;
export const portColors: Record<Port["type"], string> = {
  integer: "var(--entity-tool)",
  quantity: "var(--entity-tool)",
  text: "var(--entity-model)",
  branch: "var(--entity-skill)",
  boolean: "var(--entity-memory)",
  any: "var(--entity-knowledge)",
  control: "var(--control-border)",
};

export function wires(graph: WorkflowGraph): Edge[] {
  const sources = new Map(
    graph.nodes.map((node) => [node.id, outputPorts(node)]),
  );
  const edges: Edge[] = [];
  for (const node of graph.nodes) {
    const inputs = inputPorts(node);
    const wire = (ref: string, targetHandle: string) => {
      const [source, sourceHandle] = ref.split(".");
      const port = sources.get(source)?.find((p) => p.key === sourceHandle);
      if (!port || !inputs.some((p) => p.key === targetHandle)) return;
      edges.push({
        id: ref + "-" + node.id + "." + targetHandle,
        source,
        sourceHandle,
        target: node.id,
        targetHandle,
        ariaLabel: port.label + " → " + node.name,
        style: {
          stroke: portColors[port.type],
          strokeWidth: 2,
          strokeDasharray: port.type === "control" ? "5 5" : undefined,
        },
      });
    };
    for (const [key, ref] of Object.entries(node.fields))
      if (ref) wire(ref, key);
    if (node.when) wire(node.when, "when");
    for (const id of node.needs ?? []) wire(id + ".done", "needs");
  }
  return edges;
}

// Overview arrows represent execution order only. Field connections stay in
// the graph, including direct inputs also passed via an intermediate step.
export function executionOrder(graph: WorkflowGraph): Edge[] {
  const parents = new Map<string, Set<string>>();
  for (const { source, target } of wires(graph)) {
    if (!parents.has(target)) parents.set(target, new Set());
    parents.get(target)!.add(source);
  }
  const paths = new Map(graph.nodes.map((n) => [n.id, ancestors(graph, n.id)]));
  const links: Edge[] = [];
  for (const [target, sources] of parents) {
    for (const source of sources) {
      if (
        [...sources].some(
          (other) => other !== source && paths.get(other)?.has(source),
        )
      )
        continue;
      links.push({
        source,
        target,
        id: "order/" + source + "/" + target,
        selectable: false,
        deletable: false,
        reconnectable: false,
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: "var(--primary)",
          width: 15,
          height: 15,
        },
        style: { stroke: "var(--primary)" },
      });
    }
  }
  return links;
}

export function endpoints(
  edge: Connection | Edge,
): [string, string, string, string] {
  return [
    edge.source,
    edge.sourceHandle ?? "",
    edge.target,
    edge.targetHandle ?? "",
  ];
}

// A selection may depend on nodes outside it. Keep these references as-is so
// copied components continue to consume their original inputs in this flow.
export function duplicate(nodes: GraphNode[], selected: GraphNode[]) {
  const ids = new Map<string, string>();
  const copies: GraphNode[] = [];
  for (const node of selected) {
    if (node.operation === "input" || node.operation === "output") continue;
    const { id } = createNode(node.operation, 0, 0, [...nodes, ...copies]);
    ids.set(node.id, id);
    let offset = 48;
    while (
      nodes.some((n) => n.x === node.x + offset && n.y === node.y + offset)
    )
      offset += 48;
    copies.push({ ...node, id, x: node.x + offset, y: node.y + offset });
  }
  function remap(ref: string) {
    const [id] = ref.split(".");
    return ids.has(id) ? ids.get(id) + ref.slice(id.length) : ref;
  }
  return copies.map((node) => ({
    ...node,
    fields: Object.fromEntries(
      Object.entries(node.fields).map(([key, ref]) => [key, remap(ref)]),
    ),
    when: node.when ? remap(node.when) : node.when,
    needs: node.needs?.map(remap),
  }));
}

export function arrange(
  graph: WorkflowGraph,
  height: (id: string) => number | undefined,
): WorkflowGraph {
  const d = new dagre.graphlib.Graph()
    .setGraph({ rankdir: "LR", nodesep: 76, ranksep: 118 })
    .setDefaultEdgeLabel(() => ({}));
  for (const node of graph.nodes)
    d.setNode(node.id, { width: cardWidth, height: height(node.id) ?? 260 });
  for (const edge of wires(graph)) d.setEdge(edge.source, edge.target);
  dagre.layout(d);
  return {
    ...graph,
    nodes: graph.nodes.map((node) => {
      const p = d.node(node.id);
      return {
        ...node,
        x: Math.round(p.x - cardWidth / 2),
        y: Math.round(p.y - p.height / 2),
      };
    }),
  };
}
