import {
  ArrowDownToLine,
  ArrowUpFromLine,
  Box,
  GitMerge,
  GitFork,
  MessageSquareText,
  Plus,
  Check,
  Link2,
  X,
  AlertCircle,
  CheckCheck,
  Undo2,
  Redo2,
  TriangleAlert,
  Clock3,
  SkipForward,
  Minus,
  type LucideIcon,
} from "lucide-react";
import { EntityIcon } from "@/components/entity-icon";
import { Button } from "@/components/ui/button";
import {
  titles,
  versions,
  kinds,
  step,
  labels,
  type Wire,
  type Graph,
  type Kind,
  type Side,
  type Point,
  type Step,
  type Issue,
} from "./graph";
import { states, type Log, type Trial } from "./trial";

export type Editor = {
  g: Graph;
  automatic: boolean;
  setAuto: (enabled: boolean) => void;
  selected?: Step;
  issues: Issue[];
  pick: (id: Kind) => void;
  add: (id: Kind, p?: Point) => void;
  edit: (s: Step) => void;
  remove: (id: Kind) => void;
  connect: (w: Wire) => void;
  cut: (w: Wire) => void;
  showIssues: () => void;
  wire?: { from: Kind; route?: Side };
  arm: (w?: { from: Kind; route?: Side }) => void;
  sort: () => void;
  trial?: Trial;
  undo?: () => void;
  redo?: () => void;
};
export function Icon({ id, size = 18 }: { id: Kind; size?: number }) {
  const symbol = {
    input: ArrowDownToLine,
    pack: Box,
    stock: null,
    condition: GitFork,
    packaging: null,
    full: MessageSquareText,
    merge: GitMerge,
    output: ArrowUpFromLine,
  }[id];
  return (
    <span className={"wf-icon wf-" + id}>
      {symbol ? (
        <EntityIcon
          kind={
            id === "condition" || id === "merge"
              ? "model"
              : id === "pack"
                ? "tool"
                : "step"
          }
          icon={symbol}
          size={size}
        />
      ) : (
        <EntityIcon kind="agent" size={size} />
      )}
    </span>
  );
}
export function describe(s: Step) {
  if (s.version) return versions[s.version];
  switch (s.id) {
    case "input":
      return s.warehouse ? "总杯数 · 每箱容量 · 仓库" : "总杯数 · 每箱容量";
    case "pack":
      return "箱数 · 尾箱杯数 · 空位";
    case "condition":
      return (
        (labels[s.fields.empty_slots.split(".")[1]] || "空位") +
        " > " +
        (s.threshold ?? "？")
      );
    case "full":
      return s.content || "未填写说明";
    case "merge":
      return "取已执行分支的说明";
    case "output":
      return s.shipping ? "装箱结果 · 库存 · 包装" : "装箱结果";
  }
}
export function Tool({
  icon: Shape,
  label,
  action,
  disabled = false,
}: {
  icon: LucideIcon;
  label: string;
  action: () => void;
  disabled?: boolean;
}) {
  return (
    <Button
      type="button"
      title={label}
      aria-label={label}
      variant="ghost"
      size="icon-sm"
      disabled={disabled}
      onClick={action}
    >
      <Shape />
    </Button>
  );
}
export function HistoryControls({ editor: e }: { editor: Editor }) {
  return (
    <>
      <Tool
        icon={Undo2}
        label="撤销"
        action={() => e.undo?.()}
        disabled={!e.undo}
      />
      <Tool
        icon={Redo2}
        label="重做"
        action={() => e.redo?.()}
        disabled={!e.redo}
      />
    </>
  );
}
export function Status({ state }: { state: Log["state"] }) {
  const Symbol = {
    succeeded: CheckCheck,
    failed: AlertCircle,
    waiting: Clock3,
    skipped: SkipForward,
    blocked: Minus,
  }[state];
  return (
    <span className={"wf-state wf-" + state}>
      <Symbol size={14} />
      {states[state]}
    </span>
  );
}
const groups: [string, Kind[]][] = [
  ["输入与输出", ["input", "output"]],
  ["业务规则", ["pack", "condition", "full", "merge"]],
  ["智能体", ["stock", "packaging"]],
];
export function Palette({
  editor: e,
  search = "",
}: {
  editor: Editor;
  search?: string;
}) {
  return (
    <div className="wf-library">
      {groups.map(([group, ids]) => {
        const list = ids.filter((id) =>
          (
            titles[id] +
            group +
            describe(
              step(e.g, id) ?? {
                id,
                name: "",
                fields: { empty_slots: "pack.empty_slots" },
                x: 0,
                y: 0,
              },
            )
          ).includes(search),
        );
        return list.length ? (
          <div key={group}>
            <div className="wf-caption">{group}</div>
            {list.map((id) => {
              const existing = step(e.g, id);
              return (
                <button
                  key={id}
                  title={
                    existing ? "定位 " + existing.name : "添加 " + titles[id]
                  }
                  aria-label={(existing ? "定位" : "添加") + titles[id]}
                  className={e.selected?.id === id ? "picked" : ""}
                  draggable={!existing}
                  onDragStart={(ev) =>
                    ev.dataTransfer.setData("application/x-orchmesh-node", id)
                  }
                  onClick={() => (existing ? e.pick(id) : e.add(id))}
                >
                  <Icon id={id} size={16} />
                  <span>{titles[id]}</span>
                  {existing ? <Check size={14} /> : <Plus size={16} />}
                </button>
              );
            })}
          </div>
        ) : null;
      })}
      {search && !kinds.some((id) => titles[id].includes(search)) && (
        <small>按节点名称搜索</small>
      )}
    </div>
  );
}
export function CheckButton({ editor: e }: { editor: Editor }) {
  return (
    <button
      className={"wf-check " + (e.issues.length ? "warn" : "")}
      onClick={e.showIssues}
    >
      {e.issues.length ? (
        <>
          <TriangleAlert size={15} />
          {e.issues.length} 个问题
        </>
      ) : (
        <>
          <Check size={15} />
          校验通过
        </>
      )}
    </button>
  );
}
export function WireRows({ editor: e, s }: { editor: Editor; s: Step }) {
  return (
    <div className="wf-wire-rows">
      {e.g.wires
        .filter((w) => w.to === s.id)
        .map((w) => (
          <div className="wf-row" key={w.from}>
            <Link2 size={14} />
            <button onClick={() => e.pick(w.from)}>
              {step(e.g, w.from)?.name}
              {w.route ? (w.route === "yes" ? " · 是" : " · 否") : ""}
            </button>
            <Tool
              icon={X}
              label={"断开来自" + titles[w.from] + "的连线"}
              action={() => e.cut(w)}
            />
          </div>
        ))}
    </div>
  );
}
