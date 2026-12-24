import dagre from "@dagrejs/dagre";

export const NODE_WIDTH = 48;
export const NODE_HEIGHT = 48;
export const ROOT_NODE_SIZE = 60;
export const MCP_NODE_WIDTH = 40;
export const MCP_NODE_HEIGHT = 40;
export const CAPTION_HEIGHT = 72;
const CAPTION_WIDTH = 160;
const PORT_CLEARANCE = CAPTION_WIDTH / 2 + 16;
type Point = { x: number; y: number };
type LayoutNode = Point & { width: number; height: number };
type LayoutEdge = Point & { points: Point[] };
type Topology = {
  nodes: string[];
  edges: { id: string; source: string; target: string }[];
  sizes?: Record<string, { width: number; height: number }>;
};
type RelationLayout = {
  width: number;
  height: number;
  nodes: Map<string, LayoutNode>;
  edges: Map<string, LayoutEdge>;
};

function chainOrder({ nodes, edges }: Topology): string[] | null {
  if (nodes.length > 3 || edges.length !== nodes.length - 1) return null;
  const incoming = new Map<string, number>();
  const outgoing = new Map<string, string>();
  const ids = new Set(nodes);
  for (const edge of edges) {
    if (
      !ids.has(edge.source) ||
      !ids.has(edge.target) ||
      outgoing.has(edge.source)
    )
      return null;
    outgoing.set(edge.source, edge.target);
    incoming.set(edge.target, (incoming.get(edge.target) ?? 0) + 1);
    if (incoming.get(edge.target)! > 1) return null;
  }
  const roots = nodes.filter((id) => !incoming.has(id));
  if (roots.length !== 1) return null;
  const order: string[] = [];
  let current: string | undefined = roots[0];
  while (current && !order.includes(current)) {
    order.push(current);
    current = outgoing.get(current);
  }
  return order.length === nodes.length ? order : null;
}

// Only topology and symbol sizes affect geometry; live statuses never move it.
export function layoutRelations(topology: string): RelationLayout {
  const input = JSON.parse(topology) as Topology;
  const { nodes, edges, sizes } = input;
  if (!nodes.length && !edges.length)
    return { width: 0, height: 0, nodes: new Map(), edges: new Map() };
  const size = (id: string) =>
    sizes?.[id] ?? { width: NODE_WIDTH, height: NODE_HEIGHT };
  const fork =
    nodes.length === 3 &&
    edges.length === 2 &&
    edges[0].source === edges[1].source &&
    new Set([edges[0].source, edges[0].target, edges[1].target]).size === 3;
  const order = fork
    ? [edges[0].source, edges[0].target, edges[1].target]
    : chainOrder(input);
  if (order) {
    const coordinates = fork
      ? [
          { x: 82, y: 144 },
          { x: 258, y: 64 },
          { x: 258, y: 224 },
        ]
      : order.length === 1
        ? [{ x: 120, y: 72 }]
        : order.length === 2
          ? [
              { x: 82, y: 160 },
              { x: 258, y: 90 },
            ]
          : [
              { x: 110, y: 170 },
              { x: 290, y: 90 },
              { x: 470, y: 210 },
            ];
    const positioned = new Map(
      order.map((id, index) => [id, { ...coordinates[index], ...size(id) }]),
    );
    return {
      width: order.length === 1 ? 240 : order.length === 2 || fork ? 340 : 580,
      height: order.length === 1 ? 220 : order.length === 2 ? 300 : 340,
      nodes: positioned,
      edges: new Map(
        edges.map((edge) => {
          const source = positioned.get(edge.source)!;
          const target = positioned.get(edge.target)!;
          const start = { x: source.x + source.width / 2 + 3, y: source.y };
          const end = { x: target.x - target.width / 2 - 5, y: target.y };
          const middle = (start.x + end.x) / 2;
          return [
            edge.id,
            {
              x: middle,
              y: (start.y + end.y) / 2 - 10,
              points: [
                start,
                { x: middle, y: start.y },
                { x: middle, y: end.y },
                end,
              ],
            },
          ];
        }),
      ),
    };
  }
  // Dagre retains shared destinations, return edges, cycles and self calls.
  // Row spacing and outer margins reserve room for external node captions.
  const graph = new dagre.graphlib.Graph({ multigraph: true });
  graph.setGraph({
    rankdir: "LR",
    ranksep: 64,
    nodesep: 36,
    marginx: 88,
    marginy: 48,
  });
  graph.setDefaultEdgeLabel(() => ({}));
  nodes.forEach((id) =>
    graph.setNode(id, {
      width: CAPTION_WIDTH,
      height: size(id).height + CAPTION_HEIGHT,
    }),
  );
  edges.forEach((edge) =>
    graph.setEdge(
      edge.source,
      edge.target,
      { width: 70, height: 22, labelpos: "c" },
      edge.id,
    ),
  );
  dagre.layout(graph);
  const positioned = new Map(
    nodes.map((id) => {
      const node = graph.node(id);
      return [id, { x: node.x, y: node.y - CAPTION_HEIGHT / 2, ...size(id) }];
    }),
  );
  return {
    width: graph.graph().width ?? 0,
    height: graph.graph().height ?? 0,
    nodes: positioned,
    edges: new Map(
      edges.map((edge) => {
        const source = positioned.get(edge.source)!;
        const target = positioned.get(edge.target)!;
        if (edge.source === edge.target) {
          const right = source.x + source.width / 2 + 54;
          const top = source.y - source.height / 2 - 38;
          return [
            edge.id,
            {
              x: right + 16,
              y: (source.y + top) / 2,
              points: [
                { x: source.x + source.width / 2 + 3, y: source.y },
                { x: right, y: source.y },
                { x: right, y: top },
                { x: source.x, y: top },
                { x: source.x, y: source.y - source.height / 2 - 5 },
              ],
            },
          ];
        }
        const routed = graph.edge({
          v: edge.source,
          w: edge.target,
          name: edge.id,
        });
        const sourceSide = routed.points[1].x >= source.x ? 1 : -1;
        const targetSide = routed.points.at(-2)!.x >= target.x ? 1 : -1;
        // Dagre routes around the full caption footprint. Leave the glyph
        // horizontally before bending, so rounding cannot cut across its text.
        const exit = { x: source.x + sourceSide * PORT_CLEARANCE, y: source.y };
        const entry = {
          x: target.x + targetSide * PORT_CLEARANCE,
          y: target.y,
        };
        return [
          edge.id,
          {
            ...routed,
            points: [
              {
                x: source.x + sourceSide * (source.width / 2 + 3),
                y: source.y,
              },
              exit,
              exit,
              ...routed.points.slice(1, -1),
              entry,
              entry,
              {
                x: target.x + targetSide * (target.width / 2 + 5),
                y: target.y,
              },
            ],
          },
        ];
      }),
    ),
  };
}

export function curvePath(points: Point[]) {
  if (!points.length) return "";
  let path = `M ${points[0].x} ${points[0].y}`;
  for (let i = 1; i < points.length - 1; i++) {
    const p = points[i],
      next = points[i + 1];
    path += ` Q ${p.x} ${p.y} ${(p.x + next.x) / 2} ${(p.y + next.y) / 2}`;
  }
  const last = points.at(-1)!;
  return `${path} L ${last.x} ${last.y}`;
}
