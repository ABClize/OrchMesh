import { requestNavigation } from "@/lib/unsavedChanges";
import { AdminAgentEditor } from "./AdminAgentEditor";
import { emptyFilters, type Filters } from "./ListFilters";
import {
  AdminDataTable,
  type ListSection,
  type ListPage,
} from "./AdminDataTable";
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, Gauge, Settings2, RefreshCw } from "lucide-react";
import { EntityIcon } from "@/components/entity-icon";
import { Button } from "@/components/ui/button";
import { platformRequest } from "@/lib/platform";
import { ModelSettings } from "@/features/models/ModelSettings";
import { PromptSettings } from "@/features/settings/PromptSettings";
import { SkillLibrary } from "@/features/skills/SkillLibrary";
import { DeleteRecordsDialog } from "./DeleteRecordsDialog";
import { RuntimeDiagnostics } from "./RuntimeDiagnostics";
import type { Row, Overview } from "./types";

const sections = [
  ["overview", "概览", <Gauge className="size-4" />],
  ["runtime", "运行诊断", <Activity className="size-4" />],
  ["users", "用户", <EntityIcon kind="users" />],
  ["agents", "智能体", <EntityIcon kind="agent" />],
  ["models", "模型配置", <EntityIcon kind="model" />],
  ["prompts", "提示词", <Settings2 className="size-4" />],
  ["skills", "技能管理", <EntityIcon kind="skill" />],
] as const;
export type AdminSection = (typeof sections)[number][0];
export function adminSection(destination: string) {
  return (
    sections.find(([key]) => destination === `admin/${key}`)?.[0] ?? "overview"
  );
}

export function AdminPanel({
  section,
  onSectionChange,
}: {
  section: AdminSection;
  onSectionChange: (section: AdminSection) => void;
}) {
  const [views, setViews] = useState<
    Partial<Record<AdminSection, { offset: number; filters: Filters }>>
  >({});
  const { offset, filters } = views[section] ?? {
    offset: 0,
    filters: emptyFilters,
  };
  const [editing, setEditing] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<{
    rows: Row[];
    clear: () => void;
    returnFocus?: HTMLElement;
  } | null>(null);
  useEffect(() => {
    setEditing(null);
    setDeleting(null);
  }, [section]);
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
  function drill(next: AdminSection, filters: Filters = emptyFilters) {
    navigate(next, filters);
  }
  function changeFilters(next: typeof filters) {
    setFilters(next);
  }

  const content = useRef<HTMLElement>(null);
  const overview = useQuery({
    queryKey: ["admin", "overview"],
    queryFn: () => platformRequest<Overview>("/admin/overview"),
    enabled: section !== "runtime",
    refetchInterval: 15000,
  });
  const list = useQuery({
    queryKey: ["admin", section, offset, filters],
    enabled: ["users", "agents"].includes(section),
    queryFn: ({ signal }) =>
      platformRequest<{ total: number; items: Row[] }>(
        `/admin/${section}?${new URLSearchParams(Object.entries({ offset: String(offset), ...filters }).filter(([key, value]) => value !== "" && !key.endsWith("_label")))}`,
        "GET",
        undefined,
        signal,
      ),
  });
  function navigate(next: AdminSection, nextFilters?: Filters) {
    requestNavigation(() => {
      if (nextFilters) {
        setViews((previous) => ({
          ...previous,
          [next]: { offset: 0, filters: nextFilters },
        }));
      }
      onSectionChange(next);
    });
  }
  return (
    <div className="flex min-h-0 flex-1 overflow-hidden">
      <nav
        aria-label="管理后台"
        className="flex min-h-0 w-14 shrink-0 flex-col gap-1 overflow-y-auto border-r bg-sidebar p-2 sm:w-56 sm:p-3"
      >
        <p className="hidden px-3 py-3 text-xs font-medium text-muted-foreground sm:block">
          平台管理
        </p>
        {sections.map(([key, label, icon]) => (
          <Button
            key={key}
            variant={section === key ? "selected" : "ghost"}
            aria-current={section === key ? "page" : undefined}
            className="justify-center px-0 sm:justify-start sm:px-4"
            aria-label={label}
            onClick={() => navigate(key)}
          >
            {icon}
            <span className="hidden sm:inline">{label}</span>
          </Button>
        ))}
      </nav>
      <section
        ref={content}
        data-admin-content
        tabIndex={-1}
        className="flex min-w-0 flex-1 flex-col overflow-auto"
        aria-label={sections.find(([key]) => key === section)?.[1]}
      >
        {section === "runtime" ? (
          <RuntimeDiagnostics />
        ) : section === "models" ? (
          <ModelSettings />
        ) : section === "prompts" ? (
          <PromptSettings />
        ) : section === "skills" ? (
          <SkillLibrary />
        ) : (
          <div className="mx-auto w-full max-w-6xl p-6">
            <div>
              <div className="mb-6 flex items-center justify-between">
                <div>
                  <h1 className="text-xl font-semibold">
                    {sections.find(([key]) => key === section)?.[1]}
                  </h1>
                  <p className="mt-2 text-sm text-muted-foreground">
                    {section === "users"
                      ? "查看平台账户与当前权限。"
                      : section === "agents"
                        ? "管理智能体，或删除不再使用的智能体；已删除记录可通过状态筛选查看。"
                        : "查看平台使用与运行情况。"}
                  </p>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    void overview.refetch();
                    if (["users", "agents"].includes(section))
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
              {section === "overview" &&
                (overview.isPending ? (
                  <p>正在加载…</p>
                ) : (
                  overview.data && (
                    <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                      {[
                        {
                          key: "users",
                          label: "用户",
                          destination: "users" as const,
                          kind: "users" as const,
                        },
                        {
                          key: "agents",
                          label: "智能体",
                          destination: "agents" as const,
                          kind: "agent" as const,
                        },
                        {
                          key: "skills",
                          label: "技能",
                          destination: "skills" as const,
                          kind: "skill" as const,
                        },
                      ].map(({ key, label, destination, kind }) => (
                        <button
                          key={key}
                          onClick={() => drill(destination)}
                          className="rounded-xl border bg-card p-5 text-left transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring"
                          aria-label={`查看${label}`}
                        >
                          <p className="flex items-center gap-2 text-sm text-muted-foreground">
                            <EntityIcon kind={kind} />
                            {label}
                          </p>
                          <p className="mt-3 text-3xl font-semibold tabular-nums">
                            {overview.data.counts[key]}
                          </p>
                        </button>
                      ))}
                    </div>
                  )
                ))}
              {["users", "agents"].includes(section) && (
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
                  onOpen={
                    section === "agents"
                      ? (row) => requestNavigation(() => setEditing(row.id))
                      : undefined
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
                      rows,
                      clear,
                      returnFocus,
                    })
                  }
                />
              )}
            </div>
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
      {deleting && (
        <DeleteRecordsDialog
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
