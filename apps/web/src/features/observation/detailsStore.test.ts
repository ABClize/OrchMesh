import { afterEach, expect, test } from "vitest";
import { useDetails } from "./detailsStore";

afterEach(() => useDetails.getState().reset());

test("details open only on explicit navigation and repeat jumps have distinct versions", () => {
  expect(useDetails.getState().open).toBe(false);
  const target = {
    conversationId: "chat",
    taskId: "request",
    toolCallId: "tool",
  };
  useDetails.getState().show(target);
  const first = useDetails.getState().navigationVersion;
  useDetails.getState().show(target);
  expect(useDetails.getState().navigationVersion).toBe(first + 1);
  expect(useDetails.getState().target).toEqual(target);
  useDetails.getState().close();
  expect(useDetails.getState().open).toBe(false);
});

test("cross-conversation navigation and reset discard enlarged presentation", () => {
  useDetails.getState().show({ conversationId: "first", taskId: "old" });
  useDetails.getState().setExpanded(true);
  useDetails.getState().show({ conversationId: "first", taskId: "another" });
  expect(useDetails.getState().expanded).toBe(true);
  useDetails.getState().show({ conversationId: "second" });
  expect(useDetails.getState().expanded).toBe(false);
  expect(useDetails.getState().target).toEqual({ conversationId: "second" });
  useDetails.getState().reset();
  expect(useDetails.getState().target).toBeNull();
  expect(useDetails.getState().open).toBe(false);
});
