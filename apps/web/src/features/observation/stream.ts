import type { EventSourceMessage } from "@microsoft/fetch-event-source";
import { readEvents } from "@/lib/events";

export type Connection =
  "connecting" | "live" | "reconnecting" | "done" | "error";

export function observeStream(
  path: string,
  options: {
    signal: AbortSignal;
    message: (event: EventSourceMessage) => void;
    connection: (state: Connection, error?: string) => void;
  },
) {
  return readEvents(path, {
    signal: options.signal,
    maxRetryMs: 15000,
    opened: () => options.connection("live"),
    disconnected: () => options.connection("reconnecting"),
    message(event) {
      options.message(event);
      options.connection(event.event === "done" ? "done" : "live");
    },
    rejected(status) {
      options.connection(
        "error",
        status === 401
          ? "登录已过期，请重新登录。"
          : status === 404
            ? "无法访问此记录，可能不存在或没有权限。"
            : "无法读取记录，请重新打开后重试。",
      );
    },
  });
}
