import { Fragment, useState } from "react";
import {
  ReceiptFields,
  type Extraction,
  type TrialSample,
} from "./ReceiptFields";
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
  whole: "整图试跑",
  only: "仅测本节点",
  until: "运行到这里",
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
      (n.binding || n.operation === "mcp") &&
      (scope === "only" ? n === dest : !scopeIds || scopeIds.has(n.id)),
  );
  const local =
    scope === "only" && sample?.target === target && sample?.graph === graph
      ? sample
      : undefined;
  const fields = source ? resolvedInputs(graph, source) : [];
  const [data, set] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      Object.entries(
        previous?.inputs ?? (local ? { source: local.raw } : {}),
      ).map(([k, v]) => [k, String(v)]),
    ),
  );
  const merge = scope === "only" && dest?.operation === "merge";
  const packing =
    fields.some((f) => f.key === "cups") &&
    fields.some((f) => f.key === "capacity");
  return (
    <form
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        const inputs: Record<string, unknown> = {};
        for (const p of fields) {
          const value = data[p.key] ?? "";
          if (!value && merge) continue;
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
            whole: "使用当前草稿，在独立任务中执行所有命中的分支。",
            until: "只运行必需的上游和选中的节点，未命中时跳过。",
            only: "手动提供输入，跳过全部上游。",
          }[scope]
        }
        {merge && "只填写实际执行的一项。"}
      </p>
      {local && !previous && (
        <p className="text-xs text-primary">
          已填入 {local.origin} 的回执样例，仅用于本节点试跑。不会再次调用上游。
        </p>
      )}
      {!!external.length && (
        <div className="space-y-2 rounded-lg bg-muted p-2 text-xs leading-relaxed">
          <p>以下步骤可能产生费用或外部操作，只执行命中的分支。</p>
          {external.map((n) => (
            <div key={n.id}>
              <strong>{n.name}</strong> ·{" "}
              {n.tool ? n.tool.connection + " / " + n.tool.name : "智能体"}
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
      {replay && Object.keys(replay).length > 0 && (
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() =>
            set(
              Object.fromEntries(
                Object.entries(replay).map(([k, v]) => [k, String(v)]),
              ),
            )
          }
        >
          填入所选试跑的节点输入
        </Button>
      )}
      {packing && (
        <div className="flex items-center gap-1 text-xs">
          订单样例{" "}
          {["38", "36", "2"].map((c) => (
            <Button
              key={c}
              type="button"
              variant="outline"
              size="xs"
              onClick={() => set({ ...data, cups: c, capacity: "9" })}
            >
              {c} 杯
            </Button>
          ))}
        </div>
      )}
      {fields.map((p) => (
        <label key={p.key} className="block space-y-1">
          <span className="flex justify-between">
            <span>{p.label}</span>
            <span className="text-xs text-muted-foreground">
              {typeNames[p.type]}
            </span>
          </span>
          {scope === "only" && dest?.operation === "extract" ? (
            <Textarea
              aria-label={p.label}
              className="max-h-56 font-mono text-xs"
              required
              autoComplete="off"
              maxLength={4000}
              value={data[p.key] ?? ""}
              onChange={(e) => set({ ...data, [p.key]: e.target.value })}
            />
          ) : p.type === "boolean" ? (
            <NativeSelect
              aria-label={p.label}
              value={data[p.key] ?? ""}
              required
              onChange={(e) => set({ ...data, [p.key]: e.target.value })}
            >
              <option value="">请选择</option>
              <option value="true">是</option>
              <option value="false">否</option>
            </NativeSelect>
          ) : (
            <Input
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
              onChange={(e) => set({ ...data, [p.key]: e.target.value })}
            />
          )}
        </label>
      ))}
      <Button className="w-full" disabled={busy}>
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
          <dt className="text-muted-foreground">{key}</dt>
          <dd className="min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]">
            {typeof value === "boolean" ? (value ? "是" : "否") : String(value)}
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

function Child({ id }: { id: string }) {
  const detail = useDetail(id);
  return (
    <div className="space-y-2 rounded-lg border p-2 text-xs">
      <strong>
        助手子任务 ·{" "}
        {detail.data ? activityLabel(detail.data.status) : "读取中"}
      </strong>
      {detail.data?.workflow_skills?.map((s) => (
        <p key={s.revision}>
          {s.name} · {s.revision.slice(0, 8)} ·{" "}
          {s.read ? "已读取 SKILL.md" : "可用 · 未确认读取"}
        </p>
      ))}
      <p className="whitespace-pre-wrap">{detail.data?.prompt}</p>
      <p>
        {detail.data?.result || detail.data?.error || detail.error?.message}
      </p>
    </div>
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
                    (s) => s.id === request.target && s.status === "succeeded",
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
                  {new Date(r.created_at).toLocaleString()} · {scopes[r.scope]}{" "}
                  · {activityLabel(r.status)}
                </option>
              ))}
            </NativeSelect>
          </section>
        )}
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
              <Fields data={view.inputs} />
              <RunActions key={view.id} run={view} />
              {(detail?.result || view.result || detail?.error) && (
                <p className="rounded-lg bg-muted p-3 whitespace-pre-wrap [overflow-wrap:anywhere]">
                  {detail?.result || view.result || detail?.error}
                </p>
              )}
            </div>
            {detail?.workflow_steps?.map((s) => (
              <Fragment key={s.id}>
                <details className="border-t pt-3">
                  <summary className="cursor-pointer font-medium">
                    {s.name}{" "}
                    <span className="float-right text-xs text-muted-foreground">
                      {s.status === "skipped"
                        ? "已跳过"
                        : s.status === "pending"
                          ? "未执行"
                          : activityLabel(s.status)}
                    </span>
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
                          " · " +
                            (Date.parse(s.finished_at) -
                              Date.parse(s.started_at)) +
                            " ms"}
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
                    {s.task_id && <Child id={s.task_id} />}
                    {!old && (
                      <Button
                        variant="ghost"
                        size="xs"
                        onClick={() => onNode(s.id)}
                      >
                        检查节点
                        <ArrowRight />
                      </Button>
                    )}
                  </div>
                </details>
                {!old && onExtract && graph.nodes.length < 64 && (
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
