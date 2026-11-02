import { requestNavigation } from "@/lib/unsavedChanges";
import { AdminAgentEditor } from "./AdminAgentEditor";
import { emptyFilters, type Filters } from "./ListFilters";
import {
  AdminDataTable,
  type ListSection,
  type ListPage,
} from "./AdminDataTable";
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Bot,
  BookOpen,
  Gauge,
  Settings2,
  Users,
  ListChecks,
  RefreshCw,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { platformRequest } from "@/lib/platform";
import { ModelSettings } from "@/features/models/ModelSettings";
import { PromptSettings } from "@/features/settings/PromptSettings";
import { SkillLibrary } from "@/features/skills/SkillLibrary";
import { TaskReview } from "./TaskReview";
import { DeleteRecordsDialog, type DeletionKind } from "./DeleteRecordsDialog";
import type { Row, Overview } from "./types";

const sections = [
  ["overview", "概览", Gauge],
  ["users", "用户", Users],
  ["tasks", "任务", ListChecks],
  ["agents", "智能体", Bot],
  ["models", "模型配置", Settings2],
  ["prompts", "提示词", Settings2],
  ["skills", "技能管理", BookOpen],
  ["health", "运行状态", Activity],
] as const;
type Section = (typeof sections)[number][0];
const statuses: Record<string, string> = {
  queued: "排队中",
  running: "执行中",
  waiting: "等待中",
  completed: "已完成",
  failed: "失败",
  stopped: "已停止",
};
export function AdminPanel() {
  const [section, setSection] = useState<Section>("overview");
  const [views, setViews] = useState<
    Partial<Record<Section, { offset: number; filters: Filters }>>
  >({});
  const { offset, filters } = views[section] ?? {
    offset: 0,
    filters: emptyFilters,
  };
  const [editing, setEditing] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<{
    kind: DeletionKind;
    rows: Row[];
    clear: () => void;
    returnFocus?: HTMLElement;
  } | null>(null);
  const query = useQueryClient();
  function setOffset(value: number) {
    setViews((previous) => ({
      ...previous,
      [section]: { offset: value, filters },
    }));
  }
  function setFilters(value: Filters) {
    setViews((previous) => ({
      ...previous,
      [section]: { offset: 0, filters: value },
    }));
  }
  function drill(next: Section, filters: Filters = emptyFilters) {
    navigate(next, filters);
  }
  function changeFilters(next: typeof filters) {
    setFilters(next);
  }

  const [task, setTask] = useState<Row | null>(null);
  const overview = useQuery({
    queryKey: ["admin", "overview"],
    queryFn: () => platformRequest<Overview>("/admin/overview"),
    refetchInterval: 15000,
  });
  const list = useQuery({
    queryKey: ["admin", section, offset, filters],
    enabled: ["users", "tasks", "agents"].includes(section),
    queryFn: ({ signal }) =>
      platformRequest<{ total: number; items: Row[] }>(
        `/admin/${section}?${new URLSearchParams(Object.entries({ offset: String(offset), ...filters }).filter(([key, value]) => value !== "" && !key.endsWith("_label")))}`,
        "GET",
        undefined,
        signal,
      ),
    refetchInterval: section === "tasks" ? 15000 : false,
  });
  function navigate(next: Section, nextFilters?: Filters) {
    requestNavigation(() => {
      if (nextFilters) {
        setViews((previous) => ({
          ...previous,
          [next]: { offset: 0, filters: nextFilters },
        }));
      }
      setSection(next);
      setTask(null);
      setEditing(null);
    });
  }
  return (
    <div className="flex min-h-0 flex-1 overflow-hidden">
      <nav
        aria-label="管理后台"
        className="flex w-56 shrink-0 flex-col gap-1 border-r bg-sidebar p-3"
      >
        <p className="px-3 py-3 text-xs font-medium text-muted-foreground">
          平台管理
        </p>
        {sections.map(([key, label, Icon]) => (
          <Button
            key={key}
            variant={section === key ? "secondary" : "ghost"}
            className="justify-start"
            onClick={() => navigate(key)}
          >
            <Icon className="size-4" />
            {label}
          </Button>
        ))}
      </nav>
      <section
        className="flex min-w-0 flex-1 flex-col overflow-auto"
        aria-label={sections.find(([key]) => key === section)?.[1]}
      >
        {section === "models" ? (
          <ModelSettings />
        ) : section === "prompts" ? (
          <PromptSettings />
        ) : section === "skills" ? (
          <SkillLibrary />
        ) : (
          <div className="mx-auto w-full max-w-6xl p-6">
            <div className="mb-6 flex items-center justify-between">
              <div>
                <h1 className="text-xl font-semibold">
                  {sections.find(([key]) => key === section)?.[1]}
                </h1>
                <p className="mt-2 text-sm text-muted-foreground">
                  {section === "users"
                    ? "查看平台账户与当前权限。"
                    : section === "tasks"
                      ? "查看任务执行详情，或删除已结束的任务管理记录。"
                      : section === "agents"
                        ? "管理智能体，或删除不再使用的智能体；已删除记录可通过状态筛选查看。"
                        : "选择统计项，查看对应记录。"}
                </p>
              </div>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  void overview.refetch();
                  if (["users", "tasks", "agents"].includes(section))
                    void list.refetch();
                }}
              >
                <RefreshCw className="size-4" />
                刷新
              </Button>
            </div>
            {(overview.error || list.error) && (
              <p role="alert" className="mb-4 text-destructive">
                {(overview.error || list.error)?.message}
              </p>
            )}
            {(section === "overview" || section === "health") &&
              (overview.isPending ? (
                <p>正在加载…</p>
              ) : (
                overview.data && (
                  <>
                    {section === "overview" && (
                      <div className="grid grid-cols-4 gap-4">
                        {[
                          ["users", "用户"],
                          ["agents", "智能体"],
                          ["skills", "技能"],
                          ["tasks", "任务"],
                        ].map(([key, label]) => (
                          <button
                            key={key}
                            onClick={() => drill(key as Section)}
                            className="rounded-xl border bg-card p-5 text-left transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring"
                            aria-label={`查看${label}`}
                          >
                            <p className="text-sm text-muted-foreground">
                              {label}
                            </p>
                            <p className="mt-3 text-3xl font-semibold tabular-nums">
                              {overview.data.counts[key]}
                            </p>
                          </button>
                        ))}
                      </div>
                    )}
                    <h2 className="mb-3 mt-8 font-medium">任务状态</h2>
                    <div className="divide-y rounded-xl border">
                      {Object.entries(overview.data.statuses).map(
                        ([key, count]) => (
                          <button
                            key={key}
                            onClick={() =>
                              drill("tasks", { ...emptyFilters, status: key })
                            }
                            className="flex w-full items-center justify-between px-5 py-3 text-left transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring"
                            aria-label={`查看${statuses[key] ?? key}任务`}
                          >
                            <span>{statuses[key] ?? key}</span>
                            <span className="tabular-nums">
                              {count}{" "}
                              <span
                                aria-hidden="true"
                                className="ml-3 text-muted-foreground"
                              >
                                ›
                              </span>
                            </span>
                          </button>
                        ),
                      )}
                      {!Object.keys(overview.data.statuses).length && (
                        <p className="p-5 text-muted-foreground">
                          还没有任务。
                        </p>
                      )}
                    </div>
                    {section === "health" && (
                      <>
                        <button
                          className="mt-6 w-full rounded-xl border p-5 text-left transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring"
                          onClick={() =>
                            drill("tasks", {
                              ...emptyFilters,
                              worker: "attached",
                            })
                          }
                        >
                          <h2 className="font-medium">当前执行任务</h2>
                          <p className="mt-2">
                            {overview.data.attached_workers} 个任务{" "}
                            <span className="ml-3 text-sm text-muted-foreground">
                              查看明细 ›
                            </span>
                          </p>
                        </button>
                        <div className="mt-4 flex gap-3">
                          <Button
                            variant="outline"
                            onClick={() => navigate("models")}
                          >
                            前往模型配置
                          </Button>
                          <Button
                            variant="outline"
                            onClick={() => {
                              drill("tasks", {
                                ...emptyFilters,
                                status: "failed",
                              });
                            }}
                          >
                            查看失败任务
                          </Button>
                        </div>
                      </>
                    )}
                  </>
                )
              ))}
            {["users", "tasks", "agents"].includes(section) && (
              <AdminDataTable
                key={section}
                section={section as ListSection}
                page={list.data}
                pending={list.isPending}
                failed={list.isError}
                offset={offset}
                filters={filters}
                onOffset={setOffset}
                onFilters={changeFilters}
                onOpen={(row) =>
                  requestNavigation(() =>
                    section === "agents" ? setEditing(row.id) : setTask(row),
                  )
                }
                onTasks={(row) =>
                  drill("tasks", {
                    ...emptyFilters,
                    ...(section === "agents"
                      ? {
                          agent_id: row.id,
                          agent_label: `${row.name} · ${row.id.slice(0, 8)}`,
                        }
                      : { owner_id: row.id, owner_label: row.email ?? "" }),
                  })
                }
                onAgents={(row) =>
                  drill("agents", {
                    ...emptyFilters,
                    owner_id: row.id,
                    owner_label: row.email ?? "",
                  })
                }
                onDelete={(rows, clear, returnFocus) =>
                  setDeleting({
                    kind: section === "agents" ? "agents" : "tasks",
                    rows,
                    clear,
                    returnFocus,
                  })
                }
              />
            )}
          </div>
        )}
      </section>
      {editing && (
        <AdminAgentEditor
          key={editing}
          id={editing}
          presentation="sheet"
          onClose={() => setEditing(null)}
        />
      )}
      {task && (
        <TaskReview key={task.id} task={task} onBack={() => setTask(null)} />
      )}
      {deleting && (
        <DeleteRecordsDialog
          kind={deleting.kind}
          rows={deleting.rows}
          returnFocus={deleting.returnFocus}
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            deleting.clear();
            setDeleting(null);
            const refreshed = query.getQueryData<ListPage>([
              "admin",
              section,
              offset,
              filters,
            ]);
            if (refreshed && offset >= refreshed.total)
              setOffset(Math.max(0, Math.ceil(refreshed.total / 50) - 1) * 50);
          }}
        />
      )}
    </div>
  );
}
