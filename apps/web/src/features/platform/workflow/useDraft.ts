import { useCallback, useEffect, useRef, useState } from "react";
import { platformRequest } from "@/lib/platform";
import { route, type Draft, type Listing } from "./documents";
import type { WorkflowGraph } from "./types";

// The server owns revision numbers. A queued write always uses the last
// acknowledgement, never a revision captured while another save was in flight.
export function useDraft(initial: Draft) {
  const [document, setDocument] = useState(initial);
  const committed = useRef(initial);
  const [edits, setEdits] = useState<{
    past: WorkflowGraph[];
    now: WorkflowGraph;
    future: WorkflowGraph[];
  }>({ past: [], now: initial.graph, future: [] });
  const [error, warn] = useState("");
  const [saving, setSaving] = useState(false);
  const { past, now: graph, future } = edits;
  const dirty = document.graph !== graph;
  const queue = useRef<Promise<void>>(Promise.resolve());
  const apply = useCallback((doc: Listing, snapshot: WorkflowGraph) => {
    const next = { ...doc, graph: snapshot };
    committed.current = next;
    setDocument(next);
    warn("");
    return next;
  }, []);
  const save = useCallback(
    (snapshot: WorkflowGraph, reset = false) => {
      const job = queue.current.then(async () => {
        const record = committed.current;
        if (record.graph === snapshot && !reset) return record;
        setSaving(true);
        try {
          const reply = await platformRequest<Draft>(route(record.id), "PUT", {
            revision: record.revision,
            graph: snapshot,
            reset,
          });
          return apply(reply, snapshot);
        } catch (e) {
          warn(e instanceof Error ? e.message : "保存失败，请重试。");
          throw e;
        } finally {
          setSaving(false);
        }
      });
      queue.current = job.then(
        () => {},
        () => {},
      );
      return job;
    },
    [apply],
  );
  useEffect(() => {
    if (!dirty || error) return;
    const timer = setTimeout(() => void save(graph).catch(() => {}), 750);
    return () => clearTimeout(timer);
  }, [save, dirty, error, graph]);
  useEffect(() => {
    if (!dirty) return;
    function prevent(e: BeforeUnloadEvent) {
      e.preventDefault();
      e.returnValue = true;
    }
    window.addEventListener("beforeunload", prevent);
    return () => window.removeEventListener("beforeunload", prevent);
  }, [dirty]);
  const change = useCallback((next: WorkflowGraph) => {
    setEdits((e) =>
      next === e.now
        ? e
        : { past: [...e.past.slice(-59), e.now], now: next, future: [] },
    );
  }, []);
  const undo = useCallback(
    () =>
      setEdits((e) =>
        e.past.length
          ? {
              past: e.past.slice(0, -1),
              now: e.past.at(-1)!,
              future: [e.now, ...e.future],
            }
          : e,
      ),
    [],
  );
  const redo = useCallback(
    () =>
      setEdits((e) =>
        e.future.length
          ? {
              past: [...e.past, e.now],
              now: e.future[0],
              future: e.future.slice(1),
            }
          : e,
      ),
    [],
  );
  return {
    document,
    graph,
    save,
    apply,
    change,
    dirty,
    saving,
    error,
    undo,
    redo,
    hasUndo: !!past.length,
    hasRedo: !!future.length,
  };
}
