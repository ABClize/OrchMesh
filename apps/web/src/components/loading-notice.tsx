import { useEffect, useState } from "react";
import { cn } from "@/lib/utils";

/** Delay feedback, never the request or its result; unmount cancels the notice. */
export function LoadingNotice({
  label = "正在加载…",
  className,
}: {
  label?: string;
  className?: string;
}) {
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setVisible(true), 150);
    return () => clearTimeout(timer);
  }, []);
  return (
    <div
      className={cn(
        "flex items-center justify-center text-sm text-muted-foreground",
        className,
      )}
    >
      {visible && <span role="status">{label}</span>}
    </div>
  );
}
