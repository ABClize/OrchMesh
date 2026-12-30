import { lazy, Suspense, useState, useRef } from "react";
import { createPortal } from "react-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  ArchiveRestore,
  Bot,
  Copy,
  FileUp,
  Plus,
  Workflow,
  ClipboardCheck,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { platformRequest } from "@/lib/platform";
import type { components } from "@/lib/api-schema";
import { McpAccess } from "../McpAccess";
import type { PublishedAgent } from "../catalog";
import { template } from "./templates";
import { LibraryPreferences } from "./LibraryPreferences";
import { TemplateGallery } from "./TemplateGallery";
import {
  directory,
  loadDraft,
  route,
  type Draft,
  type Listing,
} from "./documents";

const Studio = lazy(() => import("./Studio"));
export function Drafts({
  ownerId,
  agents,
  flows,
}: {
  ownerId: string;
  agents: PublishedAgent[];
  flows: components["schemas"]["WorkflowInfo"][];
}) {
  const query = useQuery({
    queryKey: ["agents", "draft-workflows", ownerId],
    queryFn: ({ signal }) =>
      platformRequest<Listing[]>(directory, "GET", undefined, signal),
  });
  const cache = useQueryClient();
  const [draft, open] = useState<Draft>();
  const [accessId, setAccessId] = useState<string>();
  const [error, warn] = useState("");
  const [archived, showArchived] = useState(false);
  const [retiring, setRetiring] = useState<Listing>();
  const [busy, setBusy] = useState(false);
  const [term, search] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const refresh = () => void cache.invalidateQueries({ queryKey: ["agents"] });
  async function act(action: () => Promise<Draft | Listing>, edit = true) {
    if (busy) return;
    setBusy(true);
    warn("");
    try {
      const doc = await action();
      if (edit && "graph" in doc) open(doc);
      if (!doc.archived) showArchived(false);
      refresh();
    } catch (e) {
      warn(e instanceof Error ? e.message : "无法打开工作流");
    } finally {
      setBusy(false);
    }
  }
  const create = (graph: unknown) =>
    platformRequest<Draft>(directory, "POST", graph);
  const rows = (query.data ?? []).filter(
    (row) =>
      row.archived === archived &&
      (row.name + " " + row.description)
        .toLocaleLowerCase()
        .includes(term.trim().toLocaleLowerCase()),
  );
  return (
    <section aria-label="我的工作流" className="space-y-3 pb-2">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="mr-auto font-medium">我的工作流</h2>
        <Button
          disabled={busy}
          variant="outline"
          size="sm"
          onClick={() => input.current?.click()}
        >
          <FileUp />
          导入 JSON
        </Button>
        <input
          ref={input}
          hidden
          type="file"
          accept=".json,application/json"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file)
              void act(async () => {
                if (file.size > 1024 * 1024)
                  throw Error("请选择小于 1 MB 的 OrchMesh 工作流文件。");
                let doc: unknown;
                try {
                  doc = JSON.parse(await file.text());
                } catch {
                  throw Error("无法解析 JSON 文件。");
                }
                return create(doc);
              });
          }}
        />
        <Button
          disabled={busy}
          size="sm"
          onClick={() => void act(() => create(template("empty")))}
        >
          <Plus />
          新建工作流
        </Button>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button
          disabled={busy}
          variant="outline"
          size="sm"
          onClick={() => void act(() => create(template("assistant")))}
        >
          <Bot />
          从智能体任务创建
        </Button>
        <Button
          disabled={busy}
          variant="outline"
          size="sm"
          onClick={() => void act(() => create(template("approval")))}
        >
          <ClipboardCheck />
          从金额分级复核创建
        </Button>
        <TemplateGallery
          busy={busy}
          onPick={(key) => void act(() => create(template(key)))}
        />
        {query.data?.some((row) => row.archived) && (
          <Button
            variant="ghost"
            className="ml-auto"
            size="sm"
            onClick={() => showArchived(!archived)}
          >
            {archived ? "查看未归档" : "已归档"}
          </Button>
        )}
      </div>
      {((query.data?.length ?? 0) > 3 || term) && (
        <Input
          aria-label="搜索工作流"
          placeholder="在我的工作流中搜索名称或描述"
          value={term}
          onChange={(e) => search(e.target.value)}
        />
      )}
      {(error || query.error) && (
        <p role="alert" className="text-sm text-destructive">
          {error || query.error?.message}
        </p>
      )}
      {rows.map((row) => {
        const flow = flows.find((f) => f.workflow_id === row.id);
        return (
          <article key={row.id} className="rounded-xl border px-4 py-3 text-sm">
            <div className="flex items-center gap-2">
              <Workflow size={18} className="shrink-0 text-muted-foreground" />
              <button
                disabled={busy || row.archived}
                className="min-w-0 flex-1 text-left hover:underline"
                onClick={() => void act(() => loadDraft(row.id))}
              >
                <strong className="block truncate">
                  {row.name || "未命名工作流"}
                </strong>
                <span className="block truncate text-xs text-muted-foreground">
                  {row.current_version
                    ? (!flow
                        ? "版本不兼容"
                        : !flow.available
                          ? "依赖不可用"
                          : "已发布") +
                      " · " +
                      row.current_version.slice(0, 8) +
                      (row.current_version !== row.candidate_id
                        ? " · 有新草稿"
                        : "")
                    : row.archived
                      ? "已归档"
                      : "草稿"}{" "}
                  · {new Date(row.updated_at).toLocaleString()}
                </span>
              </button>
              <Button
                disabled={busy}
                size="icon-sm"
                variant="ghost"
                aria-label={"复制" + row.name}
                title="创建副本"
                onClick={() =>
                  void act(async () => {
                    const { graph } = await loadDraft(row.id);
                    return create({
                      ...graph,
                      name: graph.name.slice(0, 95) + " 副本",
                    });
                  })
                }
              >
                <Copy />
              </Button>
              {row.current_version ? (
                <Button
                  disabled={busy}
                  size="sm"
                  variant="ghost"
                  aria-label={"下架" + row.name}
                  onClick={() => setRetiring(row)}
                >
                  下架
                </Button>
              ) : (
                <Button
                  disabled={busy}
                  size="icon-sm"
                  variant="ghost"
                  title={archived ? "恢复" : "归档"}
                  aria-label={(archived ? "恢复" : "归档") + row.name}
                  onClick={() =>
                    void act(
                      () =>
                        platformRequest<Listing>(
                          route(row.id) + "/archive",
                          "POST",
                          {
                            revision: row.revision,
                          },
                        ),
                      false,
                    )
                  }
                >
                  {archived ? <ArchiveRestore /> : <Archive />}
                </Button>
              )}
              {!archived && (
                <Button
                  disabled={busy}
                  variant="outline"
                  size="sm"
                  onClick={() => void act(() => loadDraft(row.id))}
                >
                  编辑
                </Button>
              )}
            </div>
            {row.description && (
              <p className="mt-2 line-clamp-2 text-muted-foreground">
                {row.description}
              </p>
            )}
            {flow?.tool_error && (
              <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs">
                <span className="text-muted-foreground">{flow.tool_error}</span>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      const doc = await loadDraft(row.id);
                      setAccessId(doc.id);
                      return doc;
                    })
                  }
                >
                  管理 MCP 工具授权
                </Button>
              </div>
            )}
            {flow?.bindings
              .filter((b) => b.needs_consent)
              .map((b) => (
                <div
                  key={b.node_id}
                  className="mt-2 flex items-center justify-between"
                >
                  {b.name} · {b.version_id.slice(0, 8)}
                  <McpAccess
                    pinned
                    agent={{
                      id: b.agent_id,
                      name: b.name,
                      published_version: b.version_id,
                    }}
                  />
                </div>
              ))}
            {flow?.previous_access?.map((b) => (
              <div
                className="mt-2 flex items-center justify-between"
                key={b.grant_id}
              >
                历史授权 · {b.name}
                <McpAccess
                  previousGrant={b.grant_id}
                  agent={{
                    id: b.agent_id,
                    name: b.name,
                    published_version: b.version_id,
                  }}
                />
              </div>
            ))}
          </article>
        );
      })}
      {query.data && !rows.length && (
        <p className="text-sm text-muted-foreground">
          {term
            ? "我的工作流中没有匹配项"
            : "从空白画布开始，或选择示例后修改、试跑和发布。仅本人可用。"}
        </p>
      )}
      {retiring && (
        <Dialog
          open
          onOpenChange={(value) => {
            if (!value) setRetiring(undefined);
          }}
        >
          <DialogContent>
            <DialogHeader>
              <DialogTitle>下架「{retiring.name}」？</DialogTitle>
              <DialogDescription>
                下架后不能发起新任务。已受理的任务和历史版本会保留。
              </DialogDescription>
            </DialogHeader>
            <DialogFooter>
              <Button variant="outline" onClick={() => setRetiring(undefined)}>
                取消
              </Button>
              <Button
                disabled={busy}
                onClick={() => {
                  setRetiring(undefined);
                  void act(
                    () =>
                      platformRequest<Listing>(
                        route(retiring.id) + "/unpublish",
                        "POST",
                        { revision: retiring.revision },
                      ),
                    false,
                  );
                }}
              >
                确认下架
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
      {draft &&
        createPortal(
          <Suspense
            fallback={
              <p
                role="status"
                className="fixed inset-0 z-40 grid place-content-center bg-background"
              >
                打开编排画布…
              </p>
            }
          >
            <LibraryPreferences ownerId={ownerId}>
              <Studio
                initial={draft}
                openAccess={draft.id === accessId}
                agents={agents}
                onExit={() => {
                  setAccessId(undefined);
                  open(undefined);
                  refresh();
                }}
              />
            </LibraryPreferences>
          </Suspense>,
          document.body,
        )}
    </section>
  );
}
