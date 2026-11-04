"use client";

import { useMessageTiming } from "@assistant-ui/react";
import { cn } from "@/lib/utils";
import type { FC } from "react";

const formatTimingMs = (ms: number): string => {
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(2)}s`;
};

/** Completion time is plain text; no action or hover panel is attached. */
export const MessageTiming: FC<{
  className?: string;
  /** Authoritative request duration from the backend, including restored history. */
  duration?: number;
  formatDuration?: (ms: number) => string;
}> = ({ className, duration, formatDuration }) => {
  const messageTiming = useMessageTiming();
  const total = duration ?? messageTiming?.totalStreamTime;
  if (total === undefined) return null;

  return (
    <span
      data-slot="message-timing"
      className={cn(
        "text-muted-foreground flex items-center p-1 font-mono text-xs tabular-nums",
        className,
      )}
    >
      {formatDuration ? formatDuration(total) : formatTimingMs(total)}
    </span>
  );
};
