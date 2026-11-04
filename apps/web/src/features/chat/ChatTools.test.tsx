// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import {
  AssistantRuntimeProvider,
  useExternalStoreRuntime,
  type ThreadMessage,
} from "@assistant-ui/react";
import { TooltipProvider } from "@/components/ui/tooltip";
import { Thread } from "@/components/assistant-ui/elements/thread.aui";
import { useDetails } from "@/features/observation/detailsStore";
import { AffectTool } from "./AffectTool";
import type { PropsWithChildren } from "react";

const components = {
  ToolFallback: AffectTool,
  ToolGroup: ({ children }: PropsWithChildren) => <div>{children}</div>,
};
function message(id: string, taskId?: string, running = false): ThreadMessage {
  return {
    id,
    role: "assistant",
    createdAt: new Date("2026-11-03T00:00:00Z"),
    content: [
      { type: "text", text: "同样的回复和任务提示" },
      {
        type: "tool-call",
        toolCallId: "same-raw-call",
        toolName: "bash",
        args: { command: "echo safe" },
        argsText: '{"command":"echo safe"}',
        result: running ? undefined : "safe",
      },
    ],
    status: running
      ? { type: "running" }
      : { type: "complete", reason: "stop" },
    metadata: {
      unstable_state: null,
      unstable_annotations: [],
      unstable_data: [],
      steps: [],
      custom: taskId ? { orchmeshTaskId: taskId } : {},
    },
  };
}
function Harness({
  messages,
  latestTaskId,
}: {
  messages: ThreadMessage[];
  latestTaskId?: string | null;
}) {
  const source = messages.at(-1)?.metadata.custom.orchmeshTaskId;
  const latest =
    latestTaskId === undefined
      ? typeof source === "string"
        ? source
        : null
      : latestTaskId;
  const runtime = useExternalStoreRuntime({
    messages,
    convertMessage: (value) => value,
    isRunning: messages.at(-1)?.status?.type === "running",
    onNew: async () => {},
  });
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <TooltipProvider>
        <div data-latest-task={latest}>
          <Thread components={components} readOnly />
        </div>
      </TooltipProvider>
    </AssistantRuntimeProvider>
  );
}
beforeEach(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  HTMLElement.prototype.scrollTo = vi.fn();
});
afterEach(() => {
  cleanup();
  useDetails.getState().reset();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("tools retain their provenance without duplicate detail buttons", () => {
  render(
    <Harness
      messages={[
        message("legacy"),
        message("older", "task-old"),
        message("current", "task-current", true),
      ]}
    />,
  );
  expect(screen.queryByRole("button", { name: "查看详情" })).toBeNull();
  expect(screen.queryByRole("button", { name: "查看本次详情" })).toBeNull();
  expect(useDetails.getState().open).toBe(false);
});

test("admitting a new request hides prior detail actions before its first reply arrives", () => {
  const messages = [message("old", "task-old")];
  const view = render(<Harness messages={messages} latestTaskId="task-old" />);
  expect(screen.queryByRole("button", { name: "查看本次详情" })).toBeNull();
  view.rerender(<Harness messages={messages} latestTaskId="task-new" />);
  expect(screen.queryByRole("button", { name: "查看本次详情" })).toBeNull();
  expect(screen.queryByRole("button", { name: "查看详情" })).toBeNull();
  expect(
    screen.getByRole("button", { name: /运行命令.*执行完成/ }),
  ).toBeTruthy();
});

test("legacy tools retain expansion and copying without offering a guessed Task jump", async () => {
  const copy = vi.fn().mockResolvedValue(undefined);
  const clipboard = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: copy },
  });
  try {
    render(<Harness messages={[message("legacy-task-looking-id")]} />);
    expect(screen.queryByRole("button", { name: "查看本次详情" })).toBeNull();
    expect(screen.queryByRole("button", { name: "查看详情" })).toBeNull();
    const header = screen.getByRole("button", { name: /运行命令.*执行完成/ });
    expect(header).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(header);
    expect(header).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(screen.getByRole("button", { name: "复制执行结果" }));
    await waitFor(() => expect(copy).toHaveBeenCalledWith("safe"));
    expect(useDetails.getState().open).toBe(false);
  } finally {
    if (clipboard) Object.defineProperty(navigator, "clipboard", clipboard);
    else Reflect.deleteProperty(navigator, "clipboard");
  }
});
