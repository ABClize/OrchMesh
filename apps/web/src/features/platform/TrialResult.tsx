import { useMutation, useQuery } from "@tanstack/react-query";
import { MarkdownContent } from "@/components/markdown-content";
import { TaskActions } from "@/features/observation/TaskActions";
import {
  activityLabel,
  isActive,
  type TaskDetail,
} from "@/features/observation/model";
import { DeliveryFiles } from "@/features/workspace/Delivery";
import { Button } from "@/components/ui/button";
import type { components } from "@/lib/api-schema";
import { platformRequest } from "@/lib/platform";

type TrialTask = Pick<
  TaskDetail,
  | "id"
  | "parent_id"
  | "root_id"
  | "prompt"
  | "result"
  | "status"
  | "name"
  | "actions"
  | "error"
> & {
  artifacts: { path: string; name: string; size: number }[];
  notices?: TaskDetail["notices"];
};

// Keep the parent chat's store, stream and composer untouched. A terminal
// example needs no subscription, including when loading a long author history.
export function useTrialTasks(id?: string) {
  const tasks = useQuery({
    queryKey: ["trial-tasks", id],
    enabled: !!id,
    queryFn: ({ signal }) =>
      platformRequest<TrialTask[]>(
        `/conversations/${id}/tasks`,
        "GET",
        undefined,
        signal,
      ),
    refetchInterval: ({ state }) =>
      state.data?.some((task) => isActive(task.status)) ? 1200 : false,
    refetchOnWindowFocus: true,
  });
  const root = tasks.data?.findLast((task) => !task.parent_id);
  const branch = tasks.data?.filter((task) => task.root_id === root?.id);
  return {
    root,
    running: !!root && isActive(root.status),
    error: tasks.error,
    refetch: tasks.refetch,
    notices: branch?.flatMap((task) => task.notices ?? []),
    groups: branch?.map(({ id, parent_id, name, actions }) => ({
      task_id: id,
      parent_id,
      name,
      actions,
    })),
  };
}

export function TrialResult({
  trial,
  tasks,
}: {
  trial: components["schemas"]["ConversationRead"];
  tasks: ReturnType<typeof useTrialTasks>;
}) {
  const stop = useMutation({
    mutationFn: (id: string) =>
      platformRequest(`/conversations/${trial.id}/stop`, "POST", {
        task_id: id,
      }),
    onSuccess: () => tasks.refetch(),
  });
  const { root } = tasks;
  if (tasks.error)
    return (
      <p role="alert">
        {tasks.error.message}
        <Button
          size="sm"
          variant="outline"
          onClick={() => void tasks.refetch()}
        >
          重新读取
        </Button>
      </p>
    );
  if (!root) return <p role="status">正在读取试运行…</p>;
  const readOnly =
    trial.archived || trial.read_only || root.status === "cancelling";
  return (
    <section
      aria-label="试运行记录"
      className="min-w-0 space-y-2 rounded-lg bg-muted/50 p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-medium" role="status">
          试运行{activityLabel(root.status)} · 版本{" "}
          {trial.agent_version?.slice(0, 8)}
        </p>
        {tasks.running && !readOnly && (
          <Button
            size="xs"
            variant="outline"
            disabled={stop.isPending || stop.isSuccess}
            onClick={() => stop.mutate(root.id)}
          >
            停止试运行
          </Button>
        )}
      </div>
      <p className="max-h-28 overflow-auto whitespace-pre-wrap text-muted-foreground">
        {root.prompt}
      </p>
      <TaskActions
        readOnly={readOnly}
        groups={tasks.groups}
        notices={tasks.notices}
      />
      {root.result && (
        <div className="max-h-64 overflow-auto">
          <MarkdownContent text={root.result} />
        </div>
      )}
      {!!root.artifacts.length && <DeliveryFiles files={root.artifacts} />}
      {(root.error || stop.error) && (
        <p role="alert">{root.error || stop.error?.message}</p>
      )}
    </section>
  );
}
