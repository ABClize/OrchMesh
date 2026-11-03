import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { FeedNotice } from "./Feedback";
import { TaskQuestions } from "./TaskQuestions";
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
  const error = task?.error || call.error;
  const questions = !!task?.questions.length;
  if (
    !error &&
    !questions &&
    !waiting.length &&
    !["error", "reconnecting"].includes(feed.connection)
  )
    return null;
  return (
    <div className="request-feedback">
      <FeedNotice {...feed} />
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
      {task && questions && <TaskQuestions task={task} readOnly={readOnly} />}
    </div>
  );
}

/** The caller keys this reader by Task, so a changed request cannot retain its previous feed. */
export function RequestFeedback(props: Props) {
  const feed = useTaskObservation(props.call.id);
  return <TaskFeedback {...props} feed={feed} />;
}
