import { useState } from "react";
import { Button } from "@/components/ui/button";
import { useConversationDetailsContext } from "./ConversationDetailsContext";
import { ChartScopeControl } from "./ChartScopeControl";
import { ChartTaskDetails } from "./ChartTaskDetails";
import { CollaborationTrace } from "./CollaborationTrace";
import { AgentRelations } from "./AgentRelations";
import { SessionRecordDetail } from "./SessionRecordDetail";
import { nativeRecordId, requestLabel, requestPreview } from "./detailsModel";
import { scopeGraph, type Call } from "./model";
import type { CollaborationSpan } from "./fullTraceModel";

export function ConversationGantt({
  conversationId,
}: {
  conversationId: string;
}) {
  const details = useConversationDetailsContext(conversationId);
  const { graph, latestRoot, call, metadata, chartScopes } = details;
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
    if (target.root_id !== latestRoot?.id || span.kind === "model")
      setSelectedId(span.id);
    else {
      setSelectedId(null);
      if (span.record)
        details.jumpToRecord(
          target.id,
          nativeRecordId(target, span.record.events[0].seq),
        );
      else details.chooseTask(target.id);
    }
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
              selectedId={selectedId ?? call?.id}
              onSelect={select}
              renderSelection={(span, history) => {
                const target = scoped.calls.find(
                  (item) => item.id === span.taskId,
                );
                if (
                  !target ||
                  (target.root_id === latestRoot?.id && span.kind !== "model")
                )
                  return null;
                return (
                  <ChartTaskDetails
                    call={target}
                    label={requestLabel(root, metadata)}
                    recordId={span.id}
                    historical={target.root_id !== latestRoot?.id}
                    onClose={() => setSelectedId(null)}
                  >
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
  const [taskId, setTaskId] = useState<string | null>(null);
  const scoped =
    chartScopes.relations === "conversation"
      ? graph.data
      : scopeGraph(graph.data, latestRoot?.id ?? null);
  const associated =
    selection?.kind === "node"
      ? scoped.nodes.find((node) => node.id === selection.id)
      : scoped.edges.find((edge) => edge.id === selection?.id);
  const associatedCalls = details.roots.flatMap((root) =>
    scoped.calls.filter(
      (item) =>
        item.root_id === root.id && associated?.task_ids.includes(item.id),
    ),
  );
  const selectedTask = associatedCalls.find((item) => item.id === taskId);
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
          setTaskId(null);
        }}
      />
      <AgentRelations
        graph={scoped}
        selected={selection?.id ?? null}
        onSelect={(kind, id) => {
          setSelection(selection?.id === id ? null : { kind, id });
          setTaskId(null);
        }}
      />
      {associated && (
        <section className="session-related-tasks" aria-label="关联任务">
          {associatedCalls.map((item) => (
            <Button
              key={item.id}
              variant="outline"
              className="w-full min-w-0 justify-start"
              onClick={() => {
                if (item.root_id === latestRoot?.id)
                  details.chooseTask(item.id, true);
                else setTaskId(item.id);
              }}
            >
              <span className="truncate">
                {requestLabel(rootFor(item), metadata)} · {item.name} ·{" "}
                {requestPreview(item)}
              </span>
            </Button>
          ))}
        </section>
      )}
      {selectedTask && (
        <ChartTaskDetails
          call={selectedTask}
          label={requestLabel(rootFor(selectedTask), metadata)}
          onClose={() => setTaskId(null)}
        />
      )}
    </section>
  );
}
