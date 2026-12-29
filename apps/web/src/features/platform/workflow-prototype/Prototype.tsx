// WorkflowLibrary design question: compare a canvas, step list and field table
// on the same draft using ?variant=A/B/C. No app session or production writes.
import { useEffect, useState } from "react";
import {
  ChevronDown,
  Check,
  ChevronRight,
  Plus,
  Play,
  History,
  PanelRight,
  Workflow,
  Pencil,
  FlaskConical,
  CircleAlert,
  X,
  Boxes,
  PackageCheck,
  FilePlus2,
  Upload,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogHeader,
  DialogContent,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuLabel,
} from "@/components/ui/dropdown-menu";
import {
  step,
  preset,
  add,
  layout,
  canConnect,
  fingerprint,
  validate,
  titles,
  type Graph,
  type Kind,
  type Preset,
} from "./graph";
import { simulate, sample, type Trial } from "./trial";
import { Canvas } from "./Canvas";
import { Steps, Fields, PrototypeSwitcher, type Variant } from "./Variations";
import { Config, Issues, RunHistory } from "./Inspector";
import {
  VersionsDialog,
  TestDialog,
  type Release,
  type TrialRecord,
} from "./Review";
import { Tool, type Editor } from "./parts";
import "@/index.css";
import "./prototype.css";

type Book = {
  validFrom: number;
  g: Graph;
  before: Graph[];
  after: Graph[];
  runs: TrialRecord[];
  releases: Release[];
};
function initialize(key: Preset): Book {
  return {
    validFrom: 0,
    g: preset(key),
    before: [],
    after: [],
    runs: [],
    releases: [],
  };
}
const flows = {
  shipping: "出货复核",
  packing: "装箱复核",
  empty: "空白工作流",
} as const;
const tabs = {
  config: "节点配置",
  records: "试跑记录",
  issues: "校验",
} as const;
type Panel = keyof typeof tabs;
type Popup = "rename" | "versions" | "publish" | "new" | Trial["scope"];
function readVariant() {
  const v = new URL(location.href).searchParams.get("variant");
  return v === "C" || v === "B" || v === "A" ? v : innerWidth < 720 ? "B" : "A";
}
export function Prototype() {
  const [variant, setVariant] = useState<Variant>(readVariant);
  const [books, sync] = useState(() => ({
    shipping: initialize("shipping"),
    packing: initialize("packing"),
    empty: initialize("empty"),
  }));
  const [key, switchBook] = useState<Preset>("shipping");
  const book = books[key];
  const { g, before, after, runs, releases } = book;
  const [chosen, select] = useState<Kind>("condition");
  const [panel, tab] = useState<Panel>("config");
  const [isOpen, open] = useState(() => innerWidth >= 900);
  const [order, setOrder] = useState(sample);
  const [popup, modal] = useState<Popup>();
  const [wire, arm] = useState<Editor["wire"]>();
  const [automatic, setAuto] = useState(true);
  const [notice, tell] = useState("");
  const [epoch, bump] = useState(0);
  const [name, rename] = useState("");
  const [pretty, refresh] = useState(0);
  const [record, inspect] = useState(0);
  const selected = step(g, chosen) ?? g.steps[0];
  const issues = validate(g);
  const latest = runs[record]?.run;
  const trial =
    record < runs.length - book.validFrom &&
    latest?.signature === fingerprint(g)
      ? latest
      : undefined;
  const version = releases.length;
  const published =
    version > 0 && fingerprint(releases[version - 1].graph) === fingerprint(g);
  function update(data: Partial<Book>) {
    sync({ ...books, [key]: { ...book, ...data } });
  }
  function write(next: Graph, reset = false) {
    arm(undefined);
    update({
      g: next,
      validFrom:
        reset || fingerprint(g) !== fingerprint(next)
          ? runs.length
          : book.validFrom,
      before: [...before.slice(-59), g],
      after: [],
    });
  }
  function change(v: Variant) {
    const url = new URL(location.href);
    url.searchParams.set("variant", v);
    try {
      window.history.replaceState(null, "", url);
    } catch {
      /* Local file previews can restrict URL changes. */
    }
    arm(undefined);
    setVariant(v);
  }
  function show(p: Panel) {
    tab(p);
    open(true);
  }
  function pick(id: Kind) {
    select(id);
    show("config");
    arm(undefined);
  }
  function go(next: Preset) {
    switchBook(next);
    inspect(0);
    arm(undefined);
    tab("config");
    select(next === "shipping" ? "condition" : "input");
    open(innerWidth >= 900);
    bump(epoch + 1);
    modal(undefined);
  }
  function start(scope: Trial["scope"]) {
    if (scope === "whole" && issues.length) {
      modal(undefined);
      show("issues");
      tell("请先修正校验问题");
      return;
    }
    modal(scope);
  }
  const e: Editor = {
    g,
    selected,
    trial,
    issues,
    pick,
    arm,
    wire,
    automatic,
    setAuto,
    add: (id, p) => {
      const next = add(g, id, p, automatic);
      write(next);
      select(id);
      tab("config");
      if (innerWidth >= 900) open(true);
      else open(false);
      if (id === "stock") tell("已加入库存助手，订单输入需填写仓库");
    },
    edit: (s) =>
      write({ ...g, steps: g.steps.map((n) => (n.id === s.id ? s : n)) }),
    cut: (w) => write({ ...g, wires: g.wires.filter((n) => n !== w) }),
    connect: (w) => {
      const problem = canConnect(g, w);
      arm(undefined);
      if (problem) {
        tell(problem);
        return;
      }
      write({ ...g, wires: [...g.wires, w] });
      tell(titles[w.from] + " → " + titles[w.to] + " 已连接");
    },
    remove: (id) => {
      const next = g.steps.filter((n) => n.id !== id);
      write({
        ...g,
        steps: next,
        wires: g.wires.filter((w) => w.from !== id && w.to !== id),
      });
      select(next[0]?.id ?? "input");
      tell("已删除" + titles[id] + "，可撤销");
    },
    showIssues: () => show("issues"),
    sort: () => write(layout(g)),
    undo: before.length
      ? () => {
          update({
            g: before.at(-1),
            validFrom:
              fingerprint(g) === fingerprint(before.at(-1)!)
                ? book.validFrom
                : runs.length,
            before: before.slice(0, -1),
            after: [g, ...after],
          });
          arm(undefined);
          refresh(pretty + 1);
        }
      : undefined,
    redo: after.length
      ? () => {
          update({
            g: after[0],
            validFrom:
              fingerprint(g) === fingerprint(after[0])
                ? book.validFrom
                : runs.length,
            before: [...before, g],
            after: after.slice(1),
          });
          arm(undefined);
          refresh(pretty + 1);
        }
      : undefined,
  };
  useEffect(() => {
    if (!notice) return;
    const t = setTimeout(() => tell(""), 3100);
    return () => clearTimeout(t);
  }, [notice]);
  const { undo, redo } = e;
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") arm(undefined);
      if (
        popup ||
        event.isComposing ||
        (event.target instanceof Element &&
          event.target.closest("input,textarea,select,[contenteditable]"))
      )
        return;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
        event.preventDefault();
        if (event.shiftKey) redo?.();
        else undo?.();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [undo, redo, popup]);
  function execute(
    scope: Trial["scope"],
    next: typeof order,
    manual: Record<string, string>,
  ) {
    const target = scope === "whole" ? "output" : selected.id;
    const run = simulate(g, next, scope, target, manual);
    setOrder(next);
    inspect(0);
    update({
      runs: [
        { run, names: Object.fromEntries(g.steps.map((n) => [n.id, n.name])) },
        ...runs,
      ],
    });
    show("records");
    modal(undefined);
  }
  const close = () => modal(undefined);
  function newFlow() {
    if (books.empty.g.steps.length || books.empty.releases.length) {
      modal("new");
      return;
    }
    go("empty");
  }
  return (
    <div className={"wf-app mode-" + variant}>
      <header className="wf-header">
        <div className="wf-identity">
          <img alt="OrchMesh" src="/brand/orchmesh-mark.svg" />
          <b>OrchMesh</b>
          <i />
          <span>工作流</span>
          <ChevronRight size={16} />
        </div>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button className="wf-title" title="切换工作流">
              <strong>{g.title || "未命名"}</strong>
              <ChevronDown size={15} />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="w-56">
            <DropdownMenuLabel>切换草稿</DropdownMenuLabel>
            {(["shipping", "packing", "empty"] as const).map((k) => {
              const Symbol = {
                shipping: PackageCheck,
                packing: Boxes,
                empty: FilePlus2,
              }[k];
              return (
                <DropdownMenuItem key={k} onSelect={() => go(k)}>
                  <Symbol />
                  {k === "empty" && !books[k].g.steps.length
                    ? flows.empty
                    : books[k].g.title}
                  {key === k && <Check className="ml-auto" />}
                </DropdownMenuItem>
              );
            })}
            <DropdownMenuSeparator />
            <DropdownMenuItem
              onSelect={() => {
                rename(g.title);
                modal("rename");
              }}
            >
              <Pencil />
              重命名
            </DropdownMenuItem>
            {key !== "empty" && (
              <DropdownMenuItem
                onSelect={() => {
                  write(preset(key));
                  bump(epoch + 1);
                  tell("已恢复样例，可撤销");
                }}
              >
                <Workflow />
                恢复原始样例
              </DropdownMenuItem>
            )}
            <DropdownMenuItem onSelect={newFlow}>
              <Plus />
              新建空白流程
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
        <span className={"wf-draft " + (published ? "live" : "")}>
          {published ? "模拟 v" + version : "草稿"}
        </span>
        <div className="wf-spacer" />
        <span
          className="wf-simulation"
          title="所有改动只保留在当前页，不连接真实助手。刷新即重置。"
        >
          <FlaskConical size={14} />
          本地原型
        </span>
        <Button
          size="sm"
          variant="ghost"
          title="从空白开始"
          aria-label="从空白开始"
          onClick={newFlow}
        >
          <Plus />
          <span>新建</span>
        </Button>
        <Button
          size="sm"
          variant="ghost"
          title="版本历史"
          aria-label="版本历史"
          onClick={() => modal("versions")}
        >
          <History />
          <span>版本</span>
        </Button>
        <i />
        <Button variant="outline" size="sm" onClick={() => start("whole")}>
          <Play />
          试运行
        </Button>
        <Button
          size="sm"
          onClick={() => {
            if (issues.length) show("issues");
            else modal("publish");
          }}
        >
          <Upload />
          模拟发布
        </Button>
        {!isOpen && (
          <Tool
            label="打开检查面板"
            icon={PanelRight}
            action={() => open(true)}
          />
        )}
      </header>
      <main>
        {variant === "A" ? (
          <Canvas editor={e} key={epoch + "-" + pretty} />
        ) : variant === "B" ? (
          <Steps editor={e} />
        ) : (
          <Fields editor={e} />
        )}
        {isOpen && (
          <>
            <button
              className="wf-scrim"
              aria-label="返回编排"
              onClick={() => open(false)}
            />
            <aside className="wf-inspector">
              <div className="wf-tabs">
                {(Object.keys(tabs) as Panel[]).map((t) => (
                  <button
                    key={t}
                    onClick={() => tab(t)}
                    aria-pressed={panel === t}
                  >
                    {tabs[t]}
                    {t === "issues" && issues.length > 0 && (
                      <b>{issues.length}</b>
                    )}
                  </button>
                ))}
                <Tool
                  label="收起检查面板"
                  icon={X}
                  action={() => open(false)}
                />
              </div>
              <div
                className="wf-scroll"
                key={
                  panel +
                  key +
                  (panel === "config" ? selected?.id : runs.length)
                }
              >
                {panel === "config" ? (
                  <Config editor={e} test={start} />
                ) : panel === "issues" ? (
                  <Issues editor={e} />
                ) : (
                  <>
                    {!trial && latest && (
                      <p className="wf-old">
                        <CircleAlert size={16} />
                        历史试跑与当前草稿分开显示。
                      </p>
                    )}
                    <RunHistory
                      items={runs}
                      index={record}
                      choose={inspect}
                      resume={
                        trial?.status === "waiting"
                          ? () => {
                              const next = simulate(
                                g,
                                { ...trial.sample, mode: "ok" },
                                trial.scope,
                                trial.target,
                                {},
                                trial,
                              );
                              update({
                                runs: runs.map((item, i) =>
                                  i === record ? { ...item, run: next } : item,
                                ),
                              });
                              setOrder({ ...order, mode: "ok" });
                            }
                          : undefined
                      }
                      pick={(id) => {
                        if (step(g, id)) pick(id);
                        else tell("当前草稿中没有此节点");
                      }}
                    />
                  </>
                )}
              </div>
              {panel === "records" && (
                <div className="wf-retry">
                  <Button className="w-full" onClick={() => start("whole")}>
                    <Play />
                    另一次整图试跑
                  </Button>
                </div>
              )}
            </aside>
          </>
        )}
      </main>
      <PrototypeSwitcher value={variant} change={change} />
      {notice && (
        <div className="wf-notice" role="status">
          {notice}
        </div>
      )}
      {popup === "whole" || popup === "until" || popup === "only" ? (
        <TestDialog
          g={g}
          target={popup === "whole" ? "output" : selected.id}
          order={order}
          scope={popup}
          run={(next, inputs) => execute(popup, next, inputs)}
          close={close}
        />
      ) : null}
      {(popup === "versions" || popup === "publish") && (
        <VersionsDialog
          g={g}
          validFrom={book.validFrom}
          runs={runs}
          history={popup === "versions"}
          releases={releases}
          close={close}
          tryIt={() => start("whole")}
          restore={(draft) => {
            write(draft, true);
            close();
            bump(epoch + 1);
            tell("已复制到草稿，可以撤销");
          }}
          publish={(proof) => {
            update({ releases: [...releases, { graph: g, proof }] });
            close();
            tell("已在本页模拟发布 v" + (version + 1));
          }}
        />
      )}
      {(popup === "rename" || popup === "new") && (
        <Dialog
          open
          onOpenChange={(v) => {
            if (!v) close();
          }}
        >
          <DialogContent className="wf-popup">
            <DialogHeader>
              <DialogTitle>
                {popup === "rename" ? "重命名工作流" : "重新从空白开始？"}
              </DialogTitle>
              <DialogDescription>
                {popup === "rename"
                  ? "名称会显示在版本记录中。"
                  : "将清空上次新建的草稿和本地模拟版本。两个样例不受影响。"}
              </DialogDescription>
            </DialogHeader>
            {popup === "rename" ? (
              <form
                onSubmit={(ev) => {
                  ev.preventDefault();
                  if (name.trim()) {
                    write({ ...g, title: name.trim() });
                    close();
                  }
                }}
              >
                <Input
                  aria-label="流程名称"
                  value={name}
                  maxLength={30}
                  onChange={(ev) => rename(ev.target.value)}
                />
                <div className="wf-actions">
                  <Button disabled={!name.trim()}>保存</Button>
                </div>
              </form>
            ) : (
              <div className="wf-actions">
                <Button variant="outline" onClick={() => go("empty")}>
                  继续已有草稿
                </Button>
                <Button
                  onClick={() => {
                    sync({ ...books, empty: initialize("empty") });
                    go("empty");
                  }}
                >
                  重新开始
                </Button>
              </div>
            )}
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}
