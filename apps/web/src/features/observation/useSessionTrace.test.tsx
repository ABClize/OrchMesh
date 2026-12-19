// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { useLayoutEffect } from "react";
import { afterEach, expect, test, vi } from "vitest";
import { platformRequest } from "@/lib/platform";
import type {
  NativeEvent,
  SessionHistory,
  SessionTask,
} from "./sessionTraceModel";
import { useSessionTrace } from "./useSessionTrace";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));

afterEach(() => {
  cleanup();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.resetAllMocks();
});

function task(
  id: string,
  ordinal: number,
  start: number | null,
  end: number | null,
  status = "succeeded",
): SessionTask {
  return {
    id,
    ordinal,
    prompt: `Request ${ordinal}`,
    management_hidden: false,
    status,
    start_seq: start,
    end_seq: end,
    parent_id: null,
    root_id: id,
    created_at: `2026-01-01T00:00:0${ordinal}+00:00`,
    finished_at:
      status === "running" || status === "accepted"
        ? null
        : "2026-01-01T00:01:00+00:00",
  };
}

function event(
  seq: number,
  taskId: string | null = "selected",
  ownership: NativeEvent["ownership"] = "task",
): NativeEvent {
  return {
    seq,
    time: 1000 + seq,
    type: "assistant/message",
    data: {
      turn: 1,
      step: 1,
      message: {
        role: "assistant",
        content: [{ type: "text", text: `Native event ${seq}` }],
      },
    },
    task_id: taskId,
    ownership,
  };
}

function page(
  tasks: SessionTask[],
  events: NativeEvent[],
  after: number,
  more = false,
  legacy = false,
  sessionId = "native-session",
): SessionHistory {
  return {
    session_id: sessionId,
    legacy,
    conversation_id: "conversation",
    tasks,
    events,
    next_after: after,
    has_more: more,
    available: true,
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}

const requests = () =>
  vi.mocked(platformRequest).mock.calls.map(([path]) => path);

test("jumping to a later event stops pagination after a failed read", async () => {
  const tasks = [task("selected", 1, 0, null)];
  vi.mocked(platformRequest)
    .mockResolvedValueOnce(page(tasks, [event(0)], 0, true))
    .mockRejectedValueOnce(new Error("later page unavailable"))
    .mockImplementation(() => new Promise(() => {}));
  const hook = renderHook(() => useSessionTrace("selected", true, false, 100));
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
  expect(platformRequest).toHaveBeenCalledTimes(2);
  expect(hook.result.current.error).toBe("later page unavailable");
  expect(hook.result.current.data?.events.map((item) => item.seq)).toEqual([0]);
  vi.mocked(platformRequest).mockResolvedValue(page(tasks, [event(100)], 100));
  act(() => hook.result.current.retry());
  await waitFor(() =>
    expect(
      hook.result.current.data?.events.some((item) => item.seq === 100),
    ).toBe(true),
  );
  expect(hook.result.current.error).toBeUndefined();
});

test("the first committed frame is loading before the request effect runs", () => {
  vi.mocked(platformRequest).mockImplementation(() => new Promise(() => {}));
  const commits: boolean[] = [];
  renderHook(() => {
    const history = useSessionTrace("selected", true, false);
    useLayoutEffect(() => {
      commits.push(history.loading);
    }, [history.loading]);
  });
  expect(commits[0]).toBe(true);
});

test("context failure stays scoped through polling and lifecycle refresh until explicit retry", async () => {
  const tasks = [task("previous", 1, 0, 1), task("selected", 2, 2, 3)];
  vi.mocked(platformRequest)
    .mockResolvedValueOnce(page(tasks, [event(2)], 3))
    .mockRejectedValueOnce(new Error("context unavailable"))
    .mockResolvedValue(page(tasks, [event(2)], 3));
  const hook = renderHook(
    ({ live }) => useSessionTrace("selected", true, live),
    {
      initialProps: { live: false },
    },
  );
  await waitFor(() => expect(hook.result.current.data?.events).toHaveLength(1));
  await act(async () => hook.result.current.loadContext());
  expect(hook.result.current.contextError).toBe("context unavailable");
  expect(hook.result.current.error).toBeUndefined();
  await act(async () => hook.result.current.loadMore());
  expect(hook.result.current.contextError).toBe("context unavailable");
  hook.rerender({ live: true });
  await waitFor(() => expect(platformRequest).toHaveBeenCalledTimes(5));
  expect(hook.result.current.contextError).toBe("context unavailable");
  expect(hook.result.current.data?.events).toHaveLength(1);
  vi.mocked(platformRequest).mockResolvedValueOnce(
    page(tasks, [event(0, "previous")], 3),
  );
  await act(async () => hook.result.current.loadContext());
  expect(hook.result.current.contextError).toBeUndefined();
  expect(hook.result.current.context.map((item) => item.seq)).toEqual([0]);
});

test("legacy Task with no saved range reads its whole physical Session", async () => {
  const tasks = [task("legacy", 1, null, null)];
  vi.mocked(platformRequest).mockResolvedValueOnce(
    page(
      tasks,
      [event(0, "legacy"), event(1, "legacy")],
      1,
      false,
      true,
      "legacy",
    ),
  );
  const hook = renderHook(() => useSessionTrace("legacy", true, false));
  await waitFor(() => expect(hook.result.current.loading).toBe(false));
  await waitFor(() =>
    expect(hook.result.current.data?.events.map((item) => item.seq)).toEqual([
      0, 1,
    ]),
  );
  expect(hook.result.current.hasMore).toBe(false);
  expect(platformRequest).toHaveBeenCalledTimes(1);
});

test("selection exactly beyond metadata page jumps to its range and excludes a later Task", async () => {
  const tasks = [
    task("prior", 1, 0, 100),
    task("selected", 2, 100, 150),
    task("future", 3, 200, null, "running"),
  ];
  vi.mocked(platformRequest)
    .mockResolvedValueOnce(
      page(tasks, [event(0, "prior"), event(99, "prior")], 99, true),
    )
    .mockResolvedValueOnce(
      page(
        tasks,
        [
          event(100),
          event(149),
          event(150, null, "maintenance"),
          event(199, null, "maintenance"),
          event(200, "future"),
        ],
        299,
        true,
      ),
    );
  const hook = renderHook(() => useSessionTrace("selected", true, false));
  await waitFor(() =>
    expect(hook.result.current.data?.events.map((item) => item.seq)).toEqual([
      100, 149, 150, 199,
    ]),
  );
  expect(requests()[1]).toContain("after=99");
  expect(hook.result.current.hasMore).toBe(false);
  expect(hook.result.current.context).toEqual([]);
  expect(
    hook.result.current.data?.events.some((item) => item.task_id === "future"),
  ).toBe(false);
});

test("a queued request that receives its range fetches that window during live polling", async () => {
  vi.useFakeTimers();
  const pending = [
    task("prior", 1, 0, 100),
    task("selected", 2, null, null, "accepted"),
  ];
  const running = [pending[0], task("selected", 2, 100, null, "running")];
  vi.mocked(platformRequest)
    .mockResolvedValueOnce(
      page(pending, [event(0, "prior"), event(99, "prior")], 99),
    )
    .mockResolvedValueOnce(
      page(running, [event(0, "prior"), event(99, "prior")], 99),
    )
    .mockResolvedValueOnce(page(running, [event(100), event(101)], 101));
  const hook = renderHook(() => useSessionTrace("selected", true, true));
  await act(async () => {});
  expect(hook.result.current.data?.tasks[1].start_seq).toBeNull();
  expect(hook.result.current.data?.events).toEqual([]);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1500);
  });
  expect(hook.result.current.data?.tasks[1].start_seq).toBe(100);
  expect(hook.result.current.data?.events.map((item) => item.seq)).toEqual([
    100, 101,
  ]);
  expect(requests()[2]).toContain("after=99");
});

test("empty private pages advance the physical cursor before loading more visible records", async () => {
  const tasks = [task("prior", 1, 0, 200), task("selected", 2, 200, 500)];
  vi.mocked(platformRequest)
    .mockResolvedValueOnce(
      page(tasks, [event(0, "prior"), event(99, "prior")], 99, true),
    )
    .mockResolvedValueOnce(page(tasks, [], 399, true))
    .mockResolvedValueOnce(page(tasks, [event(400), event(499)], 499));
  const hook = renderHook(() => useSessionTrace("selected", true, false));
  await waitFor(() => expect(hook.result.current.hasMore).toBe(true));
  expect(hook.result.current.data?.events).toEqual([]);
  act(() => hook.result.current.loadMore());
  await waitFor(() =>
    expect(hook.result.current.data?.events.map((item) => item.seq)).toEqual([
      400, 499,
    ]),
  );
  expect(requests()[1]).toContain("after=199");
  expect(requests()[2]).toContain("after=399");
  expect(hook.result.current.hasMore).toBe(false);
});

test("new Task metadata closes the selected window without appending the future request", async () => {
  vi.useFakeTimers();
  const running = [
    task("prior", 1, 0, 100),
    task("selected", 2, 100, null, "running"),
  ];
  const finished = [
    running[0],
    task("selected", 2, 100, 125),
    task("future", 3, 130, null, "running"),
  ];
  vi.mocked(platformRequest)
    .mockResolvedValueOnce(
      page(running, [event(0, "prior"), event(99, "prior")], 99, true),
    )
    .mockResolvedValueOnce(page(running, [event(100), event(120)], 120))
    .mockResolvedValueOnce(
      page(
        finished,
        [
          event(125, null, "maintenance"),
          event(129, null, "maintenance"),
          event(130, "future"),
          event(150, "future"),
        ],
        150,
      ),
    );
  const hook = renderHook(() => useSessionTrace("selected", true, true));
  await act(async () => {});
  expect(hook.result.current.data?.events.map((item) => item.seq)).toEqual([
    100, 120,
  ]);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1500);
  });
  expect(hook.result.current.data?.tasks[2].id).toBe("future");
  expect(hook.result.current.data?.events.map((item) => item.seq)).toEqual([
    100, 120, 125, 129,
  ]);
  expect(hook.result.current.hasMore).toBe(false);
});

test("earlier context cursor is reconsidered when a queued Task acquires a later start", async () => {
  vi.useFakeTimers();
  const pending = [
    task("prior", 1, 0, 100),
    task("selected", 2, null, null, "accepted"),
  ];
  const running = [pending[0], task("selected", 2, 200, null, "running")];
  const prefix = [
    event(0, "prior"),
    event(99, "prior"),
    event(150, null, "maintenance"),
  ];
  vi.mocked(platformRequest)
    .mockResolvedValueOnce(
      page(pending, [event(0, "prior"), event(99, "prior")], 99, true),
    )
    .mockResolvedValueOnce(page(pending, prefix, 199))
    .mockResolvedValueOnce(page(running, prefix, 199, true))
    .mockResolvedValueOnce(page(running, [event(200), event(201)], 201))
    .mockResolvedValueOnce(
      page(
        running,
        [
          event(100, null, "maintenance"),
          event(150, null, "maintenance"),
          event(199, null, "maintenance"),
          event(200),
          event(201),
        ],
        201,
      ),
    );
  const hook = renderHook(() => useSessionTrace("selected", true, true));
  await act(async () => {});
  await act(async () => {
    hook.result.current.loadContext();
  });
  expect(hook.result.current.context.map((item) => item.seq)).toEqual([0, 99]);
  expect(hook.result.current.contextMore).toBe(false);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1500);
  });
  expect(hook.result.current.data?.events.map((item) => item.seq)).toEqual([
    200, 201,
  ]);
  expect(hook.result.current.context.map((item) => item.seq)).toEqual([0, 99]);
  expect(hook.result.current.contextMore).toBe(true);
  await act(async () => {
    hook.result.current.loadContext();
  });
  expect(requests()[4]).toContain("after=99");
  expect(hook.result.current.context.map((item) => item.seq)).toEqual([
    0, 99, 100, 150, 199,
  ]);
  expect(hook.result.current.data?.events.map((item) => item.seq)).toEqual([
    200, 201,
  ]);
});

test("an explicit event target loads bounded pages until that record is available", async () => {
  const tasks = [
    task("selected", 1, 0, 400),
    task("future", 2, 400, null, "running"),
  ];
  vi.mocked(platformRequest)
    .mockResolvedValueOnce(page(tasks, [event(0), event(99)], 99, true))
    .mockResolvedValueOnce(page(tasks, [event(100), event(299)], 299, true))
    .mockResolvedValueOnce(
      page(
        tasks,
        [event(300), event(350), event(399), event(400, "future")],
        400,
      ),
    );
  const hook = renderHook(() => useSessionTrace("selected", true, false, 350));
  await waitFor(() =>
    expect(
      hook.result.current.data?.events.some((item) => item.seq === 350),
    ).toBe(true),
  );
  expect(requests()[1]).toContain("after=99");
  expect(requests()[2]).toContain("after=299");
  expect(
    hook.result.current.data?.events.some((item) => item.seq === 400),
  ).toBe(false);
  expect(hook.result.current.loading).toBe(false);
});

test("a late response from an abandoned Task cannot replace the current selection", async () => {
  const late = deferred<SessionHistory>();
  const first = [task("first", 1, 0, 2)];
  const second = [task("second", 1, 0, 2)];
  vi.mocked(platformRequest)
    .mockReturnValueOnce(late.promise)
    .mockResolvedValueOnce(
      page(
        second,
        [event(0, "second"), event(1, "second")],
        1,
        false,
        false,
        "second-session",
      ),
    );
  const hook = renderHook(({ id }) => useSessionTrace(id, true, false), {
    initialProps: { id: "first" },
  });
  const signal = vi.mocked(platformRequest).mock.calls[0][3];
  hook.rerender({ id: "second" });
  await waitFor(() =>
    expect(hook.result.current.data?.session_id).toBe("second-session"),
  );
  await act(async () =>
    late.resolve(page(first, [event(0, "first"), event(1, "first")], 1)),
  );
  expect(signal?.aborted).toBe(true);
  expect(hook.result.current.taskId).toBe("second");
  expect(hook.result.current.data?.events.map((item) => item.task_id)).toEqual([
    "second",
    "second",
  ]);
  expect(platformRequest).toHaveBeenCalledTimes(2);
});

test("returning to a Task retains its loaded records while refreshing metadata", async () => {
  const firstTasks = [task("first", 1, 0, null, "running")];
  const first = page(firstTasks, [event(0, "first"), event(1, "first")], 1);
  const refresh = deferred<SessionHistory>();
  vi.mocked(platformRequest)
    .mockResolvedValueOnce(first)
    .mockResolvedValueOnce(
      page(
        [task("second", 1, 0, 2)],
        [event(0, "second")],
        1,
        false,
        false,
        "second-session",
      ),
    )
    .mockReturnValueOnce(refresh.promise)
    .mockResolvedValueOnce(page(firstTasks, [event(2, "first")], 2));
  const hook = renderHook(({ id }) => useSessionTrace(id, true, false), {
    initialProps: { id: "first" },
  });
  await waitFor(() => expect(hook.result.current.data?.events).toHaveLength(2));
  hook.rerender({ id: "second" });
  await waitFor(() =>
    expect(hook.result.current.data?.session_id).toBe("second-session"),
  );
  hook.rerender({ id: "first" });
  expect(hook.result.current.data?.events.map((item) => item.seq)).toEqual([
    0, 1,
  ]);
  expect(hook.result.current.loading).toBe(true);
  await act(async () => refresh.resolve(first));
  await waitFor(() =>
    expect(hook.result.current.data?.events.map((item) => item.seq)).toEqual([
      0, 1, 2,
    ]),
  );
  expect(requests()[3]).toContain("after=1");
});

test("cached queued context remains loadable when a lifecycle refresh reveals its range", async () => {
  vi.useFakeTimers();
  const pending = [
    task("prior", 1, 0, 100),
    task("selected", 2, null, null, "accepted"),
  ];
  const finished = [pending[0], task("selected", 2, 150, 200)];
  const metadata = [event(0, "prior"), event(99, "prior")];
  const newlyBound = [
    ...metadata,
    event(100, null, "maintenance"),
    event(149, null, "maintenance"),
    event(150),
    event(199),
  ];
  vi.mocked(platformRequest)
    .mockResolvedValueOnce(page(pending, metadata, 99, true))
    // The context request observes the newly bound Task, before the selected
    // request window has received its own metadata refresh.
    .mockResolvedValueOnce(page(finished, newlyBound, 199))
    .mockResolvedValueOnce(page(finished, metadata, 99, true))
    .mockResolvedValueOnce(page(finished, [event(150), event(199)], 199))
    .mockResolvedValueOnce(page(finished, newlyBound.slice(2), 199));
  const hook = renderHook(
    ({ live }) => useSessionTrace("selected", true, live),
    { initialProps: { live: true } },
  );
  await act(async () => {});
  await act(async () => {
    hook.result.current.loadContext();
  });
  expect(hook.result.current.context.map((item) => item.seq)).toEqual([0, 99]);
  hook.rerender({ live: false });
  await act(async () => {});
  expect(hook.result.current.data?.events.map((item) => item.seq)).toEqual([
    150, 199,
  ]);
  expect(hook.result.current.contextMore).toBe(true);
  await act(async () => {
    hook.result.current.loadContext();
  });
  expect(requests()[4]).toContain("after=99");
  expect(hook.result.current.context.map((item) => item.seq)).toEqual([
    0, 99, 100, 149,
  ]);
});
