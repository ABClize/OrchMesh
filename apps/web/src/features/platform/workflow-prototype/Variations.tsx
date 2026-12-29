import { useEffect } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Plus,
  ArrowRight,
  Settings2,
} from "lucide-react";
import { NativeSelect } from "@/components/ui/native-select";
import { Button } from "@/components/ui/button";
import {
  kinds,
  labels,
  outputs,
  sortSteps,
  step,
  titles,
  type Kind,
} from "./graph";
import {
  Tool,
  type Editor,
  Icon,
  describe,
  HistoryControls,
  Status,
  CheckButton,
} from "./parts";
import { FieldPicker, Upstream } from "./Inspector";
import { show } from "./trial";

const names = { A: "自由画布", B: "步骤清单", C: "字段映射" };
export type Variant = keyof typeof names;
export function PrototypeSwitcher({
  value,
  change,
}: {
  value: Variant;
  change: (v: Variant) => void;
}) {
  useEffect(() => {
    function handle(ev: KeyboardEvent) {
      if (
        ev.target instanceof HTMLElement &&
        ev.target.closest(
          "input, textarea, select, [contenteditable], [role=dialog], [role=menu], [role=tablist]",
        )
      )
        return;
      if (ev.metaKey || ev.ctrlKey || ev.altKey || ev.isComposing) return;
      if (ev.key === "ArrowRight") change(next(value, 1));
      else if (ev.key === "ArrowLeft") change(next(value, -1));
    }
    window.addEventListener("keydown", handle);
    return () => window.removeEventListener("keydown", handle);
  }, [value, change]);
  return (
    <div className="wf-switcher">
      <Tool
        label="上一种布局"
        icon={ChevronLeft}
        action={() => change(next(value, -1))}
      />
      <button title="切换布局" onClick={() => change(next(value, 1))}>
        {value} &nbsp; {names[value]}
      </button>
      <Tool
        label="下一种布局"
        icon={ChevronRight}
        action={() => change(next(value, 1))}
      />
    </div>
  );
}
function next(key: Variant, d: number) {
  return (Object.keys(names) as Variant[])[("ABC".indexOf(key) + 3 + d) % 3];
}
function AddStep({ editor: e }: { editor: Editor }) {
  const ids = kinds.filter((id) => !step(e.g, id));
  return ids.length ? (
    <NativeSelect
      className="wf-add-step"
      value=""
      aria-label="添加节点"
      onChange={(ev) => {
        if (ev.target.value) e.add(ev.target.value as Kind);
      }}
    >
      <option value="">＋ 添加节点</option>
      {ids.map((id) => (
        <option value={id} key={id}>
          {titles[id]}
        </option>
      ))}
    </NativeSelect>
  ) : null;
}
function Workbar({ editor: e }: { editor: Editor }) {
  return (
    <div className="wf-alt-bar">
      <HistoryControls editor={e} />
      <AddStep editor={e} />
      <CheckButton editor={e} />
    </div>
  );
}
export function Steps({ editor: e }: { editor: Editor }) {
  const nodes = sortSteps(e.g);
  const levels = new Map<Kind, number>();
  for (const s of nodes) {
    const prev = e.g.wires
      .filter((w) => w.to === s.id)
      .map((w) => levels.get(w.from) ?? 0);
    levels.set(s.id, 1 + Math.max(0, ...prev));
  }
  return (
    <div className="wf-sheet">
      <Workbar editor={e} />
      <article className="wf-list">
        <h1>执行步骤</h1>
        <p>序号相同的节点可并行。遇到“是”和“否”时只执行命中的一支。</p>
        {!nodes.length && (
          <Button onClick={() => e.add("input")}>
            <Plus />
            添加订单输入
          </Button>
        )}
        {nodes.map((s) => {
          const from = e.g.wires.filter((w) => w.to === s.id);
          const log = e.trial?.logs.find((l) => l.id === s.id);
          return (
            <div
              key={s.id}
              className="wf-list-item"
              data-current={e.selected?.id === s.id}
            >
              <button onClick={() => e.pick(s.id)}>
                <span>{String(levels.get(s.id)).padStart(2, "0")}</span>
                <Icon id={s.id} />
                <strong>{s.name}</strong>
                <small>{describe(s)}</small>
                {log ? (
                  <Status state={log.state} />
                ) : (
                  <ChevronRight size={16} />
                )}
              </button>
              {from.length > 0 && (
                <div className="wf-inline-sources">
                  {from.map((w) => (
                    <button key={w.from} onClick={() => e.pick(w.from)}>
                      {step(e.g, w.from)?.name}
                      {w.route ? (w.route === "yes" ? " · 是" : " · 否") : ""}
                      <ArrowRight size={13} />
                    </button>
                  ))}
                </div>
              )}
              {s.id === e.selected?.id && s.id !== "input" && (
                <div className="wf-inline-edit">
                  <h4>编辑前置步骤</h4>
                  <Upstream s={s} editor={e} />
                </div>
              )}
            </div>
          );
        })}
      </article>
    </div>
  );
}
export function Fields({ editor: e }: { editor: Editor }) {
  return (
    <div className="wf-sheet">
      <Workbar editor={e} />
      <article className="wf-matrix">
        <h1>字段映射</h1>
        <p>按输入检查字段来源，试跑后可直接对照取值。</p>
        {!e.g.steps.length && (
          <Button onClick={() => e.add("input")}>
            <Plus />
            添加订单输入
          </Button>
        )}
        <div className="wf-table-frame">
          <table>
            <thead>
              <tr>
                <th>接收节点</th>
                <th>字段</th>
                <th>上游来源</th>
                <th>试跑值</th>
              </tr>
            </thead>
            {sortSteps(e.g).map((s) => {
              const log = e.trial?.logs.find((l) => l.id === s.id);
              const fields = Object.keys(s.fields);
              return (
                <tbody key={s.id} data-current={s.id === e.selected?.id}>
                  {(fields.length ? fields : outputs(s)).map((key, i) => {
                    const value = fields.length
                      ? log?.inputs[key]
                      : log?.output[key];
                    return (
                      <tr key={key}>
                        {!i && (
                          <th rowSpan={fields.length || outputs(s).length}>
                            <button onClick={() => e.pick(s.id)}>
                              <Icon id={s.id} size={15} />
                              {s.name}
                              <Settings2 size={14} />
                            </button>
                          </th>
                        )}
                        <td>{labels[key]}</td>
                        <td>
                          {fields.length ? (
                            <FieldPicker editor={e} s={s} field={key} />
                          ) : s.id === "full" ? (
                            s.content
                          ) : (
                            "用户输入"
                          )}
                        </td>
                        <td>
                          {value === undefined
                            ? log?.state === "skipped"
                              ? "已跳过"
                              : "—"
                            : show(value)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              );
            })}
          </table>
        </div>
      </article>
    </div>
  );
}
