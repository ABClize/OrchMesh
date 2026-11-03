import { RelationshipDiagram } from "@/components/relationship-diagram/RelationshipDiagram";
import { useMemo, type CSSProperties, type ReactNode } from "react";
import {
  layoutRelations,
  curvePath,
  NODE_WIDTH,
  NODE_HEIGHT,
} from "./graphLayout";
import { Check, CircleAlert, CircleDot, GitBranch, Pause } from "lucide-react";
import { Button } from "@/components/ui/button-clean";
import type { AgentGraph, AgentNode } from "./model";
import { countsLabel } from "./model";
import {
  AgentIdentity,
  ObservationStatus,
  leadingActivity,
  activityTone,
} from "./ObservationStatus";

function agentColor(id: string) {
  let hash = 0;
  for (const character of id)
    hash = (hash * 31 + character.codePointAt(0)!) >>> 0;
  return `var(--chart-${(hash % 5) + 1})`;
}

function AgentSummary({
  agent,
  root,
  selected,
  onClick,
  color,
}: {
  agent: AgentNode;
  root: boolean;
  selected: boolean;
  onClick: () => void;
  color: string;
}) {
  const style: CSSProperties & { "--agent-color": string } = {
    "--agent-color": color,
  };
  return (
    <button
      type="button"
      className="observation-agent-summary"
      style={style}
      aria-expanded={selected}
      data-running={Object.entries(agent.activity_counts).some(
        ([activity, count]) =>
          count > 0 && activityTone(activity) === "running",
      )}
      onClick={onClick}
      aria-label={`${agent.name}，${agent.call_count} 个任务，${countsLabel(agent.activity_counts)}`}
    >
      <AgentIdentity name={agent.name} root={root} />
      <span className="min-w-0 flex-1">
        <span className="observation-agent-name">{agent.name}</span>
        <span className="observation-agent-caption">
          {root ? "主智能体" : "协作智能体"} · {agent.call_count} 个任务
          {Object.values(agent.activity_counts).filter((count) => count > 0)
            .length > 1 && (
            <span className="block">{countsLabel(agent.activity_counts)}</span>
          )}
        </span>
      </span>
      <ObservationStatus activity={leadingActivity(agent.activity_counts)} />
    </button>
  );
}

// A fixed, document-sized diagram. No viewport, pan, zoom or editing state.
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
  const topology = JSON.stringify({
    nodes: graph.nodes.map((node) => node.id).sort(),
    edges: graph.edges
      .map(({ id, source, target }) => ({ id, source, target }))
      .sort((a, b) => a.id.localeCompare(b.id)),
  });
  const layout = useMemo(() => layoutRelations(topology), [topology]);
  const roots = new Set(
    graph.calls.filter((call) => !call.parent_id).map((call) => call.id),
  );
  return (
    <section className="observation-relations" aria-label="智能体协作关系">
      <div className="observation-relations-intro">
        <GitBranch size={16} aria-hidden="true" />
        <span>协作关系</span>
      </div>
      <div className="observation-relation-legend" aria-label="协作图图例">
        <p>箭头指向接收任务的智能体，连线与接收方同色。</p>
        <ul aria-label="智能体颜色">
          {graph.nodes.map((agent) => (
            <li key={agent.id}>
              <span
                className="observation-identity-dot"
                style={{ backgroundColor: agentColor(agent.id) }}
                aria-hidden="true"
              />
              {agent.name}
            </li>
          ))}
        </ul>
        <div
          className="observation-relation-status-legend"
          aria-label="状态颜色"
        >
          <span data-tone="running">
            <CircleDot aria-hidden="true" />
            执行中
          </span>
          <span data-tone="waiting">
            <Pause aria-hidden="true" />
            等待
          </span>
          <span data-tone="failed">
            <CircleAlert aria-hidden="true" />
            失败
          </span>
          <span data-tone="completed">
            <Check aria-hidden="true" />
            完成
          </span>
        </div>
      </div>
      <RelationshipDiagram
        width={layout.width}
        height={layout.height}
        nodes={graph.nodes.map((node) => {
          const point = layout.nodes.get(node.id)!;
          return {
            id: node.id,
            x: point.x - NODE_WIDTH / 2,
            y: point.y - NODE_HEIGHT / 2,
            width: NODE_WIDTH,
            height: NODE_HEIGHT,
            content: (
              <AgentSummary
                agent={node}
                color={agentColor(node.id)}
                root={node.task_ids.some((id) => roots.has(id))}
                selected={selected === node.id}
                onClick={() => onSelect("node", node.id)}
              />
            ),
          };
        })}
        edges={graph.edges.map((edge) => {
          const point = layout.edges.get(edge.id)!;
          const source = graph.nodes.find(
            (node) => node.id === edge.source,
          )?.name;
          const target = graph.nodes.find(
            (node) => node.id === edge.target,
          )?.name;
          return {
            id: edge.id,
            path: curvePath(point.points),
            x: point.x,
            y: point.y,
            selected: selected === edge.id,
            color: agentColor(edge.target),
            running: graph.calls.some(
              (call) =>
                edge.task_ids.includes(call.id) &&
                activityTone(call.activity) === "running",
            ),
            label: (
              <Button
                variant="secondary"
                size="sm"
                style={{ color: agentColor(edge.target) }}
                aria-expanded={selected === edge.id}
                onClick={() => onSelect("edge", edge.id)}
                aria-label={
                  edge.source === edge.target
                    ? `查看 ${source} 的 ${edge.call_count} 个自身任务`
                    : `查看 ${source} 交给 ${target} 的 ${edge.call_count} 个任务`
                }
              >{`${edge.source === edge.target ? "自身任务 · " : ""}${edge.call_count} 次${edge.source === edge.target ? "" : "协作"}`}</Button>
            ),
          };
        })}
      />
      {details}
    </section>
  );
}
