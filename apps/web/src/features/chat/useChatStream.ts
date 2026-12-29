import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useConversationGraph } from "@/features/observation/ConversationGraph";
import { isActive, isForeground } from "@/features/observation/model";
import { connectEvents } from "@/lib/events";
import { chatBusy, useChat, type Snapshot } from "./store";

type Connection = "loading" | "ready" | "reconnecting" | { error: string };

export function useChatStream(id: string, onUnauthorized: () => void) {
  const query = useQueryClient();
  const mounted = useRef(false);
  const source = useRef<{ controller?: AbortController } | null>(null);
  const [connection, setConnection] = useState<Connection>("loading");
  const receipt = useRef<((frame?: Snapshot) => void) | null>(null);
  const unauthorized = useRef(onUnauthorized);
  useEffect(() => {
    unauthorized.current = onUnauthorized;
  }, [onUnauthorized]);

  const refresh = useCallback(
    (initial = false) => {
      if (!mounted.current) return;
      source.current?.controller?.abort();
      const stream: { controller?: AbortController } = {};
      source.current = stream;
      setConnection("loading");
      let anchored = false;
      stream.controller = connectEvents(`/api/conversations/${id}/events`, {
        update(data) {
          if (source.current !== stream) return true;
          const { type, ...frame } = JSON.parse(data) as Snapshot & {
            type: "snapshot" | "task";
          };
          const chat = useChat.getState();
          if (type === "snapshot") {
            chat.snapshot(frame);
            anchored = true;
            receipt.current?.(frame);
          } else if (type === "task" && anchored) {
            chat.updateTask(frame);
          } else {
            // fetch-event-source will reconnect and obtain a new snapshot.
            throw new Error("缺少对话快照。");
          }
          setConnection("ready");
          if (isActive(frame.status)) return false;

          source.current = null;
          if (chatBusy(chat) || (!initial && chat.task_id !== frame.task_id)) {
            void query.invalidateQueries({ queryKey: ["activity"] });
            void query.invalidateQueries({ queryKey: ["workspace"] });
            void query.invalidateQueries({ queryKey: ["conversations"] });
            void query.invalidateQueries({ queryKey: ["capabilities"] });
          }
          return true;
        },
        disconnected() {
          if (source.current !== stream) return;
          anchored = false;
          setConnection("reconnecting");
        },
        failed(error) {
          if (source.current !== stream) return;
          source.current = null;
          receipt.current?.();
          setConnection({ error });
        },
        unauthorized() {
          if (source.current === stream) unauthorized.current();
        },
      });
    },
    [id, query],
  );

  // One pending admission per chat. Reuse the reconnect snapshot and
  // return the draft to its author if the connection stays unavailable.
  function readBack() {
    return new Promise<Snapshot | undefined>((resolve) => {
      if (!mounted.current) return resolve(undefined);
      const timer = setTimeout(() => {
        setConnection("reconnecting");
        finish();
      }, 10_000);
      function finish(frame?: Snapshot) {
        clearTimeout(timer);
        receipt.current = null;
        resolve(frame);
      }
      receipt.current = finish;
      refresh();
    });
  }

  // Release the previous chat before the next keyed thread can paint.
  useLayoutEffect(() => {
    mounted.current = true;
    refresh(true);
    return () => {
      mounted.current = false;
      receipt.current?.();
      source.current?.controller?.abort();
      source.current = null;
      useChat.getState().reset();
    };
  }, [refresh]);

  // The workbench already watches for new requests from other windows.
  // Use its graph only as a hint. A delayed graph can name an older root.
  const graph = useConversationGraph(id, false);
  const root = graph.data.calls.findLast(
    (call) => call.conversation_id === id && isForeground(call),
  )?.id;
  const checked = useRef<string | undefined>(undefined);
  const busy = useChat(chatBusy);
  useEffect(() => {
    if (!root || checked.current === root || connection !== "ready" || busy)
      return;
    checked.current = root;
    const chat = useChat.getState();
    if (chat.task_id !== root && !chat.messages.some((m) => m.task_id === root))
      refresh();
  }, [root, busy, connection, refresh]);

  return { connection, refresh, readBack, mounted };
}
