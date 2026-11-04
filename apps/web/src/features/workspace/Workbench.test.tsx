// @vitest-environment jsdom
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import type { PropsWithChildren } from "react";
import { Workbench } from "./Workbench";
import { useDetails } from "@/features/observation/detailsStore";
const graphFeed = vi.hoisted(() => ({ active: false }));

vi.mock("@/components/ui/resizable", () => ({
  ResizablePanelGroup: ({ children }: PropsWithChildren) => (
    <div>{children}</div>
  ),
  ResizablePanel: ({ children }: PropsWithChildren) => <div>{children}</div>,
  ResizableHandle: () => <div role="separator" />,
}));
vi.mock("@/features/observation/ConversationGraph", () => ({
  ConversationGraphProvider: ({
    children,
    active,
  }: PropsWithChildren<{ active: boolean }>) => {
    graphFeed.active = active;
    return children;
  },
}));
vi.mock("@/features/observation/ConversationDetailsContext", () => ({
  ConversationDetailsProvider: ({ children }: PropsWithChildren) => children,
}));
vi.mock("@/components/ui/sheet", () => ({
  Sheet: ({ open, children }: PropsWithChildren<{ open: boolean }>) =>
    open ? <div role="dialog">{children}</div> : null,
  SheetContent: ({ children }: PropsWithChildren) => <div>{children}</div>,
  SheetTitle: ({ children }: PropsWithChildren) => <h2>{children}</h2>,
  SheetDescription: ({ children }: PropsWithChildren) => <p>{children}</p>,
}));
vi.mock("@/features/observation/ConversationDetails", () => ({
  ConversationDetails: ({ conversationId }: { conversationId: string }) => (
    <section aria-label={`详情 ${conversationId}`}>
      <button onClick={() => useDetails.getState().close()}>关闭详情</button>
    </section>
  ),
}));

let desktop = true;
beforeEach(() => {
  desktop = true;
  vi.stubGlobal("matchMedia", () => ({
    matches: desktop,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
});
afterEach(() => {
  cleanup();
  useDetails.getState().reset();
  vi.unstubAllGlobals();
});

test("opening, enlarging and closing details preserves the mounted chat and its draft", () => {
  render(
    <Workbench conversationId="chat">
      <input aria-label="草稿" />
    </Workbench>,
  );
  const input = screen.getByRole("textbox", { name: "草稿" });
  expect(graphFeed.active).toBe(false);
  fireEvent.change(input, { target: { value: "unsent text" } });
  expect(screen.queryByLabelText("详情 chat")).toBeNull();
  act(() =>
    useDetails.getState().show({ conversationId: "chat", taskId: "old" }),
  );
  expect(screen.getByLabelText("详情 chat")).toBeTruthy();
  expect(graphFeed.active).toBe(true);
  act(() => useDetails.getState().setExpanded(true));
  fireEvent.click(screen.getByRole("button", { name: "关闭详情" }));
  expect(screen.queryByLabelText("详情 chat")).toBeNull();
  expect(graphFeed.active).toBe(false);
  expect(screen.getByRole("textbox", { name: "草稿" })).toBe(input);
  expect((input as HTMLInputElement).value).toBe("unsent text");
});

test("a stale conversation target and inactive page cannot show details for another chat", () => {
  act(() => useDetails.getState().show({ conversationId: "previous" }));
  const view = render(<Workbench conversationId="current">Chat</Workbench>);
  expect(screen.queryByLabelText("详情 previous")).toBeNull();
  act(() => useDetails.getState().show({ conversationId: "current" }));
  expect(screen.getByLabelText("详情 current")).toBeTruthy();
  view.rerender(
    <Workbench conversationId="current" active={false}>
      Chat
    </Workbench>,
  );
  expect(screen.queryByLabelText("详情 current")).toBeNull();
});

test("narrow detail sheet leaves the chat mounted when opened and dismissed", () => {
  desktop = false;
  render(
    <Workbench conversationId="chat">
      <input aria-label="草稿" />
    </Workbench>,
  );
  const input = screen.getByRole("textbox", { name: "草稿" });
  act(() => useDetails.getState().show({ conversationId: "chat" }));
  expect(screen.getByRole("dialog")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "关闭详情" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByRole("textbox", { name: "草稿" })).toBe(input);
});
