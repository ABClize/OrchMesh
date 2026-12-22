import { useId, useState } from "react";
import {
  ArrowDownRight,
  ChevronDown,
  ListTree,
  CornerDownRight,
} from "lucide-react";
import { buildForest } from "@/components/agent-tree/forest";
import { Button } from "@/components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { activityLabel, isActive, type Call } from "./model";
import { requestPreview } from "./detailsModel";
import { ObservationStatus } from "./ObservationStatus";
import type { SessionRecord } from "./sessionTraceModel";
import { recordCaption, visibleSessionRecords } from "./trajectoryPresentation";

function Timestamp({ time }: { time: number | null }) {
  if (time === null || !Number.isFinite(time)) return <span>时间未知</span>;
  const date = new Date(time);
  return (
    <time
      dateTime={date.toISOString()}
      title={date.toLocaleString("zh-CN")}
      className="shrink-0 text-muted-foreground tabular-nums"
    >
      {date.toLocaleTimeString("zh-CN", { hour12: false })}
    </time>
  );
}

function taskRows(calls: Call[]) {
  const { roots, children } = buildForest(
    calls
      .toSorted((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at))
      .map((call) => ({ ...call, parentId: call.parent_id })),
  );
  const rows: { call: Call; depth: number }[] = [];
  function visit(call: Call, depth: number) {
    rows.push({ call, depth });
    for (const child of children.get(call.id) ?? []) visit(child, depth + 1);
  }
  for (const root of roots) visit(root, 0);
  return rows;
}

type Props = {
  call: Call;
  calls: Call[];
  records: SessionRecord[];
  hasMore: boolean;
  onSelectTask: (id: string) => void;
  onJump: (id: string) => void;
};

// An interrupted turn spans its children. Place its closing event after them.
function milestoneSeq(item: SessionRecord) {
  return item.kind === "turn" ? item.events.at(-1)!.seq : item.events[0].seq;
}

function Milestones({
  call,
  records,
  hasMore,
  onJump,
}: Pick<Props, "call" | "records" | "hasMore" | "onJump">) {
  const [limit, setLimit] = useState(6);
  const live = isActive(call.status);
  const milestones = visibleSessionRecords(records)
    .filter(
      (item) =>
        item.taskId === call.id &&
        (item.kind === "tool" ||
          item.name === "assistant/message" ||
          item.state === "error" ||
          item.state === "incomplete"),
    )
    .sort((a, b) => milestoneSeq(a) - milestoneSeq(b));
  const start = Math.max(0, milestones.length - limit);
  return (
    <div className="grid min-w-0 gap-1">
      <h4 className="truncate px-2 text-xs font-medium">
        当前任务 · {call.name}
      </h4>
      <ol className="task-milestones min-w-0" aria-label="当前任务时间线">
        <li>
          <Timestamp time={Date.parse(call.created_at)} />
          创建任务
        </li>
        {start > 0 && (
          <li>
            <Button
              variant="link"
              size="xs"
              onClick={() => setLimit(limit + 12)}
            >
              查看更早的 {Math.min(start, 12)} 条记录
            </Button>
          </li>
        )}
        {milestones.slice(start).map((item) => {
          const caption = recordCaption(item, hasMore, live);
          const label =
            item.name === "assistant/message"
              ? "模型回复"
              : item.kind === "turn"
                ? "回合结束"
                : item.name;
          const time = item.kind === "turn" ? item.end : item.start;
          return (
            <li key={item.id} data-error={item.state === "error"}>
              <Button
                variant="ghost"
                size="sm"
                className="w-full min-w-0 justify-start px-2 text-xs font-normal"
                onClick={() => onJump(item.id)}
              >
                <Timestamp time={time} />
                <span className="truncate" title={label}>
                  {label}
                </span>
                {caption && <span className="ml-auto shrink-0">{caption}</span>}
                <ArrowDownRight
                  data-icon="inline-end"
                  className="text-muted-foreground"
                />
              </Button>
            </li>
          );
        })}
        {hasMore && <li>仅显示已加载的记录，可在下方加载更多</li>}
        {!live && call.finished_at && (
          <li>
            <Timestamp time={Date.parse(call.finished_at)} />
            任务
            {activityLabel(call.status)}
          </li>
        )}
      </ol>
    </div>
  );
}

export function TaskTimeline({
  call,
  calls,
  records,
  hasMore,
  onSelectTask,
  onJump,
}: Props) {
  const progressId = useId();
  const completed = calls.filter((item) => item.status === "succeeded").length;
  const attention = [
    "waiting_review",
    "waiting_approval",
    "waiting_user",
    "failed",
    "expired",
  ]
    .map((activity) =>
      calls.find((item) => item.id !== call.id && item.activity === activity),
    )
    .find(Boolean);
  return (
    <Collapsible className="grid min-w-0 gap-2 border-b pb-2">
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-2">
        <CollapsibleTrigger asChild>
          <Button
            variant="ghost"
            size="sm"
            className="group px-2"
            aria-label="任务时间线"
            aria-describedby={progressId}
          >
            <ListTree data-icon="inline-start" />
            任务时间线
            <span
              id={progressId}
              className="text-xs font-normal text-muted-foreground tabular-nums"
            >
              已完成 {completed} / {calls.length}
            </span>
            <ChevronDown
              data-icon="inline-end"
              className="group-aria-expanded:rotate-180"
            />
          </Button>
        </CollapsibleTrigger>
        {attention && (
          <Button
            variant="ghost"
            size="xs"
            className="min-w-0 max-w-full text-muted-foreground"
            onClick={() => onSelectTask(attention.id)}
          >
            <span className="truncate">
              {attention.name} · {activityLabel(attention.activity)}
            </span>
            <CornerDownRight data-icon="inline-end" />
          </Button>
        )}
      </div>
      <CollapsibleContent className="grid min-w-0 gap-3">
        {calls.length > 1 && (
          <ol aria-label="本次请求的任务" className="grid min-w-0 gap-0.5">
            {taskRows(calls).map(({ call: item, depth }) => (
              <li
                key={item.id}
                className="min-w-0"
                style={{ paddingInlineStart: Math.min(depth, 4) * 10 }}
              >
                <Button
                  variant={item.id === call.id ? "selected" : "ghost"}
                  size="sm"
                  aria-current={item.id === call.id ? "true" : undefined}
                  className="w-full min-w-0 justify-start px-2"
                  onClick={() => onSelectTask(item.id)}
                >
                  {depth > 0 && (
                    <CornerDownRight
                      data-icon="inline-start"
                      className="text-muted-foreground"
                    />
                  )}
                  <span className="truncate" title={item.prompt}>
                    {item.name}{" "}
                    <span className="text-xs font-normal text-muted-foreground">
                      {requestPreview(item)}
                    </span>
                  </span>
                  <span className="ml-auto shrink-0">
                    <ObservationStatus activity={item.activity} />
                  </span>
                </Button>
              </li>
            ))}
          </ol>
        )}
        <Milestones
          key={call.id}
          call={call}
          records={records}
          hasMore={hasMore}
          onJump={onJump}
        />
      </CollapsibleContent>
    </Collapsible>
  );
}
