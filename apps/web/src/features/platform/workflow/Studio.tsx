import { useState, useEffect, useRef, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  Undo2,
  Redo2,
  Lock,
  LockOpen,
  FileDown,
  History,
  Play,
  Check,
  ChevronDown,
  MoreHorizontal,
  Workflow,
  ListOrdered,
  TableProperties,
  Logs,
  Unplug,
  ShieldCheck,
  CloudCheck,
  Save,
  CircleHelp,
  AlertTriangle,
  X,
  ChevronRight,
  LoaderCircle,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
  DropdownMenuItem,
  DropdownMenuSeparator,
} from "@/components/ui/dropdown-menu";
import { platformRequest } from "@/lib/platform";
import { isActive } from "@/features/observation/model";
import type { PublishedAgent } from "../catalog";
import {
  route,
  exportGraph,
  type Draft,
  type Listing,
  type Trial,
} from "./documents";
import {
  WorkflowConnections,
  type ConnectionTarget,
} from "./WorkflowConnections";
import { ToolLibrary } from "./ToolAccess";
import { useDraft } from "./useDraft";
import { Canvas } from "./Canvas";
import { Inspector } from "./Inspector";
import { Outline } from "./Outline";
import { appendExtraction, type TrialSample } from "./ReceiptFields";
import { issues } from "./nodes";
import { Playground, useDetail, submitTrial, type Target } from "./Playground";
import { ReleaseDialog, type Modal } from "./ReleaseDialog";
import { FrozenSamples } from "./FrozenSamples";
import "./studio.css";

type Mode = "canvas" | "steps" | "fields";
type Panel = "logs" | "issues" | "config";
function Control({
  label,
  children,
  click,
  disabled,
  active,
}: {
  label: string;
  children: ReactNode;
  click: () => void;
  disabled?: boolean;
  active?: boolean;
}) {
  return (
    <Button
      variant={active ? "secondary" : "ghost"}
      size="icon-sm"
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={click}
    >
      {children}
    </Button>
  );
}
export default function Studio({
  initial,
  openAccess,
  agents,
  onExit,
}: {
  initial: Draft;
  openAccess?: boolean;
  agents: PublishedAgent[];
  onExit: () => void;
}) {
  // The editor is portaled outside the workspace. Keep keyboard navigation
  // in the editor and its dialogs, away from the library underneath.
  useEffect(() => {
    const root = window.document.getElementById("root");
    if (!root) return;
    const before = root.inert;
    root.inert = true;
    return () => {
      root.inert = before;
    };
  }, []);
  const editor = useDraft(initial);
  const {
    document: doc,
    graph,
    dirty,
    saving,
    save,
    change,
    undo,
    redo,
  } = editor;
  const [mode, switchTo] = useState<Mode>(() =>
    innerWidth < 740 ? "steps" : "canvas",
  );
  const [locked, lock] = useState(false);
  const [selected, select] = useState<string | null>(null);
  const [panel, show] = useState<Panel>();
  const [popup, modal] = useState<Modal | undefined>(
    openAccess ? "access" : undefined,
  );
  const [connections, manage] = useState<ConnectionTarget>();
  const [request, ask] = useState<Target>();
  const [sample, remember] = useState<TrialSample>();
  const [record, pick] = useState<string>();
  const [releaseRuns, setReleaseRuns] = useState<Trial[]>([]);
  const [error, warn] = useState("");
  const [busy, block] = useState(false);
  const [epoch, bump] = useState(0);
  const [message, tell] = useState("");
  const lastAttempt = useRef<{ key: string; signature: string } | undefined>(
    undefined,
  );
  const active = useRef(false);
  const cache = useQueryClient();
  const base = route(doc.id);
  const trials = useQuery({
    queryKey: ["workflow-runs", doc.id],
    queryFn: ({ signal }) =>
      platformRequest<Trial[]>(base + "/trials", "GET", undefined, signal),
    refetchInterval: (q) =>
      q.state.data?.some((r) => isActive(r.status)) ? 1300 : false,
  });
  const runs = trials.data ?? [];
  const view = runs.find((t) => t.id === record) ?? runs[0];
  const detail = useDetail(view?.id);
  const steps =
    !dirty && view?.candidate_id === doc.candidate_id
      ? (detail.data?.workflow_steps ?? [])
      : [];
  const node = graph.nodes.find((n) => n.id === selected);
  const problems = issues(graph);
  const frozen = locked || busy;
  const status = editor.error
    ? "保存失败"
    : saving
      ? "正在保存"
      : dirty
        ? "未保存"
        : doc.current_version === doc.candidate_id
          ? "已发布"
          : "已保存";
  const problem =
    error ||
    editor.error ||
    trials.error?.message ||
    detail.error?.message ||
    "";
  useEffect(() => {
    if (!message) return;
    const timer = setTimeout(() => tell(""), 3200);
    return () => clearTimeout(timer);
  }, [message]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (
        popup ||
        busy ||
        e.isComposing ||
        document.querySelector('[role="dialog"]')
      )
        return;
      if (e.key === "Escape") {
        show(undefined);
        select(null);
        return;
      }
      if (!e.ctrlKey && !e.metaKey) return;
      if (e.key.toLowerCase() === "s") {
        e.preventDefault();
        void save(graph)
          .then(() => tell("已保存"))
          .catch(() => {});
        return;
      }
      if (
        locked ||
        (e.target instanceof Element &&
          e.target.closest(
            "input,textarea,select,[contenteditable],[role=dialog]",
          ))
      )
        return;
      if (e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) redo();
        else undo();
      }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [popup, busy, locked, graph, save, undo, redo]);
  function inspect(id: string | null) {
    select(id);
    if (id) show("config");
    else if (panel === "config") show(undefined);
  }
  function close() {
    show(undefined);
    select(null);
  }
  function launch(target: Target) {
    if (target.scope === "whole" && problems.length) {
      show("issues");
      return;
    }
    ask(target);
    show("logs");
    modal(undefined);
    warn("");
  }
  function logs() {
    ask(undefined);
    show("logs");
  }
  async function perform(job: (current: Draft) => Promise<void>, exit = false) {
    if (active.current) return;
    active.current = true;
    block(true);
    warn("");
    try {
      await job(await save(graph));
    } catch (err) {
      warn(err instanceof Error ? err.message : "操作未完成，请重试。");
      if (exit) modal("discard");
    } finally {
      block(false);
      active.current = false;
    }
  }
  function open(which: Modal) {
    if (which === "publish" && problems.length) {
      show("issues");
      return;
    }
    if (which === "help" || which === "edit") {
      warn("");
      modal(which);
      return;
    }
    void perform(async () => {
      if (which === "publish") {
        // The detail view may finish before the list's next poll. Take one
        // fresh snapshot so a later poll cannot switch the proof under review.
        const result = await trials.refetch({ throwOnError: true });
        setReleaseRuns(result.data ?? []);
      }
      modal(which);
    });
  }
  const common = {
    graph,
    agents,
    selected,
    onSelect: inspect,
    onChange: change,
    locked: frozen,
    steps,
    onInspect: inspect,
    onRun: (scope: "only" | "until", target: string) =>
      launch({ scope, target }),
  };
  const visible = panel === "config" ? !!node : !!panel;
  const surface = (
    <section className="oms" aria-label="工作流编排">
      <header className="oms-top">
        <div className="flex min-w-0 items-center gap-1">
          <Control
            label="返回工作流库"
            disabled={busy}
            click={() => void perform(async () => onExit(), true)}
          >
            <ArrowLeft />
          </Control>
          <span className="oms-path">
            工作流 <ChevronRight size={14} />
          </span>
          <button
            className="oms-title"
            aria-label="编辑工作流信息"
            disabled={frozen}
            onClick={() => open("edit")}
          >
            <Workflow size={18} />
            <b className="truncate">{graph.name || "未命名"}</b>
            <ChevronDown size={14} />
          </button>
          <button
            className="oms-save"
            aria-label="保存草稿"
            title={status + " · ⌘/Ctrl S"}
            onClick={() => void perform(async () => tell("已保存"))}
            disabled={busy}
          >
            {saving ? (
              <LoaderCircle className="animate-spin" size={15} />
            ) : dirty ? (
              <Save size={15} />
            ) : (
              <CloudCheck size={15} />
            )}
            <span>{status}</span>
          </button>
        </div>
        <nav aria-label="工作流视图">
          {(
            [
              ["canvas", "画布", Workflow],
              ["steps", "步骤", ListOrdered],
              ["fields", "字段", TableProperties],
            ] as const
          ).map(([key, label, Icon]) => (
            <button
              key={key}
              title={label}
              aria-label={label}
              aria-pressed={mode === key}
              onClick={() => switchTo(key)}
            >
              <Icon size={15} />
              <span>{label}</span>
            </button>
          ))}
        </nav>
        <div className="flex items-center justify-end gap-0.5">
          <div className="oms-history">
            <Control
              label="撤销"
              disabled={!editor.hasUndo || frozen}
              click={undo}
            >
              <Undo2 />
            </Control>
            <Control
              label="重做"
              disabled={!editor.hasRedo || frozen}
              click={redo}
            >
              <Redo2 />
            </Control>
            <Control
              label={locked ? "解锁编辑" : "锁定编辑"}
              active={locked}
              click={() => lock(!locked)}
            >
              {locked ? <Lock /> : <LockOpen />}
            </Control>
          </div>
          <Control
            label={problems.length ? problems.length + " 个问题" : "校验通过"}
            active={panel === "issues"}
            click={() => show("issues")}
          >
            {problems.length ? (
              <AlertTriangle className="text-amber-600" />
            ) : (
              <Check className="text-emerald-600" />
            )}
          </Control>
          <Button
            variant="ghost"
            title="运行日志"
            aria-label="运行日志"
            size="sm"
            onClick={logs}
          >
            <Logs />
            <span className="oms-label">日志</span>
          </Button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button size="icon-sm" variant="ghost" aria-label="工作流菜单">
                <MoreHorizontal />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => open("access")}>
                <ShieldCheck />
                MCP 工具授权
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => open("history")}>
                <History />
                版本历史
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => exportGraph(graph)}>
                <FileDown />
                导出 JSON
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => lock(!locked)}>
                {locked ? <Lock /> : <LockOpen />}
                {locked ? "解锁编辑" : "锁定编辑"}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => open("help")}>
                <CircleHelp />
                快捷键
              </DropdownMenuItem>
              {doc.current_version && (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    disabled={frozen}
                    onSelect={() => open("unpublish")}
                  >
                    <Unplug />
                    下架工作流
                  </DropdownMenuItem>
                </>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </header>
      <div className="oms-main">
        <div className={"oms-stage " + mode}>
          <div className="oms-actions">
            <Button
              variant="ghost"
              size="sm"
              aria-label="试运行"
              disabled={busy}
              onClick={() => launch({ scope: "whole" })}
            >
              <Play />
              <span>试运行</span>
            </Button>
            <Button size="sm" disabled={frozen} onClick={() => open("publish")}>
              发布
            </Button>
          </div>
          {mode === "canvas" ? (
            <Canvas key={epoch} {...common} />
          ) : (
            <Outline {...common} mode={mode} />
          )}
        </div>
        {visible && (
          <button aria-label="返回编排" className="oms-mask" onClick={close} />
        )}
        {panel === "config" && node && (
          <div className="oms-inspect">
            <Inspector
              key={node.id}
              {...common}
              node={node}
              sampleFrom={
                sample?.graph === graph && sample.target === node.id
                  ? sample.origin
                  : undefined
              }
              onClose={close}
              step={steps.find((s) => s.id === node.id)}
            />
          </div>
        )}
        {panel === "issues" && (
          <aside className="oms-panel">
            <header>
              <strong>工作流校验</strong>
              <Control label="关闭校验" click={close}>
                <X />
              </Control>
            </header>
            <div className="space-y-2 overflow-auto p-4">
              {!problems.length && (
                <p>画布校验通过。试跑时会再次核对字段、版本和授权。</p>
              )}
              {problems.map(({ id, message }, i) => (
                <button
                  className="block w-full rounded-lg border p-3 text-left hover:bg-muted"
                  key={i}
                  onClick={() => id && inspect(id)}
                >
                  <strong className="block">
                    {graph.nodes.find((n) => n.id === id)?.name ?? "流程"}
                  </strong>
                  {message}
                </button>
              ))}
            </div>
          </aside>
        )}
        {panel === "logs" && (
          <Playground
            onAccess={() => open("access")}
            graph={graph}
            doc={doc}
            dirty={dirty}
            busy={busy}
            request={request}
            view={view}
            runs={runs}
            detail={detail.data}
            onClose={close}
            onNode={inspect}
            sample={sample}
            onExtract={
              frozen || !view
                ? undefined
                : (field) => {
                    const next = appendExtraction(graph, field);
                    remember(
                      field.raw.length <= 4000
                        ? {
                            ...next,
                            raw: field.raw,
                            origin:
                              field.source.name +
                              " · 试跑 " +
                              view.id.slice(0, 8),
                          }
                        : undefined,
                    );
                    change(next.graph);
                    inspect(next.target);
                  }
            }
            onRepeat={launch}
            onView={(id) => {
              pick(id);
              logs();
            }}
            onSubmit={(inputs) =>
              void perform(async (current) => {
                if (!request) return;
                const signature = JSON.stringify([
                  current.revision,
                  request,
                  inputs,
                ]);
                if (lastAttempt.current?.signature !== signature)
                  lastAttempt.current = {
                    signature,
                    key: crypto.randomUUID(),
                  };
                const result = await submitTrial(
                  current,
                  request,
                  inputs,
                  lastAttempt.current.key,
                );
                lastAttempt.current = undefined;
                pick(result.id);
                logs();
                cache.setQueryData<Trial[]>(
                  ["workflow-runs", current.id],
                  (old) => [
                    result,
                    ...(old ?? []).filter((t) => t.id !== result.id),
                  ],
                );
                await trials.refetch();
              })
            }
          />
        )}
      </div>
      {!popup && (problem || message) && (
        <div className="oms-message" role={problem ? "alert" : "status"}>
          {problem || message}
          {editor.error && (
            <Button
              variant="outline"
              size="xs"
              onClick={() => void perform(async () => tell("已保存"))}
            >
              重试
            </Button>
          )}
          {error && (
            <Control label="关闭提示" click={() => warn("")}>
              <X />
            </Control>
          )}
        </div>
      )}
      {popup && (
        <ReleaseDialog
          modal={popup}
          doc={popup === "edit" ? { ...doc, graph } : doc}
          runs={releaseRuns}
          selectedTrial={record}
          busy={busy}
          agents={agents}
          error={problem}
          onDiscard={onExit}
          onClose={() => {
            modal(undefined);
            warn("");
          }}
          onEdit={(next) => {
            change(next);
            modal(undefined);
          }}
          onRestore={(next) =>
            void perform(async () => {
              await save(next, true);
              change(next);
              close();
              modal(undefined);
              bump(epoch + 1);
              tell("旧版已复制为草稿，请重新试跑。");
            })
          }
          onTest={() => launch({ scope: "whole" })}
          onConfirm={(proof) =>
            void perform(async (current) => {
              const next = await platformRequest<Listing>(
                base + (proof ? "/publish" : "/unpublish"),
                "POST",
                { revision: current.revision, proof_id: proof?.id },
              );
              editor.apply(next, graph);
              modal(undefined);
              tell(
                proof
                  ? "已发布到我的工作流，主助手可调用。"
                  : "已下架，已受理的任务继续执行。",
              );
            })
          }
        />
      )}
    </section>
  );
  return (
    <ToolLibrary
      draftId={doc.id}
      bindings={doc.graph.nodes.flatMap((n) =>
        n.binding ? [n.binding.version_id] : [],
      )}
      candidate={
        graph.nodes.some((n) => n.operation === "mcp" && n.tool)
          ? dirty
            ? null
            : doc.candidate_id
          : undefined
      }
      enabled
      onConnect={(name, pick) => manage({ name, pick })}
      onAccess={() => open("access")}
    >
      <FrozenSamples doc={doc} dirty={dirty} view={view}>
        {surface}
      </FrozenSamples>
      {connections && (
        <WorkflowConnections
          target={connections}
          onClose={() => manage(undefined)}
        />
      )}
    </ToolLibrary>
  );
}
