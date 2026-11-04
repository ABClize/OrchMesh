// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { useTraceHistory } from "./useTraceHistory";
import { platformRequest } from "@/lib/platform";
import type { Call } from "./model";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});
const call = { id: "a", status: "completed", revision: 1 } as Call;
test("lazy history drains pagination and aborts on collapse", async () => {
  vi.mocked(platformRequest)
    .mockResolvedValueOnce({
      events: [],
      next_after: 200,
      has_more: true,
      log_available: true,
    })
    .mockResolvedValueOnce({
      events: [],
      next_after: 201,
      has_more: false,
      log_available: true,
    });
  const hook = renderHook(({ expanded }) => useTraceHistory([call], expanded), {
    initialProps: { expanded: new Set<string>() },
  });
  expect(platformRequest).not.toHaveBeenCalled();
  hook.rerender({ expanded: new Set(["a"]) });
  await waitFor(() =>
    expect(hook.result.current.histories.a?.settled).toBe(true),
  );
  expect(vi.mocked(platformRequest).mock.calls[1][0]).toContain("after=200");
  const signal = vi.mocked(platformRequest).mock.calls[0][3];
  hook.rerender({ expanded: new Set() });
  expect(signal?.aborted).toBe(true);
  hook.rerender({ expanded: new Set(["a"]) });
  expect(platformRequest).toHaveBeenCalledTimes(2);
});

test("manual retry can reread an unavailable terminal log instead of accepting its settled cache forever", async () => {
  vi.mocked(platformRequest)
    .mockResolvedValueOnce({
      events: [],
      next_after: -1,
      has_more: false,
      log_available: false,
    })
    .mockResolvedValueOnce({
      events: [],
      next_after: 8,
      has_more: false,
      log_available: true,
    });
  const hook = renderHook(() => useTraceHistory([call], new Set(["a"])));
  await waitFor(() =>
    expect(hook.result.current.histories.a?.available).toBe(false),
  );
  act(() => hook.result.current.retry());
  await waitFor(() =>
    expect(hook.result.current.histories.a?.available).toBe(true),
  );
  expect(platformRequest).toHaveBeenCalledTimes(2);
  expect(hook.result.current.histories.a.after).toBe(8);
});

test("a resumed Task finishing before its active read returns still drains final history", async () => {
  let finishActive!: (value: unknown) => void;
  vi.mocked(platformRequest)
    .mockResolvedValueOnce({
      events: [],
      next_after: 8,
      has_more: false,
      log_available: true,
    })
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishActive = resolve;
        }),
    )
    .mockResolvedValue({
      events: [],
      next_after: 14,
      has_more: false,
      log_available: true,
    });
  const hook = renderHook(
    ({ status }) => useTraceHistory([{ ...call, status }], new Set([call.id])),
    {
      initialProps: { status: "completed" },
    },
  );
  await waitFor(() =>
    expect(hook.result.current.histories.a?.settled).toBe(true),
  );
  hook.rerender({ status: "running" });
  await waitFor(() => expect(platformRequest).toHaveBeenCalledTimes(2));
  const signal = vi.mocked(platformRequest).mock.calls[1][3];
  hook.rerender({ status: "completed" });
  expect(signal?.aborted).toBe(true);
  await waitFor(() => expect(hook.result.current.histories.a?.after).toBe(14));
  await act(async () =>
    finishActive({
      events: [],
      next_after: 9,
      has_more: false,
      log_available: true,
    }),
  );
  expect(hook.result.current.histories.a?.after).toBe(14);
  expect(hook.result.current.histories.a?.settled).toBe(true);
  expect(platformRequest).toHaveBeenCalledTimes(3);
});

test("resumed Tasks queued behind the three-reader limit also receive a final read", async () => {
  const ids = ["a", "b", "c", "d"];
  let phase = "initial";
  vi.mocked(platformRequest).mockImplementation(async () => {
    if (phase === "running") return new Promise(() => {});
    return {
      events: [],
      next_after: phase === "initial" ? 8 : 14,
      has_more: false,
      log_available: true,
    };
  });
  const hook = renderHook(
    ({ status }) =>
      useTraceHistory(
        ids.map((id) => ({ ...call, id, status })),
        new Set(ids),
      ),
    {
      initialProps: { status: "completed" },
    },
  );
  await waitFor(() =>
    expect(ids.every((id) => hook.result.current.histories[id]?.settled)).toBe(
      true,
    ),
  );
  phase = "running";
  hook.rerender({ status: "running" });
  await waitFor(() => expect(platformRequest).toHaveBeenCalledTimes(7));
  phase = "final";
  hook.rerender({ status: "completed" });
  await waitFor(() =>
    expect(ids.map((id) => hook.result.current.histories[id]?.after)).toEqual([
      14, 14, 14, 14,
    ]),
  );
});

test("reopening a revised terminal Task reads its new records without observing the intermediate run", async () => {
  vi.mocked(platformRequest)
    .mockResolvedValueOnce({
      events: [],
      next_after: 8,
      has_more: false,
      log_available: true,
    })
    .mockResolvedValue({
      events: [],
      next_after: 14,
      has_more: false,
      log_available: true,
    });
  const hook = renderHook(
    ({ expanded, revision }) =>
      useTraceHistory([{ ...call, revision }], expanded),
    {
      initialProps: { expanded: new Set([call.id]), revision: 1 },
    },
  );
  await waitFor(() =>
    expect(hook.result.current.histories.a?.settled).toBe(true),
  );
  hook.rerender({ expanded: new Set(), revision: 2 });
  expect(platformRequest).toHaveBeenCalledTimes(1);
  hook.rerender({ expanded: new Set([call.id]), revision: 2 });
  await waitFor(() => expect(hook.result.current.histories.a?.after).toBe(14));
  expect(platformRequest).toHaveBeenCalledTimes(2);
});
