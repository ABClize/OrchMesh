import { useQuery } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { JsonTree } from "@/components/json-tree";
import { isActive } from "./model";

type Snapshot = {
  captured_at: string;
  task_id: string;
  session_id: string;
  model: string;
  boundary: "pydantic-ai-request";
  input: {
    system: string | null;
    messages: unknown[];
    tools: unknown[];
    omitted_messages?: number;
    context?: {
      policy?: string;
      check_preferences_at_send?: boolean;
      check_history_at_send?: boolean;
      reference_data?: boolean;
    };
  };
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
    snapshot?.boundary === "pydantic-ai-request" &&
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
export function EffectivePrompt({
  taskId,
  status,
  revision,
}: {
  taskId: string;
  status: string;
  revision: number;
}) {
  const active = isActive(status);
  const query = useQuery({
    // A lifecycle change starts a fresh read even if an older poll is in flight.
    queryKey: ["effective-prompt", taskId, status, revision],
    queryFn: ({ signal }) =>
      platformRequest<{ available: boolean; snapshot: unknown }>(
        `/tasks/${taskId}/effective-prompt`,
        "GET",
        undefined,
        signal,
      ),
    refetchInterval: active ? 1500 : false,
    refetchIntervalInBackground: true,
    // Preserve the tree during same-Task refreshes, never across Task ownership.
    placeholderData: (previous, query) =>
      query?.queryKey[1] === taskId ? previous : undefined,
  });
  const snapshot =
    query.data?.available && isSnapshot(query.data.snapshot)
      ? query.data.snapshot
      : null;
  const refresh = (
    <Button
      variant="outline"
      size="sm"
      disabled={query.isFetching}
      onClick={() => void query.refetch()}
    >
      刷新
    </Button>
  );
  return (
    <section aria-label="模型输入" className="flex min-w-0 flex-col gap-3">
      {!snapshot && <div className="flex justify-end">{refresh}</div>}
      {query.isPending && <p role="status">正在读取模型输入…</p>}
      {query.error && (
        <Alert variant="destructive">
          <AlertDescription>{query.error.message}</AlertDescription>
        </Alert>
      )}
      {query.data && !snapshot && (
        <p role="status">
          {active
            ? "尚未记录模型输入，生成后会自动显示。"
            : "未保存本次模型输入，请重新运行任务后查看。"}
        </p>
      )}
      {snapshot?.input.context?.policy && (
        <p className="text-xs text-muted-foreground">
          {typeof snapshot.input.omitted_messages === "number" &&
          snapshot.input.omitted_messages > 0
            ? `本次请求省略了开头 ${snapshot.input.omitted_messages} 条记录。 `
            : null}
          历史工具结果可能只显示摘要，完整记录可在任务时间线查看。
          {snapshot.input.context.check_preferences_at_send &&
            "此处不显示个人偏好正文。"}
          {snapshot.input.context.check_history_at_send &&
            "历史依据在发送前按权限筛选，面板不显示片段正文。"}
          {snapshot.input.context.reference_data &&
            "本次附带的参考资料已隐藏。"}
        </p>
      )}
      {snapshot && <JsonTree key={taskId} data={snapshot} actions={refresh} />}
    </section>
  );
}
