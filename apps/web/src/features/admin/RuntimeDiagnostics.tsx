import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, RefreshCw } from "lucide-react";
import { LoadingNotice } from "@/components/loading-notice";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ButtonGroup } from "@/components/ui/button-group";
import { Input } from "@/components/ui/input";
import { activityLabel } from "@/features/observation/model";
import type { components } from "@/lib/api-schema";
import { platformRequest } from "@/lib/platform";
import { AdminPagination } from "./AdminPagination";

type RuntimePage = components["schemas"]["RuntimePage"];
type Diagnostic = RuntimePage["items"][number];

const severity = {
  normal: ["一致", "success"],
  notice: ["提示", "info"],
  warning: ["需排查", "warning"],
  unavailable: ["无法核对", "secondary"],
} as const;
const pendingNames: Record<string, string> = {
  question: "提问",
  approval: "审批",
  review: "核实操作",
  wait: "等待任务",
  join: "子任务收尾",
};
const operations = {
  none: "无待核实操作",
  pending: "等待回执",
  unknown: "结果未知",
  acknowledged: "已知悉，结果仍未知",
};
const sandboxes = {
  none: "无活动绑定",
  bound: "已绑定",
  closing: "退出待确认",
};

function timestamp(value: string) {
  return (
    <time dateTime={value}>{new Date(value).toLocaleString("zh-CN")}</time>
  );
}

function DiagnosticRow({
  item,
  available,
}: {
  item: Diagnostic;
  available: boolean;
}) {
  const [label, variant] = severity[item.severity];
  const pending = Object.entries(item.pending)
    .map(([key, count]) => `${pendingNames[key] ?? key} × ${count}`)
    .join(" · ");
  function workflow(label: string, check: Diagnostic["execution"]) {
    return (
      <div key={check?.id} className="flex flex-wrap gap-x-3 gap-y-1">
        <dt className="text-muted-foreground">{label}</dt>
        <dd className="flex min-w-0 flex-wrap gap-x-3 [overflow-wrap:anywhere]">
          {!available ? (
            "查询不可用"
          ) : !check ? (
            "未查到记录"
          ) : (
            <>
              <code>{check.status}</code>
              <code>{check.id}</code>
              {check.app_version && <code>{check.app_version}</code>}
              {check.updated_at && (
                <span>更新于 {timestamp(check.updated_at)}</span>
              )}
            </>
          )}
        </dd>
      </div>
    );
  }
  return (
    <details className="group">
      <summary className="flex cursor-pointer list-none items-start gap-2 p-3 hover:bg-muted focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring sm:p-4">
        <ChevronRight
          aria-hidden
          className="mt-0.5 size-4 shrink-0 text-muted-foreground group-open:rotate-90"
        />
        <span className="grid min-w-0 flex-1 gap-x-4 gap-y-1 lg:grid-cols-[10rem_1fr]">
          <span className="flex gap-2">
            <Badge variant={variant}>{label}</Badge>
            {activityLabel(item.status)}
          </span>
          <span className="min-w-0 [overflow-wrap:anywhere]">
            {item.summary}
          </span>
          <code className="break-all text-xs text-muted-foreground lg:col-span-2">
            {item.task_id}
          </code>
        </span>
      </summary>
      <dl className="space-y-2 bg-muted/40 px-4 py-3 text-sm sm:pl-10">
        {workflow("DBOS 执行", item.execution)}
        {item.closing.map((check) => workflow("DBOS 停止", check))}
        {Object.entries({
          任务创建: timestamp(item.created_at),
          待办: pending || "无",
          操作: operations[item.operation],
          沙盒: sandboxes[item.sandbox],
          本机模型运行: item.model_active ? "已占用名额" : "未占用名额",
        }).map(([name, value]) => (
          <div key={name} className="flex flex-wrap gap-x-3">
            <dt className="text-muted-foreground">{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

export function RuntimeDiagnostics() {
  const [draft, setDraft] = useState("");
  const [filters, setFilters] = useState({
    scope: "active",
    offset: 0,
    id: "",
  });
  const { scope, offset, id } = filters;
  function show(scope: string, id = "") {
    setDraft(id);
    setFilters({ scope, offset: 0, id });
  }
  const query = useQuery({
    queryKey: ["admin", "runtime", filters],
    refetchOnReconnect: false,
    queryFn: ({ signal }) => {
      const params = new URLSearchParams({ scope, offset: String(offset) });
      if (id) params.set("task_id", id);
      return platformRequest<RuntimePage>(
        `/admin/runtime?${params}`,
        "GET",
        undefined,
        signal,
      );
    },
  });
  const data = query.data;
  return (
    <div className="mx-auto w-full max-w-6xl space-y-4 p-4 text-sm sm:p-6">
      <div className="flex items-center justify-between gap-2">
        <h1 className="text-xl font-semibold">运行诊断</h1>
        <Button
          variant="outline"
          size="sm"
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
        >
          <RefreshCw className="size-4" />
          {query.isFetching ? "核对中" : "刷新"}
        </Button>
      </div>
      <p className="text-muted-foreground">
        只读核对任务和 DBOS 工作流。展开可查看待办、回执与沙盒状态。
      </p>
      <div className="flex flex-wrap gap-3">
        <ButtonGroup aria-label="任务范围">
          {[
            ["active", "未结束"],
            ["all", "全部"],
          ].map(([value, label]) => (
            <Button
              key={value}
              aria-pressed={scope === value}
              variant={scope === value ? "selected" : "outline"}
              onClick={() => show(value)}
            >
              {label}
            </Button>
          ))}
        </ButtonGroup>
        <form
          role="search"
          className="flex min-w-0 flex-1 basis-72 gap-2 sm:max-w-md"
          onSubmit={(event) => {
            event.preventDefault();
            if (draft.trim()) show("all", draft.trim());
          }}
        >
          <Input
            aria-label="完整任务编号"
            placeholder="输入完整任务编号"
            maxLength={64}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
          />
          <Button type="submit" variant="outline" disabled={!draft.trim()}>
            查询
          </Button>
        </form>
      </div>
      {id && (
        <Button
          variant="secondary"
          size="sm"
          aria-label="清除编号筛选"
          className="max-w-full"
          onClick={() => show(scope)}
        >
          <code className="truncate">{id}</code> ×
        </Button>
      )}
      {query.isError ? (
        <p role="alert" className="text-destructive">
          诊断查询失败，请刷新。
        </p>
      ) : !data ? (
        <LoadingNotice label="正在核对运行状态…" />
      ) : (
        <>
          <p role="status" className="text-muted-foreground">
            核对时间 {timestamp(data.checked_at)}
          </p>
          {!data.dbos_available && (
            <p role="alert" className="text-warning">
              DBOS 查询暂不可用，仅显示已读取的任务记录。
            </p>
          )}
          {data.items.length > 0 ? (
            <div className="divide-y rounded-xl border bg-card">
              {data.items.map((item) => (
                <DiagnosticRow
                  key={item.task_id}
                  item={item}
                  available={data.dbos_available}
                />
              ))}
            </div>
          ) : (
            <p>
              {offset
                ? "本页已无记录。"
                : id
                  ? "未查到此任务。"
                  : scope === "active"
                    ? "当前没有未结束的任务。"
                    : "暂无任务记录。"}
            </p>
          )}
          {offset && !data.items.length ? (
            <Button variant="outline" onClick={() => show(scope, id)}>
              返回第一页
            </Button>
          ) : (
            <AdminPagination
              compact
              total={data.total}
              offset={offset}
              count={data.items.length}
              pending={query.isFetching}
              failed={false}
              onOffset={(offset) => setFilters({ ...filters, offset })}
            />
          )}
        </>
      )}
    </div>
  );
}
