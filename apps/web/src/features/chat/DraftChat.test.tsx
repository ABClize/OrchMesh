// @vitest-environment jsdom
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ComposerPrimitive } from "@assistant-ui/react";
import { afterEach, expect, test, vi } from "vitest";

const { send } = vi.hoisted(() => ({ send: vi.fn() }));
vi.mock("./commands", () => ({ createDraftSender: () => send }));
vi.mock("./ReasoningSettings", () => ({ ReasoningSettings: () => null }));
vi.mock("@/components/assistant-ui/elements/thread.aui", () => ({
  Thread: () => (
    <ComposerPrimitive.Root>
      <ComposerPrimitive.Input aria-label="草稿" />
      <ComposerPrimitive.Send>发送</ComposerPrimitive.Send>
    </ComposerPrimitive.Root>
  ),
}));
import { DraftChat } from "./DraftChat";

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.restoreAllMocks();
});

test("leaving during first submission releases busy state and still refreshes its owner's list on success", async () => {
  let accept!: (id: string) => void;
  send.mockReturnValue(
    new Promise<string>((resolve) => {
      accept = resolve;
    }),
  );
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const invalidate = vi.spyOn(query, "invalidateQueries");
  const busy = vi.fn();
  const started = vi.fn();
  const view = render(
    <QueryClientProvider client={query}>
      <DraftChat ownerId="alice" onBusyChange={busy} onStarted={started} />
    </QueryClientProvider>,
  );
  fireEvent.change(screen.getByLabelText("草稿"), {
    target: { value: "测试消息" },
  });
  fireEvent.click(screen.getByText("发送"));
  expect(busy).toHaveBeenLastCalledWith(true);
  view.unmount();
  expect(busy).toHaveBeenLastCalledWith(false);
  await act(async () => accept("accepted-conversation"));
  expect(invalidate).toHaveBeenCalledWith({
    queryKey: ["conversations", "alice"],
  });
  expect(started).not.toHaveBeenCalled();
  query.clear();
});
