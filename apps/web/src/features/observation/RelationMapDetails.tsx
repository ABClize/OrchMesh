import { Fragment } from "react";
import { X, ChevronRight } from "lucide-react";
import { EntityIcon } from "@/components/entity-icon";
import {
  activityTone,
  leadingActivity,
  ObservationStatus,
} from "./ObservationStatus";
import {
  countsLabel,
  type AgentGraph,
  type AgentNode,
  type Call,
} from "./model";
import {
  mcpRelations,
  observedMcpCalls,
  type McpNode,
  type McpEdge,
} from "./mcpRelations";
import { RelationTaskContent, RelationMcpContent } from "./RelationContent";
import { mcpRecordMap } from "./relationDetailsModel";
import type { TraceHistory } from "./useTraceHistory";
import { useSelectionPanelFocus } from "./useSelectionPanelFocus";

export function RelationMapDetails({
  graph,
  agent,
  mcp,
  edge,
  calls,
  taskLabel,
  onNode,
  histories,
  onRetry,
  onClose,
}: {
  graph: AgentGraph;
  agent?: AgentNode;
  mcp?: McpNode | McpEdge;
  edge?: AgentGraph["edges"][number];
  calls: Call[];
  taskLabel: (call: Call) => string;
  onNode: (id: string) => void;
  histories?: Record<string, TraceHistory>;
  onRetry?: () => void;
  onClose: () => void;
}) {
  const mcps = mcpRelations(graph);
  const { element, restoreFocus } = useSelectionPanelFocus(
    agent?.id ?? mcp?.id ?? edge!.id,
  );
  const mcpEdge = mcp && "source" in mcp ? mcp : undefined;
  const mcpNode = mcp && "name" in mcp ? mcp : undefined;
  const connection = mcpEdge ?? edge;
  const names = new Map(
    [...graph.nodes, ...mcps.nodes].map((node) => [node.id, node.name]),
  );
  const name =
    agent?.name ??
    mcpNode?.name ??
    `${names.get(connection!.source)} → ${names.get(connection!.target)}`;
  const root =
    agent &&
    graph.calls.some(
      (call) => !call.parent_id && agent.task_ids.includes(call.id),
    );
  const role = agent
    ? root
      ? "主智能体"
      : "协作智能体"
    : mcpEdge
      ? "MCP 调用"
      : mcpNode
        ? "MCP 服务"
        : "任务委派";
  const counts =
    agent?.activity_counts ??
    mcp?.status_counts ??
    calls.reduce<Record<string, number>>((result, call) => {
      result[call.activity] = (result[call.activity] ?? 0) + 1;
      return result;
    }, {});
  const links = agent
    ? [...graph.edges, ...mcps.edges]
        .filter((item) => item.source === agent.id)
        .map((item) => ({ id: item.target, count: item.call_count }))
    : mcpNode
      ? mcps.edges
          .filter((item) => item.target === mcpNode.id)
          .map((item) => ({ id: item.source, count: item.call_count }))
      : connection
        ? [...new Set([connection.source, connection.target])].map((id) => ({
            id,
            count: null,
          }))
        : [];
  const mcpId = mcpNode?.id ?? mcpEdge?.target;
  const records = mcpRecordMap(calls, histories);
  return (
    <div ref={element} tabIndex={-1} className="relation-map-detail-content">
      <button
        type="button"
        className="relation-map-close"
        aria-label="关闭关系详情"
        onClick={() => {
          onClose();
          restoreFocus();
        }}
      >
        <X size={15} aria-hidden="true" />
      </button>
      <div className="relation-map-detail-type" data-mcp={!!mcp}>
        {role}
      </div>
      <h3 className="relation-map-detail-title">
        {mcpNode && <EntityIcon kind="mcp" size={18} />}
        {name}
      </h3>
      <div className="relation-map-detail-status">
        <ObservationStatus activity={leadingActivity(counts)} />
      </div>
      <div className="relation-map-facts">
        <div>
          <strong>
            {mcp?.call_count ??
              agent?.call_count ??
              edge?.call_count ??
              calls.length}
          </strong>
          <span>{mcp ? "次工具调用" : "个任务"}</span>
        </div>
        {mcp && (
          <div>
            <strong>{mcp.tools.length}</strong>
            <span>个工具</span>
          </div>
        )}
      </div>
      {mcp && (
        <section
          className="relation-map-detail-section"
          aria-label="MCP 调用明细"
        >
          <h4>调用记录</h4>
          <div className="relation-map-tools">
            {mcp.tools.map((tool) => {
              const toolCalls = observedMcpCalls(graph).filter(
                (call) =>
                  calls.some((task) => task.id === call.task_id) &&
                  call.mcp_id === mcpId &&
                  call.tool_name === tool.name &&
                  (!mcpEdge || call.agent_node_id === mcpEdge.source),
              );
              return (
                <details key={tool.name} className="relation-map-tool">
                  <summary>
                    <code>
                      {tool.name.split(/(?<=_)/).map((part, index) => (
                        <Fragment key={index}>
                          {part}
                          <wbr />
                        </Fragment>
                      ))}
                    </code>
                    <span>{tool.call_count} 次</span>
                  </summary>
                  <div className="relation-map-tool-body">
                    <p
                      data-tone={activityTone(
                        leadingActivity(tool.status_counts),
                      )}
                    >
                      {countsLabel(tool.status_counts)}
                    </p>
                    {toolCalls.map((call, index) => (
                      <RelationMcpContent
                        key={call.id}
                        call={call}
                        index={index}
                        name={names.get(call.agent_node_id) ?? "智能体"}
                        span={records.get(call.id)}
                        history={histories?.[call.task_id]}
                        pending={
                          histories !== undefined &&
                          (!histories[call.task_id] ||
                            histories[call.task_id].loading)
                        }
                        onRetry={onRetry}
                      />
                    ))}
                  </div>
                </details>
              );
            })}
          </div>
        </section>
      )}
      {links.length > 0 && (
        <section
          className="relation-map-detail-section"
          aria-label={mcpNode ? "调用方" : "连接对象"}
        >
          <h4>{agent ? "协作与工具" : mcpNode ? "调用方" : "连接对象"}</h4>
          {links.map((link, index) => (
            <button
              type="button"
              className="relation-map-link"
              key={`${link.id}:${index}`}
              onClick={() => onNode(link.id)}
            >
              <span>
                <EntityIcon
                  kind={
                    mcps.nodes.some((item) => item.id === link.id)
                      ? "mcp"
                      : "agent"
                  }
                  size={14}
                />
                {names.get(link.id)}
              </span>
              <span>
                {link.count !== null && `${link.count} 次`}
                <ChevronRight size={13} aria-hidden="true" />
              </span>
            </button>
          ))}
        </section>
      )}
      {!mcp && (
        <section className="relation-map-detail-section" aria-label="任务内容">
          <h4>
            任务内容 <span>{calls.length}</span>
          </h4>
          {calls.map((call) => (
            <RelationTaskContent
              key={call.id}
              call={call}
              label={taskLabel(call)}
              history={histories?.[call.id]}
              pending={
                histories !== undefined &&
                (!histories[call.id] || histories[call.id].loading)
              }
              onRetry={onRetry}
              open={calls.length === 1}
            />
          ))}
        </section>
      )}
    </div>
  );
}
