import { expect, test } from "vitest";
import { relationFixture } from "./graphLayout.fixtures";
import { mcpRelations } from "./mcpRelations";
import {
  layoutRelations,
  curvePath,
  NODE_WIDTH,
  NODE_HEIGHT,
  MCP_NODE_WIDTH,
  MCP_NODE_HEIGHT,
  CAPTION_HEIGHT,
  ROOT_NODE_SIZE,
} from "./graphLayout";
test("an empty relationship graph has finite zero-sized geometry", () => {
  const layout = layoutRelations(JSON.stringify({ nodes: [], edges: [] }));
  expect(layout.width).toBe(0);
  expect(layout.height).toBe(0);
  expect(Number.isFinite(layout.width)).toBe(true);
  expect(Number.isFinite(layout.height)).toBe(true);
  expect(layout.nodes.size).toBe(0);
  expect(layout.edges.size).toBe(0);
});

test.each([false, true])(
  "seven/eight-node layouts retain shared MCPs, cycles and readable node footprints (%s)",
  (complex) => {
    const graph = relationFixture(complex);
    const mcps = mcpRelations(graph);
    const nodes = [...graph.nodes, ...mcps.nodes];
    const edges = [...graph.edges, ...mcps.edges];
    const layout = layoutRelations(
      JSON.stringify({
        nodes: nodes.map((node) => node.id).sort(),
        edges,
        sizes: Object.fromEntries(
          nodes.map((node) => {
            const size =
              node.id === "builtin:assistant"
                ? ROOT_NODE_SIZE
                : node.id.startsWith("mcp:")
                  ? MCP_NODE_WIDTH
                  : NODE_WIDTH;
            return [node.id, { width: size, height: size }];
          }),
        ),
      }),
    );
    expect(layout.nodes.size).toBe(complex ? 8 : 7);
    expect(layout.edges.size).toBe(complex ? 12 : 7);
    const boxes = [...layout.nodes.values()].map((node) => ({
      left: node.x - 80,
      right: node.x + 80,
      top: node.y - node.height / 2,
      bottom: node.y + node.height / 2 + CAPTION_HEIGHT,
    }));
    boxes.forEach((box, index) => {
      expect(box.left).toBeGreaterThanOrEqual(0);
      expect(box.top).toBeGreaterThanOrEqual(0);
      expect(box.right).toBeLessThanOrEqual(layout.width);
      expect(box.bottom).toBeLessThanOrEqual(layout.height);
      for (const other of boxes.slice(index + 1)) {
        expect(
          box.left < other.right &&
            box.right > other.left &&
            box.top < other.bottom &&
            box.bottom > other.top,
        ).toBe(false);
      }
    });
    for (const edge of layout.edges.values()) {
      expect(curvePath(edge.points)).not.toMatch(/NaN|undefined/);
      for (const point of edge.points) {
        expect(point.x).toBeGreaterThanOrEqual(0);
        expect(point.y).toBeGreaterThanOrEqual(0);
        expect(point.x).toBeLessThanOrEqual(layout.width);
        expect(point.y).toBeLessThanOrEqual(layout.height);
      }
    }
    const captions = [...layout.nodes.entries()].map(([id, node]) => ({
      id,
      left: node.x - 80,
      right: node.x + 80,
      top: node.y + node.height / 2 + 10,
      bottom: node.y + node.height / 2 + CAPTION_HEIGHT,
    }));
    const collisions = [...layout.edges.entries()].flatMap(([id, edge]) => {
      const points = sampleCurve(curvePath(edge.points));
      return captions
        .filter((box) =>
          points.some(
            (p) =>
              p.x > box.left + 1 &&
              p.x < box.right - 1 &&
              p.y > box.top + 1 &&
              p.y < box.bottom - 1,
          ),
        )
        .map((box) => `${id} intersects ${box.id}`);
    });
    expect(collisions).toEqual([]);
  },
);

// Inspect the rendered curve, including rounded corners, rather than only
// Dagre's control points, which can miss a curve crossing a node's caption.
function sampleCurve(path: string) {
  const tokens = path.match(/[MLQ]|-?\d+(?:\.\d+)?(?:e[-+]?\d+)?/g)!;
  const samples: { x: number; y: number }[] = [];
  let index = 0,
    from = { x: 0, y: 0 };
  while (index < tokens.length) {
    const command = tokens[index++];
    const next = () => ({ x: +tokens[index++], y: +tokens[index++] });
    if (command === "M") {
      from = next();
      continue;
    }
    const control = next();
    const end = command === "Q" ? next() : control;
    for (let step = 0; step <= 80; step++) {
      const t = step / 80,
        u = 1 - t;
      samples.push(
        command === "Q"
          ? {
              x: u * u * from.x + 2 * u * t * control.x + t * t * end.x,
              y: u * u * from.y + 2 * u * t * control.y + t * t * end.y,
            }
          : {
              x: from.x + (end.x - from.x) * t,
              y: from.y + (end.y - from.y) * t,
            },
      );
    }
    from = end;
  }
  return samples;
}
test("MCP links point into the smaller service symbol with room for captions", () => {
  const layout = layoutRelations(
    JSON.stringify({
      nodes: ["agent", "mcp"],
      edges: [{ id: "use", source: "agent", target: "mcp" }],
      sizes: { mcp: { width: MCP_NODE_WIDTH, height: MCP_NODE_HEIGHT } },
    }),
  );
  const agent = layout.nodes.get("agent")!;
  const mcp = layout.nodes.get("mcp")!;
  const edge = layout.edges.get("use")!;
  expect(mcp.x).toBeGreaterThan(agent.x);
  expect(edge.points[0].x).toBeGreaterThan(agent.x + NODE_WIDTH / 2);
  expect(edge.points.at(-1)!.x).toBeLessThan(mcp.x - MCP_NODE_WIDTH / 2);
  expect(mcp.x + MCP_NODE_WIDTH / 2).toBeLessThanOrEqual(layout.width);
  expect(mcp.y + MCP_NODE_HEIGHT / 2 + CAPTION_HEIGHT).toBeLessThanOrEqual(
    layout.height,
  );
});
test("branch, return, self and isolated nodes have bounded finite diagram geometry", () => {
  const topology = JSON.stringify({
    nodes: ["a", "b", "c", "isolated"],
    edges: [
      { id: "ab", source: "a", target: "b" },
      { id: "ac", source: "a", target: "c" },
      { id: "ba", source: "b", target: "a" },
      { id: "aa", source: "a", target: "a" },
    ],
  });
  const layout = layoutRelations(topology);
  expect(layout.nodes.size).toBe(4);
  for (const node of layout.nodes.values()) {
    expect(node.x - NODE_WIDTH / 2).toBeGreaterThanOrEqual(0);
    expect(node.y - NODE_HEIGHT / 2).toBeGreaterThanOrEqual(0);
    expect(node.x + NODE_WIDTH / 2).toBeLessThanOrEqual(layout.width);
    expect(node.y + NODE_HEIGHT / 2 + CAPTION_HEIGHT).toBeLessThanOrEqual(
      layout.height,
    );
  }
  for (const edge of layout.edges.values()) {
    expect(curvePath(edge.points)).not.toMatch(/NaN|undefined/);
    expect(edge.points.length).toBeGreaterThan(1);
  }
  expect(curvePath(layout.edges.get("ab")!.points)).not.toBe(
    curvePath(layout.edges.get("ba")!.points),
  );
  const self = layout.edges.get("aa")!;
  const origin = layout.nodes.get("a")!;
  expect(self.points[0]).toEqual({
    x: origin.x + origin.width / 2 + 3,
    y: origin.y,
  });
  expect(self.points.at(-1)).toEqual({
    x: origin.x,
    y: origin.y - origin.height / 2 - 5,
  });
  expect(self.points.every((point) => point.y <= origin.y)).toBe(true);
  expect(layoutRelations(topology)).toEqual(layout);
});

test("a short relationship map follows edges rather than identifier order", () => {
  const layout = layoutRelations(
    JSON.stringify({
      nodes: ["a-service", "z-main", "m-agent"],
      edges: [
        { id: "delegate", source: "z-main", target: "m-agent" },
        { id: "use", source: "m-agent", target: "a-service" },
      ],
    }),
  );
  expect(layout.nodes.get("z-main")!.x).toBeLessThan(
    layout.nodes.get("m-agent")!.x,
  );
  expect(layout.nodes.get("m-agent")!.x).toBeLessThan(
    layout.nodes.get("a-service")!.x,
  );
  for (const node of layout.nodes.values()) {
    expect(node.y + node.height / 2 + CAPTION_HEIGHT).toBeLessThanOrEqual(
      layout.height,
    );
  }
});

test("one or two direct collaborators fit beside chat with room for full captions", () => {
  for (const children of [["a"], ["a", "b"]]) {
    const layout = layoutRelations(
      JSON.stringify({
        nodes: [...children, "main"],
        edges: children.map((id) => ({ id, source: "main", target: id })),
        sizes: { main: { width: ROOT_NODE_SIZE, height: ROOT_NODE_SIZE } },
      }),
    );
    // A 375px sheet leaves 340px for the diagram.
    expect(layout.width).toBeLessThanOrEqual(340);
    for (const node of layout.nodes.values()) {
      expect(node.x).toBeGreaterThanOrEqual(80);
      expect(node.x + 80).toBeLessThanOrEqual(layout.width);
      expect(node.y + node.height / 2 + CAPTION_HEIGHT).toBeLessThanOrEqual(
        layout.height,
      );
    }
    for (const id of children) {
      const target = layout.nodes.get(id)!;
      expect(target.x - layout.nodes.get("main")!.x).toBeGreaterThanOrEqual(
        160,
      );
      expect(layout.edges.get(id)!.points.at(-1)!.y).toBe(target.y);
    }
    if (children.length === 2)
      expect(
        Math.abs(layout.nodes.get("a")!.y - layout.nodes.get("b")!.y),
      ).toBeGreaterThanOrEqual(NODE_HEIGHT + CAPTION_HEIGHT);
  }
});
