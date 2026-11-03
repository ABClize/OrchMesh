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
import {
  DetailsActionsProvider,
  ReplyDetailsAction,
} from "./ReplyDetailsAction";
import type { PropsWithChildren } from "react";

const components = {
  AssistantMessageFooter: ReplyDetailsAction,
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
function Harness({ messages }: { messages: ThreadMessage[] }) {
  const runtime = useExternalStoreRuntime({
    messages,
    convertMessage: (value) => value,
    isRunning: messages.at(-1)?.status?.type === "running",
    onNew: async () => {},
  });
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <TooltipProvider>
        <DetailsActionsProvider conversationId="conversation">
          <Thread components={components} readOnly />
        </DetailsActionsProvider>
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

test("reply and tool actions use exact message provenance even with identical replies and reused tool IDs", () => {
  render(
    <Harness
      messages={[
        message("legacy"),
        message("older", "task-old"),
        message("current", "task-current", true),
      ]}
    />,
  );
  const replies = screen.getAllByRole("button", { name: "查看本次详情" });
  const tools = screen.getAllByRole("button", { name: "查看详情" });
  expect(replies).toHaveLength(2);
  expect(tools).toHaveLength(2);
  fireEvent.click(replies[0]);
  expect(useDetails.getState().target).toEqual({
    conversationId: "conversation",
    taskId: "task-old",
    tab: "process",
  });
  fireEvent.click(tools[1]);
  expect(useDetails.getState().target).toEqual({
    conversationId: "conversation",
    taskId: "task-current",
    toolCallId: "same-raw-call",
    tab: "process",
  });
  const version = useDetails.getState().navigationVersion;
  fireEvent.click(replies[1]);
  expect(useDetails.getState().target).toEqual({
    conversationId: "conversation",
    taskId: "task-current",
    tab: "process",
  });
  expect(useDetails.getState().navigationVersion).toBe(version + 1);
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
