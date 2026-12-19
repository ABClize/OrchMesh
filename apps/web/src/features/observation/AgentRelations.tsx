import { useMemo, useRef, type CSSProperties, type ReactNode } from "react";
import { CircleAlert, MessageCircle, Pause, LoaderCircle } from "lucide-react";
import { RelationshipDiagram } from "@/components/relationship-diagram/RelationshipDiagram";
import { BrandMark } from "@/components/brand-mark";
import { EntityIcon } from "@/components/entity-icon";
import { assignIdentityColors } from "./agentIdentityColors";
import {
  layoutRelations,
  curvePath,
  NODE_WIDTH,
  NODE_HEIGHT,
  ROOT_NODE_SIZE,
  MCP_NODE_WIDTH,
  MCP_NODE_HEIGHT,
} from "./graphLayout";
import { activityLabel, countsLabel, type AgentGraph } from "./model";
import { mcpRelations } from "./mcpRelations";
import { leadingActivity, activityTone } from "./ObservationStatus";
import "./relationMap.css";

function MapNode({
  name,
  kind,
  brand,
  caption,
  counts,
  selected,
  onClick,
  label,
  color,
}: {
  name: string;
  kind: "main" | "agent" | "mcp";
  brand: boolean;
  caption: string;
  counts: Record<string, number>;
  selected: boolean;
  onClick: () => void;
  label: string;
  color: string;
}) {
  const activity = leadingActivity(counts);
  const tone = activityTone(activity);
  const StateIcon =
    tone === "failed"
      ? CircleAlert
      : tone === "running"
        ? LoaderCircle
        : activity === "waiting_user"
          ? MessageCircle
          : Pause;
  return (
    <button
      type="button"
      className="relation-map-node"
      style={{ "--agent-color": color } as CSSProperties}
      aria-expanded={selected}
      aria-label={label}
      onClick={onClick}
      data-running={Object.entries(counts).some(
        ([key, count]) => count > 0 && activityTone(key) === "running",
      )}
    >
      <span
        className="relation-map-symbol"
        data-kind={kind}
        data-tone={tone}
        title={countsLabel(counts)}
      >
        {brand ? (
          <BrandMark />
        ) : (
          <EntityIcon
            kind={kind === "mcp" ? "mcp" : "agent"}
            size={kind === "mcp" ? 20 : 23}
          />
        )}
        {["failed", "running", "waiting"].includes(tone) && (
          <StateIcon
            className="relation-map-state-mark"
            size={13}
            aria-hidden="true"
          />
        )}
      </span>
      <span className="relation-map-caption">
        <span className="relation-map-name" title={name}>
          {name}
        </span>
        <span className="relation-map-role">{caption}</span>
        {activity !== "succeeded" && activity !== "completed" && (
          <span className="relation-map-node-status" data-tone={tone}>
            {Object.values(counts).filter((count) => count > 0).length > 1
              ? countsLabel(counts)
              : activityLabel(activity)}
          </span>
        )}
      </span>
    </button>
  );
}

export function AgentRelations({
  graph,
  selected,
  onSelect,
  details,
}: {
  graph: AgentGraph;
  selected: string | null;
  onSelect: (kind: "node" | "edge", id: string) => void;
  details?: ReactNode;
}) {
  const mcps = mcpRelations(graph);
  const rootTasks = new Set(
    graph.calls.filter((call) => !call.parent_id).map((call) => call.id),
  );
  const roots = new Set(
    graph.nodes
      .filter((node) => node.task_ids.some((id) => rootTasks.has(id)))
      .map((node) => node.id),
  );
  const palette = useRef(new Map<string, number>());
  const identities = JSON.stringify(graph.nodes.map((node) => node.id).sort());
  const colors = useMemo(() => {
    palette.current = assignIdentityColors(
      palette.current,
      JSON.parse(identities),
    );
    return palette.current;
  }, [identities]);
  const agentColor = (id: string) =>
    `var(--agent-identity-${colors.get(id) ?? 1})`;
  const edges = [...graph.edges, ...mcps.edges];
  const sizes = Object.fromEntries([
    ...graph.nodes.map((node) => [
      node.id,
      {
        width: roots.has(node.id) ? ROOT_NODE_SIZE : NODE_WIDTH,
        height: roots.has(node.id) ? ROOT_NODE_SIZE : NODE_HEIGHT,
      },
    ]),
    ...mcps.nodes.map((node) => [
      node.id,
      { width: MCP_NODE_WIDTH, height: MCP_NODE_HEIGHT },
    ]),
  ]);
  const topology = JSON.stringify({
    nodes: [...graph.nodes, ...mcps.nodes].map((node) => node.id).sort(),
    sizes,
    edges: edges
      .map(({ id, source, target }) => ({ id, source, target }))
      .sort((a, b) => a.id.localeCompare(b.id)),
  });
  const layout = useMemo(() => layoutRelations(topology), [topology]);
  const names = new Map(
    [...graph.nodes, ...mcps.nodes].map((node) => [node.id, node.name]),
  );
  return (
    <section
      className="observation-relations relation-map"
      aria-label="智能体协作关系"
    >
      <div className="relation-map-workspace">
        <div className="relation-map-graph">
          <div className="relation-map-meta">
            <span>{graph.nodes.length} 个智能体</span>
            <span aria-hidden="true">·</span>
            <span>{mcps.nodes.length} 个 MCP</span>
          </div>
          <div className="relation-map-canvas">
            <RelationshipDiagram
              fit={graph.nodes.length + mcps.nodes.length > 3}
              width={layout.width}
              height={layout.height}
              nodes={[
                ...graph.nodes.map((node) => {
                  const point = layout.nodes.get(node.id)!;
                  const root = roots.has(node.id);
                  return {
                    id: node.id,
                    x: point.x - point.width / 2,
                    y: point.y - point.height / 2,
                    width: point.width,
                    height: point.height,
                    content: (
                      <MapNode
                        name={node.name}
                        kind={root ? "main" : "agent"}
                        brand={
                          root &&
                          ["builtin:assistant", "builtin:builder"].includes(
                            node.id,
                          )
                        }
                        caption={root ? "主智能体" : "协作智能体"}
                        counts={node.activity_counts}
                        selected={selected === node.id}
                        onClick={() => onSelect("node", node.id)}
                        label={`${node.name}，${node.call_count} 个任务，${countsLabel(node.activity_counts)}`}
                        color={agentColor(node.id)}
                      />
                    ),
                  };
                }),
                ...mcps.nodes.map((node) => {
                  const point = layout.nodes.get(node.id)!;
                  return {
                    id: node.id,
                    x: point.x - point.width / 2,
                    y: point.y - point.height / 2,
                    width: point.width,
                    height: point.height,
                    content: (
                      <MapNode
                        name={node.name}
                        kind="mcp"
                        brand={false}
                        caption={`MCP · ${node.tools.length} 个工具`}
                        counts={node.status_counts}
                        selected={selected === node.id}
                        onClick={() => onSelect("node", node.id)}
                        label={`MCP ${node.name}，${node.call_count} 次调用，${countsLabel(node.status_counts)}`}
                        color="var(--entity-mcp)"
                      />
                    ),
                  };
                }),
              ]}
              edges={edges.map((edge) => {
                const point = layout.edges.get(edge.id)!;
                const mcp = mcps.edges.some((item) => item.id === edge.id);
                const identity = mcp
                  ? "var(--entity-mcp)"
                  : agentColor(edge.target);
                const emphasized =
                  selected === edge.id ||
                  selected === edge.source ||
                  selected === edge.target;
                const color = `color-mix(in srgb, ${identity} ${emphasized ? 70 : 28}%, var(--border))`;
                const self = edge.source === edge.target;
                return {
                  id: edge.id,
                  path: curvePath(point.points),
                  x: point.x,
                  y: point.y,
                  selected: selected === edge.id,
                  color,
                  dashed: mcp,
                  arrow: "open" as const,
                  running: mcp
                    ? (edge.status_counts.executing ?? 0) > 0
                    : graph.calls.some(
                        (call) =>
                          edge.task_ids.includes(call.id) &&
                          activityTone(call.activity) === "running",
                      ),
                  label: (
                    <button
                      type="button"
                      className="relation-map-edge-label"
                      aria-expanded={selected === edge.id}
                      onClick={() => onSelect("edge", edge.id)}
                      aria-label={
                        mcp
                          ? `查看 ${names.get(edge.source)} 调用 MCP ${names.get(edge.target)} 的 ${edge.call_count} 次记录`
                          : self
                            ? `查看 ${names.get(edge.source)} 的 ${edge.call_count} 个自身任务`
                            : `查看 ${names.get(edge.source)} 交给 ${names.get(edge.target)} 的 ${edge.call_count} 个任务`
                      }
                    >
                      {self ? "自身任务 · " : ""}
                      {edge.call_count} 次{self ? "" : mcp ? "调用" : "协作"}
                    </button>
                  ),
                };
              })}
            />
          </div>
          <div className="relation-map-legend" aria-label="协作图图例">
            {graph.edges.length > 0 && (
              <span>
                <i />
                任务委派
              </span>
            )}
            {mcps.edges.length > 0 && (
              <span>
                <i className="is-dashed" />
                MCP 调用
              </span>
            )}
            <span className="relation-map-hint">点选节点或连线查看详情</span>
          </div>
        </div>
        {details && (
          <section className="relation-map-inspector" aria-label="关系详情">
            {details}
          </section>
        )}
      </div>
    </section>
  );
}
