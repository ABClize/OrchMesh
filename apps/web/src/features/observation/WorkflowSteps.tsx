import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import type { TaskDetail } from "./model";

const statuses: Record<string, string> = {
  pending: "待执行",
  waiting: "等待子任务",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已停止",
  skipped: "已跳过",
};
const fields: Record<string, string> = {
  cups: "杯数",
  capacity: "每箱容量",
  warehouse: "仓库",
  boxes: "箱数",
  last_box_cups: "尾箱杯数",
  empty_slots: "空位",
  partial: "有空位",
  available_boxes: "可用箱数",
  sufficient: "库存充足",
  advice: "包装建议",
};

export function WorkflowSteps({
  task,
  onSelectTask,
}: {
  task: TaskDetail;
  onSelectTask: (id: string) => void;
}) {
  const steps = task.workflow_steps ?? [];
  return (
    <section
      aria-label="工作流执行记录"
      className="min-w-0 space-y-3 text-sm [overflow-wrap:anywhere]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-medium">{task.name}</h3>
        <span className="font-mono text-xs text-muted-foreground">
          {task.version_id}
        </span>
      </div>
      {task.result && (
        <p className="whitespace-pre-wrap rounded-lg bg-muted/60 p-3 leading-relaxed">
          {task.result}
        </p>
      )}
      {!steps.length && (
        <p className="text-muted-foreground">
          {task.finished_at
            ? "没有已提交的节点记录。"
            : "已受理，等待节点执行。"}
        </p>
      )}
      <ol className="divide-y rounded-lg border">
        {steps.map((step) => (
          <li key={step.id} className="space-y-2 p-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="mr-auto font-medium">{step.name}</span>
              {step.task_id && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => onSelectTask(step.task_id!)}
                >
                  查看子任务
                </Button>
              )}
              <Badge
                variant={step.status === "failed" ? "destructive" : "secondary"}
              >
                {statuses[step.status] ?? step.status}
              </Badge>
            </div>
            {step.output && (
              <dl className="flex flex-wrap gap-x-5 gap-y-1 text-xs">
                {Object.entries(step.output).map(([key, value]) => (
                  <div key={key} className="flex min-w-0 gap-2">
                    <dt className="shrink-0 text-muted-foreground">
                      {fields[key] ?? key}
                    </dt>
                    <dd className="whitespace-pre-wrap tabular-nums">
                      {typeof value === "boolean"
                        ? value
                          ? "是"
                          : "否"
                        : String(value)}
                    </dd>
                  </div>
                ))}
              </dl>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}
