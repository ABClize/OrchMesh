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
export type Snapshot = {
  messages: PiMessage[];
  status: string;
  run_id: string | null;
  cursor: number;
  pending_questions?: {
    task_id: string;
    parent_id: string | null;
    name: string;
    questions: Record<string, unknown>[];
  }[];
  read_only?: boolean;
  history_notice?: string | null;
  error?: string | null;
};
type State = Snapshot & {
  reset: () => void;
  snapshot: (snapshot: Snapshot) => void;
};
const empty: Snapshot = {
  messages: [],
  status: "idle",
  run_id: null,
  cursor: 0,
  error: null,
  read_only: false,
  history_notice: null,
  pending_questions: [],
};

export const useChat = create<State>((set) => ({
  ...empty,
  reset: () => set(empty),
  snapshot: (value) => set({ ...empty, ...value }),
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
