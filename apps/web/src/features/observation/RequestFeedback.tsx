import { WorkflowSteps } from "./WorkflowSteps";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { FeedNotice } from "./Feedback";
import { TaskActions } from "./TaskActions";
import { useTaskObservation } from "./hooks";
import { pendingDependencies, type Call } from "./model";

type Props = {
  call: Call;
  calls: Call[];
  readOnly: boolean;
  onSelectTask: (id: string) => void;
};
export function TaskFeedback({
  call,
  calls,
  readOnly,
  onSelectTask,
  feed,
}: Props & { feed: ReturnType<typeof useTaskObservation> }) {
  const task = feed.data;
  const waiting = task ? pendingDependencies(task, calls) : [];
  const reused = (task?.reused_tasks ?? call.reused_tasks ?? []).flatMap(
    (id) => {
      const target = calls.find((item) => item.id === id);
      return target ? [target] : [];
    },
  );
  const error = task?.error || call.error;
  const actions = task?.status === "waiting" ? task.actions : [];
  const disconnected = ["error", "reconnecting", "connecting"].includes(
    feed.connection,
  );
  if (
    !call.workflow_id &&
    !error &&
    !actions.length &&
    !task?.notices.length &&
    !waiting.length &&
    !reused.length &&
    !["error", "reconnecting"].includes(feed.connection)
  )
    return null;
  return (
    <div className="request-feedback">
      <FeedNotice {...feed} />
      {task?.workflow_id && (
        <WorkflowSteps task={task} onSelectTask={onSelectTask} />
      )}
      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      {!!waiting.length && (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span>正在等待：</span>
          {waiting.map((id) => (
            <Button
              key={id}
              variant="outline"
              size="sm"
              onClick={() => onSelectTask(id)}
            >
              {calls.find((item) => item.id === id)?.name ?? "关联任务"}
            </Button>
          ))}
        </div>
      )}
      {!!reused.length && (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span>复用已有任务</span>
          {reused.map((target) => (
            <Button
              key={target.id}
              variant="outline"
              size="sm"
              aria-label={`查看复用任务 ${target.name}`}
              onClick={() => onSelectTask(target.id)}
            >
              {target.name}
            </Button>
          ))}
        </div>
      )}
      {task && (
        <TaskActions
          groups={[
            {
              task_id: task.id,
              parent_id: task.parent_id,
              name: task.name,
              actions,
            },
          ]}
          notices={task.notices}
          readOnly={readOnly || disconnected}
        />
      )}
    </div>
  );
}

/** The caller keys this reader by Task, so a changed request cannot retain its previous feed. */
export function RequestFeedback(props: Props) {
  const feed = useTaskObservation(props.call.id);
  return <TaskFeedback {...props} feed={feed} />;
}
