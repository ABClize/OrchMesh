import type { components } from "@/lib/api-schema";
import { create } from "zustand";
import {
  projectPiThreadMessages,
  type PiAgentMessage,
} from "@assistant-ui/react-pi";

type Json = string | number | boolean | null | Json[] | { [key: string]: Json };
type Part = {
  type: string;
  text?: string;
  thinking?: string;
  id?: string;
  name?: string;
  arguments?: Record<string, Json>;
};
export type PiMessage = {
  role: string;
  content: string | Part[];
  task_id?: string;
  timestamp?: number;
  toolCallId?: string;
  isError?: boolean;
  stopReason?: string;
  errorMessage?: string;
};
export type Snapshot = Pick<
  components["schemas"]["Snapshot"],
  "status" | "run_id" | "cursor" | "error" | "history_notice"
> &
  Partial<
    Pick<
      components["schemas"]["Snapshot"],
      "pending_actions" | "notices" | "read_only" | "stopping"
    >
  > & {
    messages: PiMessage[];
  };
type State = Snapshot & {
  reset: () => void;
  snapshot: (snapshot: Snapshot) => void;
  updateTask: (frame: Snapshot & { replace_from: number }) => void;
};
const empty: Snapshot = {
  messages: [],
  status: "idle",
  run_id: null,
  cursor: 0,
  error: null,
  read_only: false,
  history_notice: null,
  stopping: false,
  pending_actions: [],
  notices: [],
};

export const useChat = create<State>((set) => ({
  ...empty,
  reset: () => set(empty),
  snapshot: (value) => set({ ...empty, ...value }),
  updateTask: ({ replace_from: start, ...frame }) =>
    set((previous) => {
      const id = frame.run_id;
      if (
        !id ||
        previous.run_id !== id ||
        !Number.isInteger(start) ||
        start < 0 ||
        previous.messages[start]?.task_id !== id ||
        previous.messages[start - 1]?.task_id === id ||
        frame.cursor !== start + frame.messages.length ||
        !frame.messages.length ||
        frame.messages.some((message) => message.task_id !== id)
      ) {
        // fetch-event-source reconnects to obtain a full snapshot.
        throw new Error("无法确认对话更新的起点。");
      }
      return {
        ...empty,
        ...frame,
        messages: [...previous.messages.slice(0, start), ...frame.messages],
      };
    }),
}));

// The server projects saved and live Pydantic AI messages to the same Pi envelope.
export function toThreadMessages(messages: PiMessage[], status = "idle") {
  const projected = projectPiThreadMessages({
    messages: messages as PiAgentMessage[],
    toolExecutions: {},
    hostUiRequests: [],
    runStatus:
      status === "running"
        ? "running"
        : status === "failed"
          ? "failed"
          : "idle",
  });
  return projected.map((message) => {
    // The pinned Pi projector identifies each bubble by its first source index,
    // and its merged assistant steps by their original source indices.
    const source = /^pi-msg:(\d+)$/.exec(message.id ?? "");
    const taskId = source ? messages[Number(source[1])]?.task_id : undefined;
    if (!taskId) return message;
    const sameOrigin = message.metadata?.steps?.every((step) => {
      const index = /^pi-step:(\d+)$/.exec(step.messageId ?? "");
      return index && messages[Number(index[1])]?.task_id === taskId;
    });
    // A mixed legacy/Task group has no single truthful navigation target.
    if (sameOrigin === false) return message;
    return {
      ...message,
      metadata: {
        ...message.metadata,
        custom: { ...message.metadata?.custom, orchmeshTaskId: taskId },
      },
    };
  });
}
