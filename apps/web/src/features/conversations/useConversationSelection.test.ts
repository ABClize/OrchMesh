// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, test } from "vitest";
import { useConversationSelection } from "./useConversationSelection";

beforeEach(() => localStorage.clear());
afterEach(cleanup);

test("restores the last conversation only after the current account's list is available", () => {
  localStorage.setItem("orchmesh:conversation:alice", "one");
  const view = renderHook(
    ({ rows }: { rows?: { id: string }[] }) =>
      useConversationSelection("alice", rows),
    { initialProps: {} },
  );
  expect(view.result.current.id).toBeNull();
  expect(view.result.current.restoring).toBe(true);
  view.rerender({ rows: [{ id: "one" }] });
  expect(view.result.current.id).toBe("one");
  expect(view.result.current.restoring).toBe(false);
  act(() => view.result.current.setId("newly-created"));
  expect(view.result.current.id).toBe("newly-created");
  expect(localStorage.getItem("orchmesh:conversation:alice")).toBe(
    "newly-created",
  );
});

test("a deleted or inaccessible remembered conversation falls back to a new chat", () => {
  localStorage.setItem("orchmesh:conversation:alice", "removed");
  const view = renderHook(() => useConversationSelection("alice", []));
  expect(view.result.current.id).toBeNull();
  expect(view.result.current.restoring).toBe(false);
  expect(localStorage.getItem("orchmesh:conversation:alice")).toBeNull();
});

test("switching accounts never reuses the previous account's selected conversation", () => {
  const rows = [{ id: "one" }, { id: "two" }];
  const view = renderHook(
    ({ user }: { user: string | null }) => useConversationSelection(user, rows),
    { initialProps: { user: "alice" } as { user: string | null } },
  );
  act(() => view.result.current.setId("one"));
  view.rerender({ user: null });
  expect(view.result.current.id).toBeNull();
  view.rerender({ user: "bob" });
  expect(view.result.current.id).toBeNull();
  act(() => view.result.current.setId("two"));
  view.rerender({ user: "alice" });
  expect(view.result.current.id).toBe("one");
});
