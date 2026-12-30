import { useState } from "react";
import { ShieldQuestion, TriangleAlert } from "lucide-react";
import { QuestionCard } from "@/features/chat/QuestionCard";
import type { components } from "@/lib/api-schema";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { toolLabel } from "@/lib/toolLabels";
import { platformRequest } from "@/lib/platform";
import { formatTime, type HumanAction, type HumanAnswer } from "./model";

type Notice = components["schemas"]["OperationNotice"];
type Group = components["schemas"]["TaskActions"];
type Submit = (answer: HumanAnswer) => Promise<void>;

function Approval({
  action,
  name,
  submit,
  disabled,
}: {
  action: Extract<HumanAction, { kind: "approval" }>;
  name: string;
  submit: Submit;
  disabled: boolean;
}) {
  const [reason, setReason] = useState("");
  return (
    <>
      <p className="flex items-center gap-2 font-medium">
        <ShieldQuestion className="size-4 shrink-0" />
        {name} 请求调用外部 MCP 工具
      </p>
      <dl className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
        <dt className="text-muted-foreground">连接</dt>
        <dd>
          <bdi>{action.connection}</bdi>
        </dd>
        <dt className="text-muted-foreground">目标主机</dt>
        <dd>
          <bdi>{action.host}</bdi>
        </dd>
        <dt className="text-muted-foreground">工具</dt>
        <dd>
          <code dir="ltr">{action.tool}</code>
        </dd>
      </dl>
      <pre
        aria-label="本次调用参数"
        dir="ltr"
        tabIndex={0}
        className="max-h-56 min-w-0 overflow-auto rounded-lg bg-muted p-3 text-xs whitespace-pre-wrap"
      >
        {action.arguments}
      </pre>
      <p className="text-muted-foreground">
        请核对目标和参数。仅授权本次调用，修改参数需重新审批。
      </p>
      <Textarea
        aria-label="拒绝原因（可选）"
        placeholder="拒绝原因（可选）"
        maxLength={1000}
        value={reason}
        disabled={disabled}
        onChange={(event) => setReason(event.target.value)}
      />
      {!!reason.trim() && (
        <p className="text-xs text-muted-foreground">
          如果这是协作任务，附上拒绝原因会停止向其他分支共享这项工作及上级任务的成果。
        </p>
      )}
      <div className="flex flex-wrap justify-end gap-2">
        <Button
          variant="outline"
          size="sm"
          disabled={disabled}
          onClick={() =>
            void submit({
              kind: "approval",
              approved: false,
              reason: reason.trim() || undefined,
            })
          }
        >
          拒绝
        </Button>
        <Button
          size="sm"
          disabled={disabled || !!reason.trim()}
          onClick={() => void submit({ kind: "approval", approved: true })}
        >
          允许这一次
        </Button>
      </div>
    </>
  );
}

function OperationSummary({
  item,
}: {
  item: Pick<Notice, "name" | "tool" | "operation_id"> & Partial<Notice>;
}) {
  return (
    <>
      <p className="flex items-start gap-2 font-medium">
        <TriangleAlert className="mt-0.5 size-4 shrink-0 text-amber-600" />
        {item.receipt_recorded
          ? `${item.name} 已停止，已收到「${toolLabel(item.tool)}」的回执。`
          : `${item.name} 无法确认「${toolLabel(item.tool)}」是否已经执行完成。`}
      </p>
      <p className="text-xs text-muted-foreground">
        {item.registered_at != null && <>{formatTime(item.registered_at)} · </>}
        操作编号 <code>{item.operation_id}</code>
      </p>
      <p className="text-muted-foreground">
        {item.receipt_recorded
          ? "停止任务不会撤回已发出的请求。"
          : item.acknowledged && "你已知晓，结果仍未知。"}
        请先在目标系统核实执行记录，避免重复操作。
      </p>
    </>
  );
}

function ActionCard({
  taskId,
  name,
  action,
  readOnly,
  notice,
}: {
  taskId: string;
  name: string;
  action: HumanAction;
  readOnly: boolean;
  notice?: Notice;
}) {
  const [pending, setPending] = useState(false);
  const [accepted, setAccepted] = useState(false);
  const [error, setError] = useState("");
  const disabled = readOnly || pending || accepted;
  async function submit(answer: HumanAnswer) {
    if (disabled) return;
    setPending(true);
    setError("");
    try {
      await platformRequest(
        `/tasks/${encodeURIComponent(taskId)}/answers`,
        "POST",
        {
          pause_id: action.pause_id,
          call_id: action.call_id,
          answer,
        } satisfies components["schemas"]["ActionAnswer"],
      );
      setAccepted(true);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setPending(false);
    }
  }
  return (
    <section
      className="flex min-w-0 flex-col gap-3 rounded-xl border bg-background p-3 text-sm [overflow-wrap:anywhere]"
      aria-label={
        action.kind === "review"
          ? "核实操作结果"
          : action.kind === "workflow_review"
            ? "人工复核"
            : action.kind === "approval"
              ? "审批本次操作"
              : undefined
      }
    >
      {action.kind === "question" && (
        <QuestionCard
          request={{
            id: JSON.stringify([taskId, action.pause_id, action.call_id]),
            questions: action.questions,
            shared: action.shared,
          }}
          actor={name}
          disabled={disabled}
          act={submit}
        />
      )}
      {action.kind === "workflow_review" && (
        <>
          <p className="font-medium">人工复核 · {action.title}</p>
          {action.instruction && <p>{action.instruction}</p>}
          {Object.entries(action.context ?? {}).map(([key, value]) => (
            <div key={key} className="rounded-lg border px-3 py-2">
              <div className="text-xs text-muted-foreground">{key}</div>
              <p className="whitespace-pre-wrap">{String(value)}</p>
            </div>
          ))}
          <pre
            className="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-muted p-3 text-sm"
            tabIndex={0}
            aria-label="待复核内容"
          >
            {action.report}
          </pre>
          <p className="text-xs text-muted-foreground">
            由你确认本次内容。拒绝将终止流程。通过仅允许流程继续，不授予工具权限。
          </p>
          <div className="flex flex-wrap justify-end gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={disabled}
              onClick={() => void submit({ kind: "approval", approved: false })}
            >
              拒绝并终止
            </Button>
            <Button
              size="sm"
              disabled={disabled}
              onClick={() => void submit({ kind: "approval", approved: true })}
            >
              通过复核
            </Button>
          </div>
        </>
      )}
      {action.kind === "approval" && (
        <Approval
          action={action}
          name={name}
          submit={submit}
          disabled={disabled}
        />
      )}
      {action.kind === "review" && (
        <>
          <OperationSummary item={notice ?? { ...action, name }} />
          <Button
            size="sm"
            className="self-start"
            disabled={disabled}
            onClick={() => void submit({ kind: "review", acknowledge: true })}
          >
            我已知晓，继续任务
          </Button>
        </>
      )}
      {action.kind !== "review" && (
        <p className="text-xs text-muted-foreground">
          截止至{" "}
          <time dateTime={new Date(action.deadline).toISOString()}>
            {formatTime(action.deadline)}
          </time>
          {action.kind === "approval" || action.kind === "workflow_review"
            ? "，逾期自动拒绝"
            : "，逾期任务将结束"}
        </p>
      )}
      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      {accepted && (
        <p role="status" className="text-sm text-muted-foreground">
          {action.kind === "question"
            ? "回答已提交，等待任务更新。"
            : "决定已提交，等待任务更新。"}
        </p>
      )}
      {readOnly && (
        <p className="text-sm text-muted-foreground">
          当前仅供查看，不能提交。
        </p>
      )}
    </section>
  );
}

// Only the authoritative pending list contains actionable records.
// Task and pause must both match even when the model reuses a tool call ID.
export function TaskActions({
  groups = [],
  notices = [],
  readOnly,
}: {
  groups?: Group[];
  notices?: Notice[];
  readOnly: boolean;
}) {
  const outstanding = new Map(
    notices.map((item) => [
      JSON.stringify([item.task_id, item.operation_id]),
      item,
    ]),
  );
  const actions = groups.flatMap(({ task_id, name, actions }) =>
    actions.map((action) => {
      const key =
        action.kind === "review"
          ? JSON.stringify([task_id, action.operation_id])
          : "";
      const notice = outstanding.get(key);
      if (notice) outstanding.delete(key);
      return (
        <ActionCard
          key={JSON.stringify([task_id, action.pause_id, action.call_id])}
          taskId={task_id}
          name={name}
          action={action}
          notice={notice}
          readOnly={readOnly}
        />
      );
    }),
  );
  return (
    <div className="flex min-w-0 flex-col gap-3 empty:hidden">
      {actions}
      {[...outstanding].map(([key, item]) => (
        <Alert key={key} className="min-w-0 gap-2 [overflow-wrap:anywhere]">
          <OperationSummary item={item} />
        </Alert>
      ))}
    </div>
  );
}
