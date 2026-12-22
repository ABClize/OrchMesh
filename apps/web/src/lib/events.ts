import {
  fetchEventSource,
  type EventSourceMessage,
} from "@microsoft/fetch-event-source";
import { expireToken, getToken } from "./session";

export const canRetryRead = (status?: number) =>
  status === undefined || status < 400 || status >= 500 || status === 429;

class Rejected extends Error {
  readonly status: number;
  constructor(status: number) {
    super("Event stream rejected");
    this.status = status;
  }
}

// Keep one fetch-event-source instance across retries so it retains Last-Event-ID.
export async function readEvents(
  url: string,
  callbacks: {
    signal: AbortSignal;
    opened?: () => void;
    message: (event: EventSourceMessage) => void;
    disconnected: () => void;
    rejected: (status: number, currentSession: boolean) => void;
    maxRetryMs: number;
  },
) {
  const { signal } = callbacks;
  if (signal.aborted) return;
  const token = getToken();
  if (!token) return callbacks.rejected(401, true);
  let retries = 0;
  try {
    await fetchEventSource(url, {
      signal,
      credentials: "omit",
      headers: { Authorization: `Bearer ${token}` },
      openWhenHidden: true,
      async onopen(response) {
        signal.throwIfAborted();
        if (!canRetryRead(response.status)) throw new Rejected(response.status);
        if (
          !response.ok ||
          !response.headers.get("content-type")?.startsWith("text/event-stream")
        )
          throw new Error("连接暂时不可用");
        callbacks.opened?.();
      },
      onmessage(event) {
        if (signal.aborted) return;
        if (event.event === "unauthorized") throw new Rejected(401);
        if (event.event === "unavailable") throw new Error("暂时无法读取记录");
        callbacks.message(event);
        retries = 0;
      },
      onclose() {
        if (!signal.aborted) throw new Error("连接中断");
      },
      onerror(error) {
        if (signal.aborted || error instanceof Rejected) throw error;
        callbacks.disconnected();
        return Math.min(1000 * 2 ** retries++, callbacks.maxRetryMs);
      },
    });
  } catch (error) {
    if (signal.aborted) return;
    const currentSession = getToken() === token;
    const status = error instanceof Rejected ? error.status : 0;
    if (status === 401) expireToken(token);
    callbacks.rejected(status, currentSession);
  }
}

type Callbacks = {
  update: (data: string) => boolean; // true means the run reached a terminal snapshot
  disconnected: () => void;
  failed: (message: string) => void;
  unauthorized: () => void;
};

export function connectEvents(
  url: string,
  callbacks: Callbacks,
): AbortController {
  const controller = new AbortController();
  void readEvents(url, {
    signal: controller.signal,
    maxRetryMs: 10000,
    disconnected: callbacks.disconnected,
    message(event) {
      if (event.event === "update" && callbacks.update(event.data))
        controller.abort();
    },
    rejected(status, currentSession) {
      if (status === 401) {
        controller.abort();
        if (currentSession) callbacks.unauthorized();
      } else callbacks.failed("无法打开此对话，请刷新列表。");
    },
  });
  return controller;
}
