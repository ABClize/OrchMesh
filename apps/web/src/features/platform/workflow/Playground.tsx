import { Fragment, useState } from "react";
import type { components } from "@/lib/api-schema";
import { StepDuration } from "./StepDuration";
import {
  ReceiptFields,
  type Extraction,
  type TrialSample,
} from "./ReceiptFields";
import { FreezeButton, SampleList, useFrozenInputs } from "./FrozenSamples";
import { FixedValues } from "./ToolAccess";
import { useQuery, useMutation } from "@tanstack/react-query";
import { Play, ArrowRight, CircleCheck, Square, X } from "lucide-react";
import { platformRequest } from "@/lib/platform";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { TaskActions } from "@/features/observation/TaskActions";
import {
  reviewLabel,
  activityLabel,
  isActive,
  type TaskDetail,
} from "@/features/observation/model";
import { useTrialTasks } from "../TrialResult";
import { ancestors, resolvedInputs, typeNames, orderedEntries } from "./nodes";
import type { WorkflowGraph } from "./types";
import { route, type Draft, type Trial } from "./documents";

export type Target = { scope: Trial["scope"]; target?: string };
export const scopes = {
  whole: "完整试跑",
  only: "只试这一步",
  until: "从头跑到这一步",
};
export function useDetail(id?: string) {
  return useQuery({
    queryKey: ["workflow-detail", id],
    enabled: !!id,
    queryFn: ({ signal }) =>
      platformRequest<TaskDetail>("/tasks/" + id, "GET", undefined, signal),
    refetchInterval: (q) =>
      q.state.data && isActive(q.state.data.status) ? 1000 : false,
    staleTime: 0,
  });
}

function Arguments({
  graph,
  scope,
  target,
  previous,
  replay,
  sample,
  onAccess,
  submit,
  busy,
}: {
  graph: WorkflowGraph;
  previous?: Trial;
  replay?: Record<string, unknown> | null;
  sample?: TrialSample;
  onAccess: () => void;
  submit: (inputs: Record<string, unknown>) => void;
  busy: boolean;
} & Target) {
  const dest = graph.nodes.find((n) => n.id === target);
  const scopeIds =
    scope === "until" && target ? ancestors(graph, target) : undefined;
  const source =
    scope === "only"
      ? dest
      : graph.nodes.find(
          (n) => n.operation === "input" && (!scopeIds || scopeIds.has(n.id)),
        );
  const external = graph.nodes.filter(
    (n) =>
      (n.binding || n.operation === "mcp" || n.operation === "subflow") &&
      (scope === "only" ? n === dest : !scopeIds || scopeIds.has(n.id)),
  );
  const local =
    scope === "only" && sample?.target === target && sample?.graph === graph
      ? sample
      : undefined;
  const fields = source ? resolvedInputs(graph, source) : [];
  const frozen = useFrozenInputs(scope === "only" ? source : undefined, fields);
  const [manual, set] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      Object.entries(
        frozen.warnings.length
          ? {}
          : (previous?.inputs ?? (local ? { source: local.raw } : {})),
      ).map(([k, v]) => [k, String(v)]),
    ),
  );
  const merge = scope === "only" && dest?.operation === "merge";
  const pinnedBranch = merge && Object.keys(frozen.values).length > 0;
  const data: Record<string, string> = {
    ...(pinnedBranch ? {} : manual),
    ...frozen.values,
  };
  const invalidMerge =
    merge && fields.filter((p) => data[p.key]?.trim()).length !== 1;
  const replayable =
    replay && !pinnedBranch
      ? Object.fromEntries(
          fields
            .filter(
              (p) => Object.hasOwn(replay, p.key) && !frozen.origins[p.key],
            )
            .map((p) => [p.key, String(replay[p.key])]),
        )
      : {};
  return (
    <form
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (invalidMerge || busy) return;
        const inputs: Record<string, unknown> = {};
        for (const p of fields) {
          const value = data[p.key] ?? "";
          if (merge && !value.trim()) continue;
          inputs[p.key] =
            p.type === "integer" || p.type === "quantity"
              ? Number(value)
              : p.type === "boolean"
                ? value === "true"
                : value;
        }
        submit(inputs);
      }}
    >
      <h3 className="font-semibold">
        {scopes[scope]}
        {dest && " · " + dest.name}
      </h3>
      <p className="text-xs leading-relaxed text-muted-foreground">
        {
          {
            whole: "按当前草稿从头执行，条件不符合的步骤会跳过。",
            until: "重新执行所需的前面步骤，条件不符合时会跳过选中的步骤。",
            only: `会重新执行「${dest?.name}」，跳过前面的步骤。可用样例或自己填。`,
          }[scope]
        }
        {merge && "只填写实际执行的一项。"}
      </p>
      <SampleList scope={scope} used={frozen.used} />
      {scope === "only" &&
        dest?.operation === "human" &&
        fields.some((p) => p.key === "required") && (
          <p role="note" className="text-sm text-amber-700">
            这次只测试复核步骤。改动输入不会重新判断是否需要复核。要验证规则，请选「从头跑到这一步」。
          </p>
        )}
      {previous &&
        !frozen.warnings.length &&
        !pinnedBranch &&
        fields.some(
          (p) =>
            !frozen.origins[p.key] &&
            Object.hasOwn(previous.inputs ?? {}, p.key) &&
            manual[p.key] === String(previous.inputs[p.key]),
        ) && (
          <p className="text-xs text-muted-foreground">
            可编辑项默认沿用上次输入。点击「开始试跑」才会重新执行。
          </p>
        )}
      {frozen.warnings.map((w) => (
        <p key={w} className="text-xs text-amber-700">
          {w}
        </p>
      ))}
      {local &&
        !previous &&
        !frozen.origins.source &&
        !frozen.warnings.length && (
          <p className="text-xs text-primary">
            使用 {local.origin} 上次返回的数据，本次不会重新查询。
          </p>
        )}
      {!!external.length && (
        <div className="space-y-2 rounded-lg bg-muted p-2 text-xs leading-relaxed">
          <p>以下步骤可能产生费用或外部操作，只执行命中的分支。</p>
          {external.map((n) => (
            <div key={n.id}>
              <strong>{n.name}</strong> ·{" "}
              {n.tool
                ? n.tool.connection + " / " + n.tool.name
                : n.operation === "subflow"
                  ? "子工作流 " +
                    (n.subflow?.name ?? "") +
                    "（可能调用智能体或 MCP）"
                  : "智能体"}
              <FixedValues node={n} />
            </div>
          ))}
          {external.some((n) => n.operation === "mcp") && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onAccess}
            >
              核对 MCP 工具授权
            </Button>
          )}
        </div>
      )}
      {Object.keys(replayable).length > 0 && (
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => set(merge ? replayable : { ...manual, ...replayable })}
        >
          {Object.keys(frozen.values).length
            ? "用上次输入填入可编辑项"
            : "填入所选试跑的节点输入"}
        </Button>
      )}
      {fields.map((p) => (
        <label key={p.key} className="block space-y-1">
          <span className="flex justify-between">
            <span>{p.label}</span>
            <span className="text-xs text-muted-foreground">
              {typeNames[p.type]}
            </span>
          </span>
          {frozen.origins[p.key] && (
            <span className="block text-xs text-primary">
              使用样例 · {frozen.origins[p.key]}，取消使用后可编辑
            </span>
          )}
          {(scope === "only" && dest?.operation === "extract") ||
          (p.type === "text" && frozen.origins[p.key]) ? (
            <Textarea
              readOnly={!!frozen.origins[p.key]}
              aria-label={p.label}
              className="max-h-56 font-mono text-xs"
              required
              autoComplete="off"
              maxLength={4000}
              value={data[p.key] ?? ""}
              onChange={(e) => set({ ...manual, [p.key]: e.target.value })}
            />
          ) : p.type === "boolean" ? (
            <NativeSelect
              disabled={!!frozen.origins[p.key]}
              aria-label={p.label}
              value={data[p.key] ?? ""}
              required
              onChange={(e) => set({ ...manual, [p.key]: e.target.value })}
            >
              <option value="">请选择</option>
              <option value="true">是</option>
              <option value="false">否</option>
            </NativeSelect>
          ) : (
            <Input
              readOnly={!!frozen.origins[p.key] || pinnedBranch}
              aria-label={p.label}
              autoComplete="off"
              required={!merge}
              maxLength={4000}
              {...(p.type === "integer" || p.type === "quantity"
                ? {
                    type: "number",
                    step: 1,
                    min: p.type === "quantity" ? 1 : -1000000000,
                    max: 1000000000,
                  }
                : {})}
              value={data[p.key] ?? ""}
              onChange={(e) => set({ ...manual, [p.key]: e.target.value })}
            />
          )}
        </label>
      ))}
      <Button className="w-full" disabled={busy || invalidMerge}>
        <Play />
        {busy ? "提交中…" : "开始试跑"}
      </Button>
    </form>
  );
}

export function Fields({ data }: { data?: Record<string, unknown> | null }) {
  return (
    <dl className="space-y-1 text-xs">
      {orderedEntries(data).map(([key, value]) => (
        <div key={key} className="flex flex-wrap justify-between gap-x-2">
          <dt className="text-muted-foreground" title={key}>
            {key}
          </dt>
          <dd className="min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]">
            {typeof value === "boolean"
              ? value
                ? "是"
                : "否"
              : typeof value === "object"
                ? JSON.stringify(value, null, 2)
                : String(value)}
          </dd>
        </div>
      ))}
    </dl>
  );
}
function RunActions({ run }: { run: Trial }) {
  const tasks = useTrialTasks(run.conversation_id);
  const stop = useMutation({
    mutationFn: () =>
      platformRequest(
        "/conversations/" + run.conversation_id + "/stop",
        "POST",
        { task_id: run.id },
      ),
    onSuccess: () => void tasks.refetch(),
  });
  return (
    <>
      {tasks.running && tasks.root?.status !== "cancelling" && (
        <Button
          variant="outline"
          size="sm"
          disabled={stop.isPending || stop.isSuccess}
          onClick={() => stop.mutate()}
        >
          <Square />
          停止试跑
        </Button>
      )}
      {(stop.error || tasks.error) && (
        <p role="alert">{stop.error?.message || tasks.error?.message}</p>
      )}
      <TaskActions
        groups={tasks.groups}
        notices={tasks.notices}
        readOnly={tasks.root?.status === "cancelling"}
      />
    </>
  );
}

type Step = components["schemas"]["WorkflowStep"];

function ToolReceipts({ messages }: { messages: TaskDetail["messages"] }) {
  const replies = new Map(
    messages
      .filter((m) => m.role === "toolResult")
      .map((m) => [m.toolCallId, m.isError]),
  );
  return messages
    .filter((m) => m.role === "assistant" && Array.isArray(m.content))
    .flatMap((m) =>
      (m.content as { type: string; name?: string; id: string }[]).map(
        (call) => {
          if (
            call?.type !== "toolCall" ||
            typeof call.name !== "string" ||
            !call.name.startsWith("mcp__")
          )
            return null;
          return (
            <p key={call.id}>
              MCP · {call.name.slice(5).replace("__", " · ")} ·{" "}
              {!replies.has(call.id)
                ? "未见回执"
                : replies.get(call.id)
                  ? "调用出错"
                  : "已收到回执"}
            </p>
          );
        },
      ),
    );
}

function Child({ id, path }: { id: string; path: string[] }) {
  const detail = useDetail(id);
  const task = detail.data;
  const workflow = !!task?.workflow_id || !!task?.workflow_steps?.length;
  return (
    <div className="space-y-2 rounded-lg border p-2 text-xs">
      {detail.error && <p role="alert">{detail.error.message}</p>}
      <strong>
        {task
          ? (workflow ? "子工作流" : "助手子任务") +
            " · " +
            activityLabel(task.status)
          : detail.error
            ? null
            : "读取子任务…"}
      </strong>
      {task?.workflow_skills?.map((s) => (
        <p key={s.revision}>
          {s.name} · {s.revision.slice(0, 8)} ·{" "}
          {s.read ? "已读取 SKILL.md" : "可用 · 未确认读取"}
        </p>
      ))}
      {task?.messages && <ToolReceipts messages={task.messages} />}
      {task?.prompt && <p className="whitespace-pre-wrap">{task.prompt}</p>}
      {task?.workflow_steps?.map((step) => (
        <TrialStep key={step.id} step={step} path={[...path, id]} />
      ))}
      {(task?.result || task?.error) && (
        <p className="whitespace-pre-wrap">{task.result || task.error}</p>
      )}
    </div>
  );
}

function TrialStep({
  step: s,
  path,
  onNode,
}: {
  step: Step;
  path: string[];
  onNode?: (id: string) => void;
}) {
  const [expanded, show] = useState(false);
  return (
    <details
      className="border-t pt-3"
      open={s.status === "failed"}
      onToggle={(e) => {
        if (e.target === e.currentTarget) show(e.currentTarget.open);
      }}
    >
      <summary className="cursor-pointer font-medium [overflow-wrap:anywhere]">
        <span className="float-right flex items-center gap-2 text-xs text-muted-foreground">
          <StepDuration step={s} />
          <span
            className={s.status === "failed" ? "text-destructive" : undefined}
          >
            {reviewLabel(s) ??
              (s.status === "skipped"
                ? "已跳过"
                : s.status === "pending"
                  ? "未执行"
                  : activityLabel(s.status))}
          </span>
        </span>
        <span>{s.name}</span>
      </summary>
      <div className="mt-2 space-y-2 [overflow-wrap:anywhere]">
        {s.error && (
          <p role="alert" className="text-destructive">
            {s.error}
          </p>
        )}
        {s.started_at && (
          <p className="text-xs text-muted-foreground">
            {new Date(s.started_at).toLocaleTimeString()}
            {s.finished_at &&
              " – " + new Date(s.finished_at).toLocaleTimeString()}
          </p>
        )}
        {s.inputs && (
          <>
            <strong className="text-xs">输入</strong>
            <Fields data={s.inputs} />
          </>
        )}
        {s.output && (
          <>
            <strong className="text-xs">输出</strong>
            <Fields data={s.output} />
          </>
        )}
        {onNode && (
          <div className="flex flex-wrap gap-1">
            <FreezeButton step={s} />
            <Button variant="ghost" size="xs" onClick={() => onNode(s.id)}>
              检查节点
              <ArrowRight />
            </Button>
          </div>
        )}
        {expanded && s.task_id && !path.includes(s.task_id) && (
          <Child id={s.task_id} path={path} />
        )}
      </div>
    </details>
  );
}

export function Playground({
  doc,
  graph,
  runs,
  request,
  view,
  detail,
  busy,
  onSubmit,
  onView,
  onClose,
  onRepeat,
  onAccess,
  onNode,
  onExtract,
  sample,
  dirty,
}: {
  doc: Draft;
  graph: WorkflowGraph;
  runs: Trial[];
  request?: Target;
  view?: Trial;
  detail?: TaskDetail;
  busy: boolean;
  onSubmit: (inputs: Record<string, unknown>) => void;
  onView: (id: string) => void;
  onClose: () => void;
  onRepeat: (target: Target) => void;
  onAccess: () => void;
  onNode: (id: string) => void;
  onExtract?: (field: Extraction) => void;
  sample?: TrialSample;
  dirty: boolean;
}) {
  const old = dirty || view?.candidate_id !== doc.candidate_id;
  const business =
    !old &&
    graph.nodes.some(
      (n) =>
        n.operation === "agent" ||
        n.operation === "human" ||
        n.operation === "mcp",
    );
  const result = detail?.result || view?.result;
  const end =
    business && view?.scope === "whole"
      ? graph.nodes.find((n) => n.operation === "output")
      : undefined;
  const delivered =
    end &&
    detail?.workflow_steps?.find(
      (step) => step.id === end.id && step.status === "succeeded",
    )?.output;
  const plain =
    delivered && Object.keys(delivered).length === 1
      ? (delivered.advice ?? delivered.report)
      : undefined;
  const previous = runs.find(
    (r) =>
      r.candidate_id === doc.candidate_id &&
      !dirty &&
      r.scope === request?.scope &&
      (r.target ?? undefined) === request?.target,
  );
  return (
    <aside aria-label="试运行与日志" className="oms-panel">
      <header>
        <strong>{request ? "试运行" : "运行日志"}</strong>
        <Button
          size="icon-sm"
          aria-label="关闭试跑面板"
          variant="ghost"
          onClick={onClose}
        >
          <X />
        </Button>
      </header>
      <div className="space-y-4 overflow-auto p-4">
        {request && (
          <Arguments
            key={request.scope + (request.target ?? "")}
            graph={graph}
            {...request}
            busy={busy}
            previous={previous}
            sample={sample}
            onAccess={onAccess}
            replay={
              !old && request.scope === "only"
                ? detail?.workflow_steps?.find(
                    (s) =>
                      s.id === request.target &&
                      (s.status === "succeeded" || s.status === "failed") &&
                      s.private_to_caller === false,
                  )?.inputs
                : undefined
            }
            submit={onSubmit}
          />
        )}
        {!!runs.length && (
          <section className="space-y-2 border-t pt-3">
            <h3 className="text-xs text-muted-foreground">
              最近试跑 · {runs.length}
            </h3>
            <NativeSelect
              className="w-full"
              aria-label="查看试跑"
              value={request ? "" : (view?.id ?? "")}
              onChange={(e) => onView(e.target.value)}
            >
              <option disabled value="">
                选择记录
              </option>
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {new Date(r.created_at).toLocaleString()} · {r.id.slice(0, 8)}{" "}
                  · {scopes[r.scope]} · {activityLabel(r.status)}
                </option>
              ))}
            </NativeSelect>
          </section>
        )}
        {!request && <SampleList />}
        {!request && !view && (
          <p className="text-muted-foreground">还没有试跑记录。</p>
        )}
        {!request && view && (
          <>
            {old && (
              <p className="text-muted-foreground">
                历史试跑 · 与当前草稿分开显示
              </p>
            )}
            <div className="space-y-2">
              <div className="flex items-center gap-2">
                <strong>{activityLabel(detail?.status ?? view.status)}</strong>
                {detail?.status === "succeeded" && (
                  <CircleCheck size={16} className="text-emerald-600" />
                )}
                <Button
                  size="xs"
                  variant="outline"
                  className="ml-auto"
                  disabled={
                    !!view.target &&
                    !graph.nodes.some((n) => n.id === view.target)
                  }
                  onClick={() =>
                    onRepeat({
                      scope: view.scope,
                      target: view.target ?? undefined,
                    })
                  }
                >
                  再次试跑
                </Button>
              </div>
              {!old &&
                detail?.workflow_steps
                  ?.filter((s) => s.status === "failed")
                  .map((s) => (
                    <Button
                      key={s.id}
                      variant="outline"
                      size="sm"
                      className="w-full justify-start text-destructive"
                      aria-label={"定位失败节点 " + s.name}
                      onClick={() => onNode(s.id)}
                    >
                      <span className="truncate">定位失败节点 · {s.name}</span>
                      <ArrowRight />
                    </Button>
                  ))}
              <Fields data={view.inputs} />
              <RunActions key={view.id} run={view} />
              {(detail?.result || view.result || detail?.error) && (
                <p className="rounded-lg bg-muted p-3 whitespace-pre-wrap [overflow-wrap:anywhere]">
                  {typeof plain === "string" &&
                  (result === "advice · " + plain ||
                    result === "report · " + plain)
                    ? plain
                    : result || detail?.error}
                </p>
              )}
            </div>
            {detail?.workflow_steps?.map((s) => (
              <Fragment key={view.id + ":" + s.id}>
                <TrialStep
                  step={s}
                  path={[view.id]}
                  onNode={old ? undefined : onNode}
                />
                {!old &&
                  s.private_to_caller === false &&
                  onExtract &&
                  graph.nodes.length < 64 && (
                    <ReceiptFields
                      step={s}
                      source={graph.nodes.find((n) => n.id === s.id)}
                      add={onExtract}
                    />
                  )}
              </Fragment>
            ))}
          </>
        )}
      </div>
    </aside>
  );
}

export async function submitTrial(
  doc: Draft,
  request: Target,
  inputs: Record<string, unknown>,
  requestId: string,
) {
  return platformRequest<Trial>(route(doc.id) + "/trials", "POST", {
    ...request,
    revision: doc.revision,
    request_id: requestId,
    inputs,
  });
}
