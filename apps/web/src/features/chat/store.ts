import type {
  ThreadMessageLike,
  ToolCallMessagePart,
} from "@assistant-ui/react";
import { create } from "zustand";
import { isActive } from "@/features/observation/model";
import type { components } from "@/lib/api-schema";

export type Snapshot = components["schemas"]["Snapshot"];
type Message = Snapshot["messages"][number];
type State = Snapshot & {
  submitting: boolean;
  reset: () => void;
  snapshot: (value: Snapshot) => void;
  updateTask: (value: Snapshot) => void;
};

export const chatBusy = (state: State) =>
  state.submitting || isActive(state.status);

const empty: Snapshot = {
  messages: [],
  status: "idle",
  task_id: null,
  read_only: false,
  history_notice: null,
  error: null,
  pending_actions: [],
  notices: [],
};

function apply(previous: State, frame: Snapshot): Snapshot {
  // The stop acknowledgement can overtake a frame that was already in flight.
  if (
    previous.status === "cancelling" &&
    previous.task_id === frame.task_id &&
    isActive(frame.status)
  )
    return { ...frame, status: "cancelling", pending_actions: [] };
  return frame;
}

export const useChat = create<State>((set) => ({
  ...empty,
  submitting: false,
  reset: () => set({ ...empty, submitting: false }),
  snapshot: (value) =>
    set((previous) => apply(previous, { ...empty, ...value })),
  updateTask: (frame) =>
    set((previous) => {
      const id = frame.task_id;
      const start =
        previous.messages.findLastIndex((m) => m.task_id !== id) + 1;
      if (
        !id ||
        previous.task_id !== id ||
        !frame.messages.length ||
        previous.messages[start]?.id !== frame.messages[0].id ||
        frame.messages.some((message) => message.task_id !== id)
      ) {
        // fetch-event-source reconnects to obtain a full snapshot.
        throw new Error("无法确认对话更新的起点。");
      }
      return apply(previous, {
        ...empty,
        ...frame,
        messages: [...previous.messages.slice(0, start), ...frame.messages],
      });
    }),
}));

function assistantStatus(
  status: components["schemas"]["ChatAssistant"]["status"],
): ThreadMessageLike["status"] {
  switch (status) {
    case "waiting":
      return { type: "requires-action", reason: "tool-calls" };
    case "succeeded":
      return { type: "complete", reason: "stop" };
    case "cancelled":
      return { type: "incomplete", reason: "cancelled" };
    case "failed":
      return { type: "incomplete", reason: "error" };
    case "expired":
      return { type: "incomplete", reason: "other" };
    default:
      return { type: "running" };
  }
}

// Keep the converter stable so assistant-ui can cache the unchanged prefix.
export function convertMessage(message: Message): ThreadMessageLike {
  const taskId = message.task_id ?? undefined;
  const common = { id: message.id, createdAt: new Date(message.timestamp) };
  const custom = taskId ? { orchmeshTaskId: taskId } : {};
  if (message.role === "user") {
    return {
      ...common,
      role: "user",
      content: message.content,
      metadata: {
        custom: {
          ...custom,
          ...(message.stopped && { stopped: true }),
          ...(message.quote && { quote: { text: message.quote } }),
          ...(message.uploads?.length && { uploads: message.uploads }),
        },
      },
    };
  }
  return {
    ...common,
    role: "assistant",
    status: assistantStatus(message.status),
    metadata: { runId: taskId, custom },
    content: message.content.map((part) =>
      part.type === "tool-call"
        ? {
            ...part,
            args: part.args as ToolCallMessagePart["args"],
            result: part.result ?? undefined,
          }
        : part,
    ),
  };
}
