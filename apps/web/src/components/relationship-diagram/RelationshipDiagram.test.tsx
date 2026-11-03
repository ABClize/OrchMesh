// @vitest-environment jsdom
import { afterEach, expect, test } from "vitest";
import { cleanup, render } from "@testing-library/react";
import { RelationshipDiagram } from "./RelationshipDiagram";

afterEach(cleanup);
test("each directional edge keeps its own stroke and matching arrowhead while uncolored callers retain the default", () => {
  const edges = [
    { id: "forward", color: "var(--chart-1)" },
    { id: "return", color: "var(--chart-3)" },
    { id: "default" },
  ].map((edge) => ({
    ...edge,
    path: "M 0 0 L 10 10",
    x: 10,
    y: 10,
    label: edge.id,
  }));
  const { container } = render(
    <RelationshipDiagram width={100} height={100} nodes={[]} edges={edges} />,
  );
  const markers = new Set<string>();
  for (const edge of edges) {
    const line = container.querySelector(
      `[data-edge-id="${edge.id}"] .relationship-line`,
    )!;
    const id = line.getAttribute("marker-end")!.slice(5, -1);
    markers.add(id);
    expect(
      document.getElementById(id)!.querySelector("path")!.getAttribute("fill"),
    ).toBe(edge.color ?? "var(--diagram-accent, currentColor)");
    expect(line.getAttribute("style") ?? "").toBe(
      edge.color ? `stroke: ${edge.color};` : "",
    );
  }
  expect(markers.size).toBe(edges.length);
});
