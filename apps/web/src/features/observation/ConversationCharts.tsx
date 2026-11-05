import { useState } from "react";
import { useConversationDetailsContext } from "./ConversationDetailsContext";
import { ChartScopeControl } from "./ChartScopeControl";
import { ChartTaskDetails } from "./ChartTaskDetails";
import { CollaborationTrace } from "./CollaborationTrace";
import { AgentRelations } from "./AgentRelations";
import { SessionRecordDetail } from "./SessionRecordDetail";
import { durationLabel } from "@/components/trace-waterfall/TraceWaterfall";
import { requestLabel, requestPreview } from "./detailsModel";
import { scopeGraph, type Call } from "./model";
import type { CollaborationSpan } from "./fullTraceModel";
import { mcpRelations } from "./mcpRelations";
import { RelationMapDetails } from "./RelationMapDetails";
import { useTraceHistory } from "./useTraceHistory";

export function ConversationGantt({
  conversationId,
}: {
  conversationId: string;
}) {
  const details = useConversationDetailsContext(conversationId);
  const { graph, latestRoot, metadata, chartScopes } = details;
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const roots =
    chartScopes.waterfall === "conversation"
      ? details.roots
      : latestRoot
        ? [latestRoot]
        : [];
  const select = (span: CollaborationSpan) => {
    const target = graph.data.calls.find((item) => item.id === span.taskId);
    if (!target) return;
    setSelectedId(span.id);
  };
  return (
    <section className="flex min-w-0 flex-col gap-4" aria-label="会话甘特图">
      <ChartScopeControl
        label="甘特图范围"
        value={chartScopes.waterfall}
        onChange={(scope) => {
          details.changeChartScope("waterfall", scope);
          setSelectedId(null);
        }}
      />
      {roots.map((root) => {
        const scoped = scopeGraph(graph.data, root.id);
        return (
          <section
            key={root.id}
            className="flex min-w-0 flex-col gap-2"
            aria-label={`${requestLabel(root, metadata)} 甘特图`}
          >
            {chartScopes.waterfall === "conversation" && (
              <div>
                <h3 className="text-sm font-medium">
                  {requestLabel(root, metadata)}
                </h3>
                <p
                  className="truncate text-xs text-muted-foreground"
                  title={root.prompt}
                >
                  {requestPreview(root)}
                </p>
              </div>
            )}
            <CollaborationTrace
              calls={scoped.calls}
              live={graph.connection === "live"}
              selectedId={selectedId}
              onSelect={select}
              renderSelection={(span, history) => {
                const target = scoped.calls.find(
                  (item) => item.id === span.taskId,
                );
                if (!target) return null;
                return (
                  <ChartTaskDetails
                    call={target}
                    label={requestLabel(root, metadata)}
                    recordId={span.id}
                    historical={target.root_id !== latestRoot?.id}
                    onClose={() => setSelectedId(null)}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h4 className="text-sm font-medium">{span.name}</h4>
                      {span.kind !== "model" && (
                        <span className="text-xs text-muted-foreground">
                          {span.kind === "input" && span.start !== null
                            ? `记录时间 ${new Date(span.start).toLocaleTimeString()}`
                            : span.start !== null &&
                                span.end !== null &&
                                span.end >= span.start
                              ? `用时 ${durationLabel(span.end - span.start)}`
                              : "时间未完整记录"}
                        </span>
                      )}
                    </div>
                    {span.description && span.kind !== "model" && (
                      <p className="text-xs text-muted-foreground">
                        {span.description}
                      </p>
                    )}
                    {span.record && (
                      <SessionRecordDetail
                        item={span.record}
                        hasMore={!history?.settled}
                        availableTaskIds={
                          new Set(scoped.calls.map((item) => item.id))
                        }
                        onSelectTask={(id) => setSelectedId(id)}
                      />
                    )}
                  </ChartTaskDetails>
                );
              }}
            />
          </section>
        );
      })}
    </section>
  );
}

export function ConversationRelations({
  conversationId,
}: {
  conversationId: string;
}) {
  const details = useConversationDetailsContext(conversationId);
  const { graph, latestRoot, metadata, chartScopes } = details;
  const [selection, setSelection] = useState<{
    kind: "node" | "edge";
    id: string;
  } | null>(null);
  const scoped =
    chartScopes.relations === "conversation"
      ? graph.data
      : scopeGraph(graph.data, latestRoot?.id ?? null);
  const mcps = mcpRelations(scoped);
  const mcpSelection =
    selection?.kind === "node"
      ? mcps.nodes.find((node) => node.id === selection.id)
      : mcps.edges.find((edge) => edge.id === selection?.id);
  const associated =
    mcpSelection ??
    (selection?.kind === "node"
      ? scoped.nodes.find((node) => node.id === selection.id)
      : scoped.edges.find((edge) => edge.id === selection?.id));
  const associatedCalls = details.roots.flatMap((root) =>
    scoped.calls.filter(
      (item) =>
        item.root_id === root.id && associated?.task_ids.includes(item.id),
    ),
  );
  const { histories, retry } = useTraceHistory(
    associatedCalls,
    new Set(associatedCalls.map((call) => call.id)),
  );
  const rootFor = (item: Call) =>
    details.roots.find((root) => root.id === item.root_id) ?? item;
  return (
    <section className="flex min-w-0 flex-col gap-4" aria-label="会话协作关系">
      <ChartScopeControl
        label="协作关系范围"
        value={chartScopes.relations}
        onChange={(scope) => {
          details.changeChartScope("relations", scope);
          setSelection(null);
        }}
      />
      <AgentRelations
        graph={scoped}
        selected={selection?.id ?? null}
        onSelect={(kind, id) => {
          setSelection(selection?.id === id ? null : { kind, id });
        }}
        details={
          associated && (
            <RelationMapDetails
              graph={scoped}
              agent={
                selection?.kind === "node"
                  ? scoped.nodes.find((node) => node.id === selection.id)
                  : undefined
              }
              mcp={mcpSelection}
              edge={
                selection?.kind === "edge"
                  ? scoped.edges.find((edge) => edge.id === selection.id)
                  : undefined
              }
              calls={associatedCalls}
              histories={histories}
              onRetry={retry}
              taskLabel={(item) => requestLabel(rootFor(item), metadata)}
              onNode={(id) => {
                setSelection({ kind: "node", id });
              }}
              onClose={() => {
                setSelection(null);
              }}
            />
          )
        }
      />
    </section>
  );
}
