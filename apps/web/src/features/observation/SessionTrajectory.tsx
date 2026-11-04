import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ChevronRight } from "lucide-react";
import {
  EntityIcon,
  ToolIcon,
  type EntityKind,
} from "@/components/entity-icon";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";
import { Item } from "@/components/ui/item";
import { Badge } from "@/components/ui/badge";
import {
  Trace,
  TraceLine,
  TraceIcon,
  TraceTitle,
  TraceCollapsible,
  TraceCollapsibleTrigger,
  TraceCollapsibleContent,
} from "@/components/ui/trace";
import { buildForest, revealPath } from "@/components/agent-tree/forest";
import { recordSummary, type SessionRecord } from "./sessionTraceModel";
import { SessionMessage } from "./SessionMessage";
import {
  recordCaption,
  recordElementId,
  recordStatusTone,
  visibleSessionRecords,
} from "./trajectoryPresentation";

export function SessionTrajectory({
  records,
  selectedId,
  hasMore,
  live,
  onSelect,
  renderDetail,
  navigationVersion = 0,
}: {
  records: SessionRecord[];
  selectedId: string | null;
  hasMore: boolean;
  live: boolean;
  onSelect: (item: SessionRecord | null) => void;
  renderDetail?: (item: SessionRecord) => ReactNode;
  navigationVersion?: number;
}) {
  const visible = useMemo(
    () => visibleSessionRecords(records, selectedId),
    [records, selectedId],
  );
  const forest = useMemo(() => buildForest(visible), [visible]);
  const [overrides, setOverrides] = useState<Record<string, boolean>>({});
  const collapsed = new Set<string>();
  const lastTurn = visible.filter((item) => item.kind === "turn").at(-1)?.id;
  for (const item of visible) {
    const defaultOpen =
      item.kind === "step" || item.state !== "complete" || item.id === lastTurn;
    if (!(overrides[item.id] ?? defaultOpen)) collapsed.add(item.id);
  }
  const folded = revealPath(visible, collapsed, selectedId);
  const focused = useRef("");
  useEffect(() => {
    if (!selectedId) return;
    const navigation = `${selectedId}:${navigationVersion}`;
    if (focused.current === navigation) return;
    const element = document.getElementById(recordElementId(selectedId));
    if (!element) return;
    focused.current = navigation;
    element?.scrollIntoView?.({ block: "nearest" });
    element?.focus({ preventScroll: true });
  }, [selectedId, navigationVersion, visible]);

  const rows = (items: SessionRecord[]): ReactNode => (
    <Trace>
      {items.map((item) => {
        const children = forest.children.get(item.id) ?? [];
        const structural = item.kind === "turn" || item.kind === "step";
        const message = item.events.some((event) =>
          ["assistant/message", "user/message"].includes(event.type),
        );
        const selected = selectedId === item.id;
        const name = item.name;
        const caption = recordCaption(item, hasMore, live);
        const preview = recordSummary(item);
        const kind: EntityKind =
          item.kind === "tool"
            ? "tool"
            : item.kind === "turn"
              ? "turn"
              : item.kind === "step"
                ? "step"
                : "event";
        const line = (
          <TraceLine
            className="flex-1"
            status={
              item.state === "error"
                ? "error"
                : item.state === "open" && live
                  ? "running"
                  : undefined
            }
          >
            <TraceIcon>
              {item.kind === "tool" ? (
                <ToolIcon name={item.name} />
              ) : (
                <EntityIcon kind={kind} />
              )}
            </TraceIcon>
            <TraceTitle>{name}</TraceTitle>
            {caption && (
              <Badge variant={recordStatusTone(item, live)}>{caption}</Badge>
            )}
          </TraceLine>
        );
        if (structural)
          return children.length ? (
            <TraceCollapsible
              key={item.id}
              open={!folded.has(item.id)}
              onOpenChange={(open) => {
                setOverrides((previous) => ({ ...previous, [item.id]: open }));
                if (
                  !open &&
                  (selected ||
                    forest
                      .descendants(item.id)
                      .some((child) => child.id === selectedId))
                )
                  onSelect(null);
              }}
              className={`session-execution-group session-execution-${item.kind}`}
            >
              {item.kind === "turn" ? (
                <Card size="sm" className="session-turn-card">
                  <CardHeader>
                    <CardTitle>
                      <TraceCollapsibleTrigger
                        id={recordElementId(item.id)}
                        aria-label={`展开或收起${name}`}
                        aria-current={selected ? "true" : undefined}
                        data-selected={selected}
                      >
                        {line}
                      </TraceCollapsibleTrigger>
                    </CardTitle>
                  </CardHeader>
                  <TraceCollapsibleContent variant="plain">
                    <CardContent className="session-turn-content">
                      {rows(children)}
                    </CardContent>
                  </TraceCollapsibleContent>
                </Card>
              ) : (
                <>
                  <TraceCollapsibleTrigger
                    id={recordElementId(item.id)}
                    aria-label={`展开或收起${name}`}
                    aria-current={selected ? "true" : undefined}
                    data-selected={selected}
                  >
                    {line}
                  </TraceCollapsibleTrigger>
                  <TraceCollapsibleContent
                    variant="plain"
                    className="session-step-content"
                  >
                    {rows(children)}
                  </TraceCollapsibleContent>
                </>
              )}
            </TraceCollapsible>
          ) : (
            <div
              key={item.id}
              id={recordElementId(item.id)}
              className="session-execution-heading"
              data-selected={selected}
              tabIndex={-1}
            >
              {line}
            </div>
          );
        if (message)
          return (
            <SessionMessage
              key={item.id}
              item={item}
              selected={selected}
              navigationVersion={navigationVersion}
            />
          );
        if (item.kind !== "tool")
          return (
            <div
              key={item.id}
              id={recordElementId(item.id)}
              className="session-execution-notice"
              data-selected={selected}
              tabIndex={-1}
            >
              {line}
            </div>
          );
        return (
          <Item
            key={item.id}
            variant="outline"
            size="xs"
            className="session-tool p-0"
            data-selected={selected}
          >
            <button
              id={recordElementId(item.id)}
              type="button"
              className="session-record-row session-record-leaf"
              aria-label={`查看记录：${name}`}
              aria-expanded={selected}
              aria-controls={`detail-${recordElementId(item.id)}`}
              aria-current={selected ? "true" : undefined}
              onClick={() => onSelect(selected ? null : item)}
            >
              <span className="session-tool-heading">
                {line}
                <ChevronRight
                  aria-hidden="true"
                  className={selected ? "size-4 rotate-90" : "size-4"}
                />
              </span>
              {!selected && preview.trim() && (
                <span className="session-record-preview">{preview}</span>
              )}
            </button>
            {selected && renderDetail && (
              <div
                id={`detail-${recordElementId(item.id)}`}
                className="session-tool-detail"
              >
                {renderDetail(item)}
              </div>
            )}
          </Item>
        );
      })}
    </Trace>
  );
  return rows(forest.roots);
}
