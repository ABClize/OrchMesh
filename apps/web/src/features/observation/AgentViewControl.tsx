import { EntityIcon } from "@/components/entity-icon";
import { useState } from "react";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { activityLabel, formatTime, type AgentGraph } from "./model";

/** Agent tabs preserve task identity when the same agent runs more than once. */
export function AgentViewControl({
  graph,
  taskId,
  onSelect,
}: {
  graph: AgentGraph;
  taskId: string;
  onSelect: (id: string) => void;
}) {
  const [choices, setChoices] = useState<Record<string, string>>({});
  const agents = graph.nodes
    .map((node) => ({
      ...node,
      calls: graph.calls
        .filter((call) => node.task_ids.includes(call.id))
        .toSorted(
          (a, b) =>
            a.created_at.localeCompare(b.created_at) ||
            a.id.localeCompare(b.id),
        ),
    }))
    .filter((node) => node.calls.length)
    .toSorted(
      (a, b) =>
        Number(b.calls.some((call) => !call.parent_id)) -
        Number(a.calls.some((call) => !call.parent_id)),
    );
  const selected = agents.find((node) => node.task_ids.includes(taskId));
  const select = (agentId: string, id: string) => {
    setChoices((previous) => ({
      ...previous,
      ...(selected ? { [selected.id]: taskId } : {}),
      [agentId]: id,
    }));
    onSelect(id);
  };
  if (!agents.length) return null;
  return (
    <div className="mb-4 flex min-w-0 flex-col gap-3">
      <div className="overflow-x-auto pb-1">
        <ToggleGroup
          type="single"
          variant="outline"
          size="sm"
          spacing={0}
          aria-label="查看智能体"
          value={selected?.id ?? ""}
          onValueChange={(id) => {
            const agent = agents.find((node) => node.id === id);
            if (!agent) return;
            const chosen =
              agent.calls.find((call) => call.id === choices[id]) ??
              agent.calls.find((call) => !call.parent_id) ??
              agent.calls.at(-1)!;
            select(id, chosen.id);
          }}
        >
          {agents.map((agent) => (
            <ToggleGroupItem
              key={agent.id}
              value={agent.id}
              title={agent.name}
              aria-label={agent.name}
            >
              <EntityIcon kind="agent" size={15} />
              <span className="max-w-48 truncate">{agent.name}</span>
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
      </div>
      {selected && selected.calls.length > 1 && (
        <label className="flex min-w-0 flex-wrap items-center gap-2 text-xs text-muted-foreground">
          调用记录
          <NativeSelect
            size="sm"
            aria-label="智能体调用记录"
            value={taskId}
            onChange={(event) => select(selected.id, event.target.value)}
          >
            {selected.calls.map((call, index) => (
              <NativeSelectOption value={call.id} key={call.id}>
                第 {index + 1} 次 · {formatTime(call.created_at)} ·{" "}
                {activityLabel(call.activity)}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </label>
      )}
    </div>
  );
}
