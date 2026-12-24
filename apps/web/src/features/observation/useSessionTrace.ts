import { useEffect, useRef, useState } from "react";
import { platformRequest } from "@/lib/platform";
import {
  nextTaskBoundary,
  previousBoundary,
  type NativeEvent,
  type SessionHistory,
} from "./sessionTraceModel";

type Window = {
  data: SessionHistory;
  cursor: number;
  start: number | null;
  end: number;
  observedEnd: number;
  priorBoundary: number;
  context: NativeEvent[];
  contextCursor: number;
  contextMore: boolean;
  contextLoaded: boolean;
  contextError?: string;
};
type Feed = {
  taskId: string | null;
  data: SessionHistory | null;
  loading: boolean;
  error?: string;
  hasMore: boolean;
  context: NativeEvent[];
  contextLoading: boolean;
  contextMore: boolean;
  contextLoaded: boolean;
  contextError?: string;
};
const empty = (taskId: string | null): Feed => ({
  taskId,
  data: null,
  loading: false,
  hasMore: false,
  context: [],
  contextLoading: false,
  contextMore: false,
  contextLoaded: false,
});
const merge = (before: NativeEvent[], after: NativeEvent[]) =>
  [
    ...new Map(
      [...before, ...after].map((event) => [event.seq, event]),
    ).values(),
  ].sort((a, b) => a.seq - b.seq);

export async function readSessionPage(
  taskId: string,
  signal: AbortSignal,
  after = -1,
  limit = 100,
) {
  const page = await platformRequest<SessionHistory>(
    `/tasks/${encodeURIComponent(taskId)}/session-history?after=${after}&limit=${limit}`,
    "GET",
    undefined,
    signal,
  );
  if (page.has_more && page.next_after <= after)
    throw new Error("暂时无法继续加载，请重试。");
  return page;
}

/** Read the selected native window first; older context is explicitly requested. */
export function useSessionTrace(
  taskId: string | null,
  enabled: boolean,
  live: boolean,
  targetSeq?: number,
  firstPage?: SessionHistory,
) {
  const [feed, setFeed] = useState<Feed>(() => empty(taskId));
  const [attempt, setAttempt] = useState(0);
  const cache = useRef(new Map<string, Window>());
  const actions = useRef<{ more?: () => void; context?: () => void }>({});
  const target = useRef(targetSeq);
  useEffect(() => {
    target.current = targetSeq;
    if (
      targetSeq !== undefined &&
      feed.taskId === taskId &&
      feed.data &&
      !feed.data.events.some((event) => event.seq === targetSeq) &&
      !feed.context.some((event) => event.seq === targetSeq) &&
      feed.hasMore &&
      !feed.loading &&
      !feed.error
    )
      actions.current.more?.();
  }, [targetSeq, taskId, feed]);
  useEffect(() => {
    if (!enabled || !taskId) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let current = cache.current.get(taskId);
    let busy = false;
    let contextBusy = false;
    const request = (after: number) =>
      readSessionPage(taskId, controller.signal, after, 200);
    const publish = (changes: Partial<Feed> = {}) => {
      if (controller.signal.aborted) return;
      if (current) cache.current.set(taskId, current);
      setFeed({
        ...empty(taskId),
        data: current?.data ?? null,
        hasMore: current?.data.has_more ?? false,
        context: current?.context ?? [],
        contextMore: current?.contextMore ?? false,
        contextLoaded: current?.contextLoaded ?? false,
        contextError: current?.contextError,
        ...changes,
      });
    };
    const accept = (page: SessionHistory) => {
      if (!current) return;
      const selected = page.tasks.find((task) => task.id === taskId);
      const start = page.legacy ? 0 : (selected?.start_seq ?? null);
      if (current.start !== start) {
        if (current.contextLoaded && Number.isFinite(current.priorBoundary))
          current.contextCursor = Math.min(
            current.contextCursor,
            current.priorBoundary - 1,
          );
        current.start = start;
        current.cursor = (start ?? 0) - 1;
        current.observedEnd = Infinity;
        current.data.events = [];
      }
      current.priorBoundary = page.legacy
        ? 0
        : selected
          ? previousBoundary(page.tasks, selected)
          : Infinity;
      current.context = current.context.filter(
        (event) => event.seq < current!.priorBoundary,
      );
      if (current.contextLoaded)
        current.contextMore = current.contextCursor < current.priorBoundary - 1;
      current.end = page.legacy
        ? Infinity
        : selected
          ? Math.min(
              nextTaskBoundary(page.tasks, selected),
              current.observedEnd,
            )
          : 0;
      const laterOwner = page.events.find(
        (event) =>
          start !== null &&
          start !== undefined &&
          event.seq >= start &&
          event.ownership === "task" &&
          event.task_id !== taskId,
      );
      if (laterOwner) {
        current.observedEnd = Math.min(current.observedEnd, laterOwner.seq);
        current.end = Math.min(current.end, current.observedEnd);
      }
      const events = page.events.filter(
        (event) =>
          start !== null &&
          start !== undefined &&
          event.seq >= start &&
          event.seq < current!.end &&
          (event.task_id === taskId ||
            event.ownership === "maintenance" ||
            event.ownership === "unmapped"),
      );
      current.cursor = Math.max(current.cursor, page.next_after);
      current.data = {
        ...page,
        events: merge(current.data.events, events).filter(
          (event) => event.seq < current!.end,
        ),
        has_more: page.has_more && current.cursor < current.end - 1,
      };
    };
    const load = async (initial = false) => {
      if (busy || controller.signal.aborted) return;
      busy = true;
      clearTimeout(timer);
      publish({ loading: true });
      try {
        if (initial) {
          // Only seed a new window. A cached window needs fresh task boundaries.
          const meta =
            firstPage && !current
              ? firstPage
              : await readSessionPage(taskId, controller.signal);
          if (controller.signal.aborted) return;
          const task = meta.tasks.find((item) => item.id === taskId);
          if (!task) {
            current = {
              data: { ...meta, events: [], has_more: false },
              cursor: meta.next_after,
              start: null,
              end: 0,
              observedEnd: Infinity,
              priorBoundary: Infinity,
              context: [],
              contextCursor: -1,
              contextMore: meta.has_more,
              contextLoaded: false,
            };
            publish();
            return;
          }
          const start = meta.legacy ? 0 : task.start_seq;
          const same = current?.data.session_id === meta.session_id;
          const changed = same && current!.start !== start;
          const priorBoundary = meta.legacy
            ? 0
            : previousBoundary(meta.tasks, task);
          const contextCursor = same
            ? changed && Number.isFinite(current!.priorBoundary)
              ? Math.min(current!.contextCursor, current!.priorBoundary - 1)
              : current!.contextCursor
            : -1;
          current = {
            data: {
              ...meta,
              events: same && !changed ? current!.data.events : [],
            },
            cursor:
              same && !changed
                ? Math.max(current!.cursor, (start ?? 0) - 1)
                : (start ?? 0) - 1,
            start,
            end: meta.legacy ? Infinity : nextTaskBoundary(meta.tasks, task),
            observedEnd: same && !changed ? current!.observedEnd : Infinity,
            priorBoundary,
            context: same
              ? current!.context.filter((event) => event.seq < priorBoundary)
              : [],
            contextCursor,
            contextMore:
              same && current!.contextLoaded
                ? contextCursor < priorBoundary - 1
                : true,
            contextLoaded: same ? current!.contextLoaded : false,
            contextError: same ? current!.contextError : undefined,
          };
          if (start === null) {
            current.data.has_more = false;
            publish();
            return;
          }
          if (!same && start <= meta.next_after) accept(meta);
          else accept(await request(current.cursor));
        } else if (current) {
          const page = await request(current.cursor);
          const selected = page.tasks.find((item) => item.id === taskId);
          const start = page.legacy ? 0 : selected?.start_seq;
          accept(page);
          if (start !== null && start !== undefined && start > page.next_after)
            accept(await request(start - 1));
        }
        for (
          let page = 0;
          current?.data.has_more &&
          target.current !== undefined &&
          target.current > current.cursor &&
          page < 10;
          page++
        ) {
          publish({ loading: true });
          accept(await request(current.cursor));
          if (controller.signal.aborted) return;
        }
        if (controller.signal.aborted) return;
        publish();
      } catch (cause) {
        if (!controller.signal.aborted)
          publish({ error: (cause as Error).message });
      } finally {
        busy = false;
        if (!controller.signal.aborted && live && !current?.data.has_more)
          timer = setTimeout(() => void load(), 1500);
      }
    };
    const context = async () => {
      if (contextBusy || !current || controller.signal.aborted) return;
      contextBusy = true;
      current.contextError = undefined;
      publish({ contextLoading: true });
      try {
        const page = await request(current.contextCursor);
        if (controller.signal.aborted) return;
        current.context = merge(
          current.context,
          page.events.filter((event) => event.seq < current!.priorBoundary),
        );
        current.contextCursor = Math.max(
          current.contextCursor,
          page.next_after,
        );
        current.contextMore =
          page.has_more && current.contextCursor < current.priorBoundary - 1;
        current.contextLoaded = true;
        publish();
      } catch (cause) {
        if (!controller.signal.aborted) {
          current.contextError = (cause as Error).message;
          publish();
        }
      } finally {
        contextBusy = false;
      }
    };
    actions.current = {
      more: () => void load(),
      context: () => void context(),
    };
    void load(true);
    return () => {
      controller.abort();
      clearTimeout(timer);
      actions.current = {};
    };
  }, [taskId, enabled, live, attempt, firstPage]);
  const selectedFeed = feed.taskId === taskId ? feed : empty(taskId);
  return {
    ...selectedFeed,
    loading:
      enabled &&
      !!taskId &&
      (selectedFeed.loading || (!selectedFeed.data && !selectedFeed.error)),
    loadMore: () => actions.current.more?.(),
    loadContext: () => actions.current.context?.(),
    retry: () => setAttempt((value) => value + 1),
  };
}
