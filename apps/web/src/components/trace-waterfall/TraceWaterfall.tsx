import { useEffect, useMemo, useState, type ReactNode } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import {
  EntityIcon,
  ToolIcon,
  toolEntityKind,
  type EntityKind,
} from "@/components/entity-icon";
import { Button } from "@/components/ui/button";
import { AnimatedDisclosure } from "@/components/relationship-diagram/AnimatedDisclosure";
import { AnimatedValue } from "@/components/relationship-diagram/AnimatedValue";
import { buildForest } from "@/components/agent-tree/forest";
import "./trace-waterfall.css";
export type TraceSpan = {
  id: string;
  parentId: string | null;
  name: string;
  kind: string;
  start: number | null;
  end: number | null;
  firstTokenTime?: number | null;
  description?: string;
  label?: string;
  running?: boolean;
  expandable?: boolean;
  depth?: number;
  state: "open" | "complete" | "error" | "incomplete";
};
const categoryLabels = {
  agent: "智能体",
  task: "任务",
  structure: "轮次 / 步骤",
  model: "模型",
  input: "Input",
  lifecycle: "平台处理",
  tool: "工具",
  delegation: "委派",
  skill: "技能",
  knowledge: "知识",
  memory: "记忆",
  other: "其他记录",
} as const;
type TraceCategory = keyof typeof categoryLabels;
const categoryIcons: Record<TraceCategory, EntityKind> = {
  agent: "agent",
  task: "task",
  structure: "turn",
  model: "model",
  input: "message",
  lifecycle: "event",
  tool: "tool",
  delegation: "delegation",
  skill: "skill",
  knowledge: "knowledge",
  memory: "memory",
  other: "event",
};
const activityLabels = {
  running: "执行中",
  waiting: "等待中",
  error: "失败",
  incomplete: "记录不完整",
} as const;

function traceSource<T extends TraceSpan>(
  span: T,
): { name: string; kind: string; events?: unknown } {
  const record = "record" in span ? span.record : null;
  return typeof record === "object" &&
    record !== null &&
    "name" in record &&
    typeof record.name === "string" &&
    "kind" in record &&
    typeof record.kind === "string"
    ? {
        name: record.name,
        kind: record.kind,
        ...("events" in record ? { events: record.events } : {}),
      }
    : span;
}

/** Classification uses source identities, including adapters' unrenamed records. */
export function traceCategory<T extends TraceSpan>(span: T): TraceCategory {
  // A platform interval can link to an input while keeping its own category.
  if (span.kind === "lifecycle") return "lifecycle";
  const source = traceSource(span);
  if (source.kind === "agent") return "agent";
  if (source.kind === "task") return "task";
  if (source.kind === "model") return "model";
  if (source.kind === "input") return "input";
  if (source.kind === "lifecycle") return "lifecycle";
  if (source.kind === "tool") {
    const kind = toolEntityKind(source.name);
    if (
      kind === "skill" ||
      kind === "knowledge" ||
      kind === "memory" ||
      kind === "agent" ||
      kind === "delegation"
    )
      return kind;
    return "tool";
  }
  if (source.kind === "turn" || source.kind === "step") return "structure";
  if (
    "events" in source &&
    Array.isArray(source.events) &&
    source.events.some((event: unknown) => {
      if (
        typeof event !== "object" ||
        event === null ||
        !("type" in event) ||
        typeof event.type !== "string"
      )
        return false;
      return (
        event.type.startsWith("assistant/") ||
        event.type === "llm/retry" ||
        event.type === "llm/retry-started"
      );
    })
  )
    return "model";
  return "other";
}

function traceActivity(span: TraceSpan, live: boolean, running: boolean) {
  if (span.state === "error") return "error";
  if (span.state === "open" && live)
    return (span.running ?? running) ? "running" : "waiting";
  if (span.state === "open" || span.state === "incomplete") return "incomplete";
  return "complete";
}
export const durationLabel = (
  ms: number,
  format: "compact" | "human" = "compact",
) => {
  if (format === "human") {
    const seconds = Math.floor(ms / 1000);
    if (seconds === 0) return "不到1秒";
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    const rest = seconds % 60;
    return [
      hours ? `${hours}小时` : "",
      minutes ? `${minutes}分钟` : "",
      rest ? `${rest}秒` : "",
    ].join("");
  }
  return ms < 1000
    ? `${Math.round(ms)} ms`
    : ms < 60000
      ? `${(ms / 1000).toFixed(1)} s`
      : `${(ms / 60000).toFixed(1)} min`;
};
/** A data-only timeline: callers own event pairing, connection state and detail content. */
export function TraceWaterfall<T extends TraceSpan>({
  spans,
  live,
  running,
  renderDetail,
  statusLabel,
  expandedIds,
  onToggle,
  onSelectSpan,
  selectedId,
  title = "执行记录",
  axisLabel = "轮次 / 步骤 / 工具",
  summary,
  labelForSpan,
}: {
  spans: T[];
  live: boolean;
  statusLabel?: string;
  running: boolean;
  renderDetail?: (span: T) => ReactNode;
  expandedIds?: ReadonlySet<string>;
  onToggle?: (id: string) => void;
  onSelectSpan?: (span: T) => void;
  selectedId?: string | null;
  title?: string;
  axisLabel?: string;
  summary?: ReactNode;
  labelForSpan?: (span: T) => string;
}) {
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const forest = useMemo(() => buildForest(spans), [spans]);
  const recorded = spans.filter((span) => span.kind !== "notice");
  const open = recorded.some((s) => s.state === "open");
  useEffect(() => {
    if (!live || !open) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [live, open]);
  const times = recorded.flatMap((s) =>
    [s.start, s.end].filter((t): t is number => t !== null),
  );
  const start = times.length ? Math.min(...times) : 0;
  const recordedEnd = times.length ? Math.max(...times) : start;
  const end = live && open ? Math.max(now, recordedEnd) : recordedEnd;
  const range = Math.max(1, end - start);
  const selection = selectedId === undefined ? selected : selectedId;
  const detail = spans.find((s) => s.id === selection);
  const categories = new Set(recorded.map(traceCategory));
  const activities = new Set<string>(
    recorded.map((s) => traceActivity(s, live, running)),
  );
  const choose = (span: T) => {
    if (span.expandable && onToggle) {
      onToggle(span.id);
      return;
    }
    if (onSelectSpan) onSelectSpan(span);
    else setSelected(selected === span.id ? null : span.id);
  };
  const rows = (items: T[], depth = 0): ReactNode =>
    items.map((span) => {
      const name = labelForSpan?.(span) ?? span.name;
      if (span.kind === "notice")
        return (
          <div
            key={span.id}
            className="trace-notice"
            style={{ paddingLeft: 8 + (span.depth ?? depth) * 16 }}
          >
            <span role={span.state === "error" ? "alert" : "status"}>
              {name}
            </span>
            {onSelectSpan &&
              (span.state === "error" || span.state === "incomplete") && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => onSelectSpan(span)}
                >
                  重试
                </Button>
              )}
          </div>
        );
      const children = forest.children.get(span.id) ?? [];
      const expanded = expandedIds
        ? expandedIds.has(span.id)
        : !collapsed.has(span.id);
      const expands = !!span.expandable && !!onToggle;
      const ongoing = span.state === "open" && live;
      const category = traceCategory(span);
      const activity = traceActivity(span, live, running);
      const marker =
        span.kind === "input" || (span.kind === "model" && span.end === null);
      const finish = span.end ?? (ongoing && !marker ? end : span.start);
      const valid =
        span.start !== null && finish !== null && finish >= span.start;
      const label = marker
        ? span.start === null
          ? "时间未记录"
          : "事件"
        : !valid
          ? "时间未知"
          : span.end === null && !ongoing
            ? "缺少结束时间"
            : durationLabel(finish! - span.start!);
      const state =
        span.label ??
        (ongoing
          ? (span.running ?? running)
            ? "执行中"
            : "等待中"
          : span.state === "open" || span.state === "incomplete"
            ? "缺少结束时间"
            : span.state === "error"
              ? "错误"
              : "已记录");
      const firstToken = span.firstTokenTime;
      const split =
        valid &&
        firstToken != null &&
        span.start !== null &&
        finish !== null &&
        firstToken >= span.start &&
        firstToken <= finish;
      return (
        <div key={span.id}>
          <div
            className="trace-row"
            data-selected={selection === span.id}
            data-kind={span.kind}
            data-category={category}
            data-state={span.state}
            data-activity={activity}
            data-running={activity === "running"}
            onClick={(event) => {
              event.currentTarget
                .querySelector<HTMLButtonElement>("button[data-trace-select]")
                ?.focus({ preventScroll: true });
              choose(span);
            }}
          >
            <div
              className="trace-name"
              style={{ paddingLeft: 8 + (span.depth ?? depth) * 16 }}
            >
              {children.length || span.expandable ? (
                <Button
                  variant="plain"
                  size="icon-xs"
                  aria-label={`${expanded ? "折叠" : "展开"}${name}`}
                  aria-expanded={expanded}
                  onClick={(event) => {
                    event.stopPropagation();
                    if (onToggle) {
                      onToggle(span.id);
                      return;
                    }
                    setCollapsed((old) => {
                      const next = new Set(old);
                      if (next.has(span.id)) next.delete(span.id);
                      else next.add(span.id);
                      return next;
                    });
                  }}
                >
                  {expanded ? <ChevronDown /> : <ChevronRight />}
                </Button>
              ) : (
                <span className="trace-indent" />
              )}
              <Button
                variant="plain"
                className="min-w-0 justify-start"
                data-trace-select=""
                aria-label={
                  expands
                    ? `${expanded ? "收起" : "展开"}执行记录：${name}`
                    : `查看记录：${name}`
                }
                aria-pressed={expands ? undefined : selection === span.id}
                aria-expanded={expands ? expanded : undefined}
              >
                {span.kind === "tool" ? (
                  <ToolIcon
                    name={traceSource(span).name}
                    className="trace-kind-icon"
                  />
                ) : (
                  <EntityIcon
                    kind={
                      span.kind === "step" ? "step" : categoryIcons[category]
                    }
                    className="trace-kind-icon"
                  />
                )}
                <span className="truncate">{name}</span>
              </Button>
            </div>
            <button
              className="trace-track"
              title={`${name} · ${state} · ${label}${span.start === null ? "" : `\n${new Date(span.start).toLocaleTimeString()}${span.end === null ? "" : ` — ${new Date(span.end).toLocaleTimeString()}`}`}${split && finish! > span.start! ? `\nTTFT（等待首个 token）：${durationLabel(firstToken! - span.start!)}\ndecoding（生成内容）：${durationLabel(finish! - firstToken!)}` : ""}${span.description ? `\n${span.description}` : ""}`}
              aria-label={`${name} · ${state} · ${label}`}
              aria-expanded={expands ? expanded : undefined}
            >
              {valid && (
                <span
                  className="trace-bar"
                  data-marker={marker}
                  style={{
                    left: `${(100 * (span.start! - start)) / range}%`,
                    width: `${(100 * (finish! - span.start!)) / range}%`,
                  }}
                >
                  {split && finish! > span.start! && (
                    <span
                      className="trace-ttft"
                      aria-label={`TTFT ${durationLabel(firstToken! - span.start!)}`}
                      style={{
                        width: `${(100 * (firstToken! - span.start!)) / (finish! - span.start!)}%`,
                      }}
                    />
                  )}
                </span>
              )}
              <span className="trace-duration">
                <span className="trace-status">
                  <span className="trace-status-indicator" aria-hidden="true" />
                  <AnimatedValue value={state}>{state}</AnimatedValue>
                </span>{" "}
                · {label}
              </span>
            </button>
          </div>
          {!!children.length && (
            <AnimatedDisclosure open={expanded}>
              {rows(children, depth + 1)}
            </AnimatedDisclosure>
          )}
        </div>
      );
    });
  return (
    <section className="trace-waterfall" aria-label={title}>
      <div className="trace-summary">
        <strong>{title}</strong>
        {summary ?? (
          <>
            <span>
              {recorded.filter((s) => s.kind === "tool").length} 次工具调用
            </span>
            <span>
              {recorded.filter((s) => s.state === "error").length} 错误
            </span>
          </>
        )}
        <span>记录时长 {durationLabel(end - start)}</span>
        {statusLabel ? (
          <AnimatedValue value={statusLabel}>{statusLabel}</AnimatedValue>
        ) : (
          live && open && <span>{running ? "实时执行" : "等待中"}</span>
        )}
      </div>
      {!!spans.length && (
        <div className="trace-legend" aria-label="甘特图图例">
          <ul aria-label="记录类型">
            {[...categories].map((category) => (
              <li key={category} data-category={category}>
                <span className="trace-kind-swatch" aria-hidden="true" />
                {categoryLabels[category]}
              </li>
            ))}
          </ul>
          <ul aria-label="记录状态">
            {Object.entries(activityLabels)
              .filter(([activity]) => activities.has(activity))
              .map(([activity, label]) => (
                <li key={activity} data-activity={activity}>
                  <span className="trace-status-indicator" aria-hidden="true" />
                  {label}
                </li>
              ))}
          </ul>
        </div>
      )}
      <div className="trace-scroll">
        <div className="trace-grid">
          <div className="trace-axis">
            <span>{axisLabel}</span>
            <div>
              {[0, 0.25, 0.5, 0.75, 1].map((t) => (
                <span key={t}>{durationLabel(range * t)}</span>
              ))}
            </div>
          </div>
          {rows(forest.roots)}
        </div>
      </div>
      <AnimatedDisclosure open={!!detail && !!renderDetail}>
        {detail && (
          <div className="trace-detail">
            <div className="flex items-center justify-between">
              <strong>{labelForSpan?.(detail) ?? detail.name}</strong>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setSelected(null)}
              >
                关闭记录详情
              </Button>
            </div>
            {renderDetail?.(detail)}
          </div>
        )}
      </AnimatedDisclosure>
      <p className="trace-note">
        创建任务包含任务创建至第一条输入写入会话的时间。Model
        斜纹段：等待首个输出（TTFT）；实色段：后续输出。后续 Input
        表示追加输入的时间点，各行耗时不相加。
      </p>
    </section>
  );
}
