import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { LoadingNotice } from "@/components/loading-notice";
import type { Connection } from "./stream";
export function FeedNotice({
  connection,
  error,
  retry,
}: {
  connection: Connection;
  error?: string;
  retry: () => void;
}) {
  if (connection !== "error" && connection !== "reconnecting") return null;
  return (
    <Alert variant={connection === "error" ? "destructive" : "default"}>
      <AlertDescription>
        {connection === "reconnecting"
          ? "连接中断，正在重连。已显示的内容会保留，任务状态以重新连接后的记录为准。"
          : error || "暂时无法读取记录。"}
      </AlertDescription>
      {connection === "error" && (
        <Button variant="outline" size="sm" onClick={retry}>
          重新连接
        </Button>
      )}
    </Alert>
  );
}
export function LoadingObservation() {
  return <LoadingNotice label="正在读取记录…" className="min-h-16 p-4" />;
}
