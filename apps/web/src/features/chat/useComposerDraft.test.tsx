// @vitest-environment jsdom
import { useEffect } from "react";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
  useExternalStoreRuntime,
  type ThreadMessage,
} from "@assistant-ui/react";
import { draftKey } from "./localDrafts";
import { useComposerDraft } from "./useComposerDraft";

const messages: ThreadMessage[] = [];
const key = draftKey("alice", "one");
function deferred() {
  let resolve!: () => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<void>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}
beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function useDraft(ownerId = "alice", id = "one", send = async () => {}) {
  const { draft, storageError, setStorageError } = useComposerDraft(
    ownerId,
    id,
  );
  const runtime = useExternalStoreRuntime({
    messages,
    onNew: (message) =>
      draft.send(
        message.content
          .filter((p) => p.type === "text")
          .map((p) => p.text)
          .join("\n"),
        send,
      ),
  });
  const composer = runtime.thread.composer;
  useEffect(
    () => draft.attach(composer, setStorageError),
    [draft, composer, setStorageError],
  );
  return { composer, storageError };
}

test("restores unsent text across remounts and keeps accounts and conversations separate", () => {
  const first = renderHook(() => useDraft());
  act(() => first.result.current.composer.setText("尚未发送的内容"));
  first.unmount();
  const second = renderHook(() => useDraft());
  expect(second.result.current.composer.getState().text).toBe("尚未发送的内容");
  const otherConversation = renderHook(() => useDraft("alice", "two"));
  expect(otherConversation.result.current.composer.getState().text).toBe("");
  const otherAccount = renderHook(() => useDraft("bob", "one"));
  expect(otherAccount.result.current.composer.getState().text).toBe("");
  act(() => second.result.current.composer.setText(""));
  second.unmount();
  expect(
    renderHook(() => useDraft()).result.current.composer.getState().text,
  ).toBe("");
});

test("the official composer's optimistic clear does not erase an unaccepted message", async () => {
  const request = deferred();
  const send = vi.fn(() => request.promise);
  const view = renderHook(() => useDraft("alice", "one", send));
  act(() => view.result.current.composer.setText("待确认的消息"));
  await act(() => view.result.current.composer.send());
  expect(view.result.current.composer.getState().text).toBe("");
  expect(localStorage.getItem(key)).toBe("待确认的消息");
  view.unmount();
  const reopened = renderHook(() => useDraft());
  expect(reopened.result.current.composer.getState().text).toBe("待确认的消息");
  await act(async () => request.resolve());
  expect(reopened.result.current.composer.getState().text).toBe("");
  expect(localStorage.getItem(key)).toBeNull();
  expect(send).toHaveBeenCalledOnce();
});

test.each(["success", "failure"])(
  "a stale %s response cannot overwrite a reopened conversation's newer draft",
  async (outcome) => {
    const request = deferred();
    const original = renderHook(() =>
      useDraft("alice", "one", () => request.promise),
    );
    act(() => original.result.current.composer.setText("已经提交的内容"));
    await act(() => original.result.current.composer.send());
    original.unmount();
    const reopened = renderHook(() => useDraft());
    act(() => reopened.result.current.composer.setText("后来编辑的内容"));
    await act(async () => {
      if (outcome === "success") request.resolve();
      else request.reject(new Error("offline"));
    });
    expect(reopened.result.current.composer.getState().text).toBe(
      "后来编辑的内容",
    );
    expect(localStorage.getItem(key)).toBe("后来编辑的内容");
  },
);

test("successful admission clears only the sent text and retains newly typed text", async () => {
  const request = deferred();
  const view = renderHook(() =>
    useDraft("alice", "one", () => request.promise),
  );
  act(() => view.result.current.composer.setText("第一条"));
  await act(() => view.result.current.composer.send());
  act(() => view.result.current.composer.setText("接下来要问的内容"));
  await act(async () => request.resolve());
  expect(localStorage.getItem(key)).toBe("接下来要问的内容");
});

test("successful admission with an empty composer removes the draft", async () => {
  const view = renderHook(() => useDraft());
  act(() => view.result.current.composer.setText("第一条"));
  await act(() => view.result.current.composer.send());
  await waitFor(() => expect(localStorage.getItem(key)).toBeNull());
});

test("failed admission restores the visible input and persisted draft without retrying", async () => {
  const send = vi.fn().mockRejectedValue(new Error("offline"));
  const view = renderHook(() => useDraft("alice", "one", send));
  act(() => view.result.current.composer.setText("不要丢失"));
  await act(() => view.result.current.composer.send());
  await waitFor(() =>
    expect(view.result.current.composer.getState().text).toBe("不要丢失"),
  );
  expect(localStorage.getItem(key)).toBe("不要丢失");
  expect(send).toHaveBeenCalledOnce();
});

test("storage failure leaves the input usable and surfaces a save error", () => {
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("quota");
  });
  const view = renderHook(() => useDraft());
  act(() => view.result.current.composer.setText("仍可编辑"));
  expect(view.result.current.composer.getState().text).toBe("仍可编辑");
  expect(view.result.current.storageError).toBe(true);
});

test("the native composer restores a rejected quote once and preserves subsequent typing", async () => {
  const request = deferred();
  const view = renderHook(() =>
    useDraft("alice", "one", () => request.promise),
  );
  const composer = view.result.current.composer;
  const quote = { text: "原引用", messageId: "previous:1" };
  act(() => {
    composer.setText("重新解释");
    composer.setQuote(quote);
  });
  await act(() => composer.send());
  act(() => composer.setText("补充条件"));
  await act(async () => request.reject(new Error("暂时不可用")));
  expect(composer.getState().quote).toEqual(quote);
  expect(composer.getState().text).toBe("重新解释\n补充条件");
  expect(localStorage.getItem(key)).toBe("重新解释\n补充条件");
});
