import {
  ArrowUpRight,
  ListChecks,
  Square,
  ChevronDown,
  ChevronRight,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import type { components } from "@/lib/api-schema";
import { platformRequest } from "@/lib/platform";
import { useActivity } from "./useActivity";
import { TaskActions } from "./TaskActions";
import { activityLabel, formatTime, isActive } from "./model";

type Item = components["schemas"]["ActivityItem"];
type Select = (conversationId: string, taskId: string) => void;

// The header owns the polling subscription. The thread reads the same cache
// and never maps a background pause to the foreground's send/stop state.
export function BackgroundQuestions({
  ownerId,
  conversationId,
}: {
  ownerId: string;
  conversationId: string;
}) {
  const { data, isError } = useActivity(ownerId, false);
  const [expanded, setExpanded] = useState<string | null>(null);
  const rows = data?.filter(
    (row) =>
      row.background &&
      row.conversation_id === conversationId &&
      row.pending_actions.length,
  );
  if (!rows?.length) return null;
  return (
    <section
      aria-label="后台待办"
      className="mt-3 max-h-[38dvh] overflow-y-auto rounded-xl border bg-muted/20 p-2"
    >
      <h3 className="px-2 pt-0.5 text-xs font-medium text-muted-foreground">
        {rows.length} 项待处理
      </h3>
      {rows.map((row) => {
        const first = row.pending_actions[0]?.actions[0];
        const label =
          first?.kind === "question"
            ? first.questions[0]?.question
            : first?.kind === "workflow_review"
              ? first.title
              : first?.kind === "approval"
                ? "需要审批"
                : "核实执行结果";
        const key = JSON.stringify([
          row.task_id,
          first?.pause_id,
          first?.call_id,
        ]);
        const open = expanded === key;
        const Icon = open ? ChevronDown : ChevronRight;
        return (
          <div key={key}>
            <button
              type="button"
              aria-expanded={open}
              onClick={() => setExpanded(open ? null : key)}
              className="flex w-full min-w-0 items-center gap-2 rounded-lg px-2 py-2 text-left text-sm hover:bg-muted"
            >
              <span className="max-w-[42%] shrink-0 truncate font-medium">
                {row.work_title || row.prompt}
              </span>
              <span className="min-w-0 flex-1 truncate text-muted-foreground">
                {label}
              </span>
              <Icon className="size-4 shrink-0 text-muted-foreground" />
            </button>
            {open && (
              <TaskActions groups={row.pending_actions} readOnly={isError} />
            )}
          </div>
        );
      })}
    </section>
  );
}

// A compact text preview, with the complete formatted answer in the chat.
function preview(value: string) {
  return value
    .replace(/^\s*(?:>|#{1,6}|[-*])\s+/gm, "")
    .replace(/\*\*|~~|`/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function StopJob({ job }: { job: Item }) {
  const [confirm, setConfirm] = useState(false);
  const query = useQueryClient();
  const stop = useMutation({
    mutationFn: () =>
      platformRequest(
        `/conversations/${encodeURIComponent(job.conversation_id)}/stop`,
        "POST",
        { task_id: job.task_id },
      ),
    onSuccess: () => query.invalidateQueries({ queryKey: ["activity"] }),
  });
  if (stop.isSuccess || job.status === "cancelling") return null;
  if (!confirm)
    return (
      <Button variant="ghost" size="xs" onClick={() => setConfirm(true)}>
        <Square />
        停止任务
      </Button>
    );
  return (
    <div className="w-full space-y-2 rounded-lg bg-muted p-3">
      <p className="text-xs">
        同时停止这项工作的下级任务。其他任务会继续，已执行的操作无法撤销。
      </p>
      {stop.error && (
        <p role="alert" className="text-destructive">
          {stop.error.message}
        </p>
      )}
      <div className="flex justify-end gap-2">
        <Button
          size="xs"
          variant="outline"
          disabled={stop.isPending}
          onClick={() => setConfirm(false)}
        >
          继续执行
        </Button>
        <Button
          size="xs"
          variant="destructive"
          disabled={stop.isPending}
          onClick={() => stop.mutate()}
        >
          确认停止
        </Button>
      </div>
    </div>
  );
}

function Job({
  job,
  onSelect,
  stale,
}: {
  job: Item;
  onSelect: Select;
  stale: boolean;
}) {
  return (
    <article className="min-w-0 space-y-2 border-b py-4 last:border-0">
      <div className="flex items-center gap-2">
        {job.unread_report_id && (
          <span
            aria-label="未读回报"
            className="size-2 shrink-0 rounded-full bg-primary"
          />
        )}
        <span className="min-w-0 truncate font-medium">
          {job.work_title || job.prompt}
        </span>
        <span className="ml-auto shrink-0 text-xs text-muted-foreground">
          {formatTime(job.finished_at ?? job.created_at)}
        </span>
      </div>
      <p className="text-xs text-muted-foreground">{job.name}</p>
      {job.result && (
        <p className="line-clamp-4 text-sm wrap-anywhere text-muted-foreground">
          {preview(job.result)}
        </p>
      )}
      <TaskActions groups={job.pending_actions} readOnly={stale} />
      <div className="flex flex-wrap items-center gap-1 text-xs text-muted-foreground">
        <button
          type="button"
          className="inline-flex min-w-0 max-w-[60%] items-center gap-1 hover:underline"
          onClick={() => onSelect(job.conversation_id, job.task_id)}
        >
          <span className="truncate">{job.title}</span>
          <ArrowUpRight className="size-3 shrink-0" />
        </button>
        <span className="ml-auto">
          {job.pending_actions.length ? "待处理" : activityLabel(job.status)}
        </span>
        {job.background && !stale && isActive(job.status) && (
          <StopJob job={job} />
        )}
      </div>
    </article>
  );
}

export function ActivityMenu({
  ownerId,
  onSelect,
}: {
  ownerId: string;
  onSelect: Select;
}) {
  const [open, setOpen] = useState(false);
  const { data = [], isPending, isError, refetch } = useActivity(ownerId, true);
  const pending = data.filter((item) => item.pending_actions.length);
  const active = data.filter(
    (item) => !item.pending_actions.length && isActive(item.status),
  );
  const finished = data.filter((item) => !isActive(item.status));
  const unread = new Set(
    data.flatMap((item) =>
      item.unread_report_id ? [item.unread_report_id] : [],
    ),
  ).size;
  const groups = [
    ["待处理", pending],
    ["进行中", active],
    ["最近结束", finished],
  ] as const;
  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger asChild>
        <Button variant="ghost" size="sm">
          <ListChecks />
          任务
          <span
            aria-live="polite"
            className="text-xs text-primary empty:hidden"
          >
            {isError
              ? "未同步"
              : pending.length
                ? `${pending.length} 待处理`
                : active.length
                  ? `${active.length} 进行中`
                  : ""}
          </span>
          {!isError && unread > 0 && (
            <span aria-live="polite" className="text-xs text-primary">
              {unread} 未读回报
            </span>
          )}
        </Button>
      </SheetTrigger>
      <SheetContent className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-md">
        <SheetHeader className="border-b pr-12">
          <SheetTitle>任务</SheetTitle>
          <SheetDescription>
            所有对话的待办和后台任务。点击对话标题查看详情。
          </SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-5">
          {isError && (
            <p role="alert" className="mt-4">
              任务更新失败。
              <Button
                size="sm"
                variant="outline"
                onClick={() => void refetch()}
              >
                重试
              </Button>
            </p>
          )}
          {!isError && !data.length && (
            <p className="my-10 text-center text-muted-foreground">
              {isPending ? "正在读取任务…" : "暂无待办和后台任务"}
            </p>
          )}
          {groups.map(
            ([title, items]) =>
              items.length > 0 && (
                <section key={title} className="mt-5">
                  <h3 className="text-xs font-medium text-primary">
                    {title} · {items.length}
                  </h3>
                  {items.map((job) => (
                    <Job
                      key={job.task_id}
                      job={job}
                      stale={isError}
                      onSelect={(cid, tid) => {
                        setOpen(false);
                        onSelect(cid, tid);
                      }}
                    />
                  ))}
                </section>
              ),
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}

/** Reading the task list or loading a hidden tab must not consume a report. */
export function ReportReadMarker({
  ownerId,
  reportId,
}: {
  ownerId: string;
  reportId: string;
}) {
  const { data, dataUpdatedAt } = useActivity(ownerId, false);
  const unread = data?.some((item) => item.unread_report_id === reportId);
  const ref = useRef<HTMLSpanElement>(null);
  const client = useQueryClient();
  useEffect(() => {
    if (!unread || !ref.current || typeof IntersectionObserver === "undefined")
      return;
    let showing = false;
    let sent = false;
    let timer: number | undefined;
    const check = () => {
      window.clearTimeout(timer);
      if (!showing || sent || document.hidden) return;
      timer = window.setTimeout(() => {
        sent = true;
        void platformRequest(
          `/tasks/${encodeURIComponent(reportId)}/report-read`,
          "POST",
        )
          .then(() =>
            client.invalidateQueries({ queryKey: ["activity", ownerId] }),
          )
          .catch(() => {
            sent = false;
          });
      }, 350);
    };
    const observer = new IntersectionObserver(([entry]) => {
      showing = !!entry?.isIntersecting;
      check();
    });
    observer.observe(ref.current);
    document.addEventListener("visibilitychange", check);
    return () => {
      observer.disconnect();
      document.removeEventListener("visibilitychange", check);
      window.clearTimeout(timer);
    };
  }, [client, reportId, ownerId, unread, dataUpdatedAt]);
  return unread ? (
    <span
      ref={ref}
      className="size-2 shrink-0 rounded-full bg-primary"
      aria-label="未读回报"
    />
  ) : null;
}
