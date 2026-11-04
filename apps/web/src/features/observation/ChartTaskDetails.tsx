import { useEffect, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardAction,
  CardContent,
} from "@/components/ui/card";
import { ObservationStatus } from "./ObservationStatus";
import { formatTime, type Call } from "./model";

/** Historical chart selection stays read-only and never replaces the latest request. */
export function ChartTaskDetails({
  call,
  label,
  recordId,
  onClose,
  children,
  historical = true,
}: {
  call: Call;
  label: string;
  recordId?: string;
  onClose: () => void;
  children?: ReactNode;
  historical?: boolean;
}) {
  const element = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  useEffect(() => {
    const active = document.activeElement;
    // StrictMode replays this effect after the card has already received focus.
    if (active instanceof HTMLElement && !element.current?.contains(active))
      opener.current = active;
    element.current?.scrollIntoView?.({ block: "nearest" });
    element.current?.focus({ preventScroll: true });
  }, [call.id, recordId]);
  return (
    <Card
      size="sm"
      className="min-w-0"
      role="region"
      aria-label={historical ? "历史任务详情" : "执行记录详情"}
      tabIndex={-1}
      ref={element}
    >
      <CardHeader>
        <CardTitle>
          {label} · {call.name}
        </CardTitle>
        <CardDescription className="wrap-anywhere">
          {call.prompt}
        </CardDescription>
        <CardAction>
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={historical ? "关闭历史任务详情" : "关闭执行记录详情"}
            onClick={() => {
              onClose();
              if (opener.current?.isConnected)
                opener.current.focus({ preventScroll: true });
            }}
          >
            <X />
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent className="flex min-w-0 flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <ObservationStatus activity={call.activity} />
          <span className="text-xs text-muted-foreground">
            {formatTime(call.created_at)}
          </span>
        </div>
        {children}
      </CardContent>
    </Card>
  );
}
