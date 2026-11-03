import { useQuery } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { JsonTree } from "@/components/json-tree";

type Snapshot = {
  captured_at: string;
  task_id: string;
  session_id: string;
  model: string;
  boundary: "dsh-llm-stream";
  input: { system: string | null; messages: unknown[]; tools: unknown[] };
};
function object(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}
function isSnapshot(value: unknown): value is Snapshot {
  const snapshot = object(value);
  const input = object(snapshot?.input);
  return !!(
    snapshot?.boundary === "dsh-llm-stream" &&
    typeof snapshot.captured_at === "string" &&
    typeof snapshot.task_id === "string" &&
    typeof snapshot.session_id === "string" &&
    typeof snapshot.model === "string" &&
    input &&
    (input.system === null || typeof input.system === "string") &&
    Array.isArray(input.messages) &&
    Array.isArray(input.tools)
  );
}
export function EffectivePrompt({ taskId }: { taskId: string }) {
  const query = useQuery({
    queryKey: ["effective-prompt", taskId],
    queryFn: ({ signal }) =>
      platformRequest<{ available: boolean; snapshot: unknown }>(
        `/tasks/${taskId}/effective-prompt`,
        "GET",
        undefined,
        signal,
      ),
  });
  const snapshot =
    query.data?.available && isSnapshot(query.data.snapshot)
      ? query.data.snapshot
      : null;
  return (
    <section aria-label="模型输入" className="flex min-w-0 flex-col gap-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          {snapshot && (
            <p className="text-xs text-muted-foreground">
              model: {snapshot.model} · captured_at:{" "}
              <time dateTime={snapshot.captured_at}>
                {new Date(snapshot.captured_at).toLocaleString()}
              </time>
            </p>
          )}
          <p className="text-xs text-muted-foreground">
            最近一次 DSH llm/stream 输入；提供商适配器仍会转换请求。
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
        >
          刷新记录
        </Button>
      </div>
      {query.isPending && <p role="status">正在读取模型输入…</p>}
      {query.error && (
        <Alert variant="destructive">
          <AlertDescription>{query.error.message}</AlertDescription>
        </Alert>
      )}
      {query.data && !snapshot && (
        <p role="status">未保存本次模型输入，请重新运行任务后查看。</p>
      )}
      {snapshot && <JsonTree key={taskId} data={snapshot} />}
    </section>
  );
}
