import { useId, type ReactNode } from "react";
import { DiagramViewport } from "./DiagramViewport";
import "./relationship-diagram.css";
export type DiagramNode = {
  id: string;
  x: number;
  y: number;
  width: number;
  height: number;
  content: ReactNode;
};
export type DiagramEdge = {
  id: string;
  path: string;
  x: number;
  y: number;
  running?: boolean;
  selected?: boolean;
  color?: string;
  dashed?: boolean;
  arrow?: "open" | "filled";
  label: ReactNode;
};
/** Presentation only: callers supply layout, accessible controls and domain state. */
export function RelationshipDiagram({
  width,
  height,
  nodes,
  edges,
  fit = false,
}: {
  width: number;
  height: number;
  nodes: DiagramNode[];
  edges: DiagramEdge[];
  fit?: boolean;
}) {
  const marker = useId().replaceAll(":", "");
  const diagram = (
    <div className="relationship-diagram" style={{ width, height }}>
      <svg
        width={width}
        height={height}
        className="relationship-connectors"
        aria-hidden="true"
      >
        <defs>
          {edges.map((edge, index) => (
            <marker
              key={edge.id}
              id={`${marker}-${index}`}
              viewBox="0 0 10 10"
              refX="9"
              refY="5"
              markerWidth={edge.arrow === "open" ? "5" : "7"}
              markerHeight={edge.arrow === "open" ? "5" : "7"}
              orient="auto-start-reverse"
            >
              <path
                d={
                  edge.arrow === "open"
                    ? "M 2 2 L 8 5 L 2 8"
                    : "M 0 0 L 10 5 L 0 10 z"
                }
                fill={
                  edge.arrow === "open"
                    ? "none"
                    : (edge.color ?? "var(--diagram-accent, currentColor)")
                }
                stroke={
                  edge.arrow === "open"
                    ? (edge.color ?? "var(--diagram-line, currentColor)")
                    : undefined
                }
                strokeWidth={edge.arrow === "open" ? 1.4 : undefined}
              />
            </marker>
          ))}
        </defs>
        {edges.map((edge, index) => (
          <g
            key={edge.id}
            className="relationship-connector"
            data-running={edge.running}
            data-selected={edge.selected}
            data-edge-id={edge.id}
          >
            <path
              d={edge.path}
              className="relationship-line"
              style={edge.color ? { stroke: edge.color } : undefined}
              strokeDasharray={edge.dashed ? "5 5" : undefined}
              markerEnd={`url(#${marker}-${index})`}
            />
            {edge.running && (
              <path d={edge.path} className="relationship-flow" />
            )}
          </g>
        ))}
      </svg>
      {nodes.map((node) => (
        <div
          key={node.id}
          className="relationship-node"
          style={{
            left: node.x,
            top: node.y,
            width: node.width,
            height: node.height,
          }}
        >
          {node.content}
        </div>
      ))}
      {edges.map((edge) => (
        <div
          key={edge.id}
          className="relationship-label"
          data-selected={edge.selected}
          style={{ left: edge.x, top: edge.y }}
        >
          {edge.label}
        </div>
      ))}
    </div>
  );
  return fit ? (
    <DiagramViewport width={width} height={height}>
      {diagram}
    </DiagramViewport>
  ) : (
    <div className="relationship-diagram-scroll">{diagram}</div>
  );
}
