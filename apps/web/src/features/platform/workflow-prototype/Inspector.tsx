import {
  AlertTriangle,
  ArrowRight,
  ChevronRight,
  CircleCheck,
  CircleDashed,
  Link2,
  Play,
  Plus,
  Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import {
  canConnect,
  candidates,
  dataType,
  kinds,
  labels,
  outputs,
  source,
  step,
  titles,
  toggleShipping,
  versions,
  type Kind,
  type Side,
  type Step,
  type Wire,
} from "./graph";
import { Icon, Status, Tool, WireRows, type Editor } from "./parts";
import { show, type Values, type Log, type Trial } from "./trial";

export function Data({ values }: { values: Values }) {
  return (
    <dl className="wf-data">
      {Object.entries(values).map(([key, value]) => (
        <div key={key}>
          <dt>{labels[key] ?? key}</dt>
          <dd>{show(value)}</dd>
        </div>
      ))}
    </dl>
  );
}
export function Evidence({ log }: { log: Log }) {
  return (
    <div className="wf-evidence">
      {log.error && <p className="wf-error">{log.error}</p>}
      {Object.keys(log.inputs).length > 0 && (
        <>
          <h4>实际输入</h4>
          <Data values={log.inputs} />
        </>
      )}
      {Object.keys(log.output).length > 0 && (
        <>
          <h4>节点输出</h4>
          <Data values={log.output} />
        </>
      )}
      {log.state === "skipped" && <p>条件未命中，未执行该节点。</p>}
      {log.state === "blocked" && <p>前置节点未完成，本节点没有输出。</p>}
      {log.state === "waiting" && <p>正在等待模拟库存原件。</p>}
    </div>
  );
}
export function Trace({
  run,
  names,
  focus,
}: {
  run: Trial;
  names: Partial<Record<Kind, string>>;
  focus?: (id: Kind) => void;
}) {
  return (
    <div className="wf-trace">
      <div className={"wf-outcome wf-" + run.status}>
        <Status state={run.status} />
        <p>{run.summary}</p>
        {run.scope === "whole" &&
          run.logs.find((l) => l.id === "output")?.output.advice && (
            <p className="wf-note">
              包装说明 ·{" "}
              {run.logs.find((l) => l.id === "output")?.output.advice}
            </p>
          )}
      </div>
      <h4>节点记录 · {run.logs.length}</h4>
      {run.logs.map((l) => (
        <details key={l.id} className="wf-record">
          <summary>
            <Icon id={l.id} size={16} />
            <strong>{names[l.id]}</strong>
            <Status state={l.state} />
            <ChevronRight size={14} />
          </summary>
          <Evidence log={l} />
          {focus && (
            <Button variant="link" size="sm" onClick={() => focus(l.id)}>
              查看节点
              <ArrowRight />
            </Button>
          )}
        </details>
      ))}
    </div>
  );
}
export function FieldPicker({
  editor: e,
  s,
  field,
}: {
  editor: Editor;
  s: Step;
  field: string;
}) {
  const ref = s.fields[field],
    list = candidates(e.g, s.id, field);
  const invalid = !!ref && !list.includes(ref);
  return (
    <NativeSelect
      className="wf-select"
      aria-label={s.name + "的" + labels[field] + "来源"}
      value={ref}
      aria-invalid={!ref || invalid}
      onChange={(ev) =>
        e.edit({ ...s, fields: { ...s.fields, [field]: ev.target.value } })
      }
    >
      <option value="">选择上游字段</option>
      {invalid && (
        <option disabled value={ref}>
          已失效 · {source(e.g, ref)}
        </option>
      )}
      {list.map((value) => (
        <option key={value} value={value}>
          {source(e.g, value)}
        </option>
      ))}
    </NativeSelect>
  );
}
export function Upstream({ editor: e, s }: { editor: Editor; s: Step }) {
  const available: Wire[] = e.g.steps.flatMap((n) => {
    const routes: (Side | undefined)[] =
      n.id === "condition" ? ["yes", "no"] : [undefined];
    return routes
      .map((route) => ({ from: n.id, to: s.id, route }))
      .filter((w) => !canConnect(e.g, w));
  });
  return (
    <>
      <WireRows editor={e} s={s} />
      {available.length > 0 && (
        <NativeSelect
          className="wf-select"
          aria-label="添加前置节点"
          value=""
          onChange={(ev) => {
            if (ev.target.value !== "")
              e.connect(available[Number(ev.target.value)]);
          }}
        >
          <option value="">＋ 添加前置节点</option>
          {available.map((w, i) => (
            <option value={i} key={i}>
              {step(e.g, w.from)?.name}
              {w.route === "yes" ? " · 是" : w.route ? " · 否" : ""}
            </option>
          ))}
        </NativeSelect>
      )}
    </>
  );
}
const notes: Record<Kind, string> = {
  input: "定义主助手发起工作流前需要收集的信息。",
  pack: "按每箱容量依次装满，最后一箱按实际杯数计算。",
  condition: "判断成立时走“是”，否则走“否”。每次只执行一条分支。",
  stock: "只传入仓库名。库存来自模拟的结构化原件，供下游比较箱数。",
  packaging: "助手只接收装箱数据。满箱数由箱数和空位计算，不传仓库名。",
  full: "选中此分支后直接返回固定文字。",
  merge: "两条分支互斥，汇合时只读取实际执行的一条。",
  output: "将选定字段组装成回报。出货结果会比较所需箱数与可用库存。",
};
export function Config({
  editor: e,
  test,
}: {
  editor: Editor;
  test: (scope: "only" | "until") => void;
}) {
  const s = e.selected;
  if (!s)
    return (
      <div className="wf-form">
        <h2>添加第一个节点</h2>
        <p>
          从订单输入开始。点击节点库中的计算装箱、交付结果，可搭出最短的装箱复核。
        </p>
        <Button onClick={() => e.add("input")}>
          <Plus />
          添加订单输入
        </Button>
      </div>
    );
  const id = s.id,
    issues = e.issues.filter((i) => i.id === id);
  const outs = outputs(s);
  const log = e.trial?.logs.find((l) => l.id === id);
  const refs = Object.keys(s.fields);
  return (
    <div className="wf-form">
      <div className="wf-section">
        <div className="wf-row">
          <Icon id={id} />
          <h2>{titles[id]}</h2>
          <Tool
            label={"删除" + s.name}
            icon={Trash2}
            action={() => e.remove(id)}
          />
        </div>
        <p>{notes[id]}</p>
        {issues.map((i) => (
          <p key={i.message} className="wf-error">
            {i.message}
          </p>
        ))}
        <label>
          节点名称
          <Input
            className="wf-input"
            value={s.name}
            maxLength={26}
            onChange={(ev) => e.edit({ ...s, name: ev.target.value })}
          />
        </label>
        {s.version && (
          <>
            <label>
              绑定已发布版本
              <NativeSelect
                className="wf-select"
                value={s.version}
                onChange={(ev) => e.edit({ ...s, version: ev.target.value })}
              >
                {Object.entries(versions)
                  .filter(
                    ([key]) =>
                      (id === "packaging") === key.startsWith("packing"),
                  )
                  .map(([key, value]) => (
                    <option key={key} value={key}>
                      {value}
                    </option>
                  ))}
              </NativeSelect>
            </label>
            {s.version === "stock-v3" && (
              <p className="wf-update">v4 可选，当前固定使用 v3。</p>
            )}
            <p>
              模拟助手 ·{" "}
              {id === "stock" && s.version !== "report-v1"
                ? "JSON 原件（available_boxes）"
                : "文字报告"}
            </p>
          </>
        )}
        {id === "input" && (
          <label className="wf-checkline">
            <input
              type="checkbox"
              checked={!!s.warehouse}
              onChange={(ev) => e.edit({ ...s, warehouse: ev.target.checked })}
            />
            要求填写仓库
          </label>
        )}
        {id === "full" && (
          <label>
            返回文字
            <Input
              className="wf-input"
              value={s.content}
              onChange={(ev) => e.edit({ ...s, content: ev.target.value })}
            />
          </label>
        )}
        {id === "output" && (
          <label>
            交付范围
            <NativeSelect
              className="wf-select"
              value={s.shipping ? "ship" : "pack"}
              onChange={(ev) =>
                e.edit(toggleShipping(s, ev.target.value === "ship"))
              }
            >
              <option value="pack">仅装箱结果</option>
              <option value="ship">出货结果（含库存与包装）</option>
            </NativeSelect>
          </label>
        )}
      </div>
      {refs.length > 0 && (
        <div className="wf-section">
          <h3>{id === "condition" ? "判断条件" : "字段来源"}</h3>
          {refs.map((key) => (
            <label key={key}>
              {id === "condition" ? "比较字段" : labels[key]}
              <FieldPicker editor={e} s={s} field={key} />
            </label>
          ))}
          {id === "condition" && (
            <>
              <label className="wf-compare">
                <span>
                  大于 <b>＞</b>
                </span>
                <Input
                  aria-label="比较值"
                  type="number"
                  min="0"
                  className="wf-input"
                  value={s.threshold ?? ""}
                  onChange={(ev) =>
                    e.edit({
                      ...s,
                      threshold:
                        ev.target.value === ""
                          ? undefined
                          : Number(ev.target.value),
                    })
                  }
                />
              </label>
              <h3>分支去向</h3>
              {(["yes", "no"] as const).map((route) => {
                const next = e.g.wires.find(
                  (w) => w.route === route && w.from === id,
                );
                return (
                  <button
                    key={route}
                    className="wf-branch"
                    onClick={() =>
                      next ? e.pick(next.to) : e.arm({ from: id, route })
                    }
                  >
                    <span data-route={route}>
                      {route === "yes" ? "是" : "否"}
                    </span>
                    <ArrowRight size={15} />
                    {next ? step(e.g, next.to)?.name : "连接下游"}
                    <ChevronRight size={15} />
                  </button>
                );
              })}
            </>
          )}
        </div>
      )}
      {id !== "input" && (
        <div className="wf-section">
          <h3>
            <Link2 size={15} />
            前置节点
          </h3>
          <Upstream editor={e} s={s} />
        </div>
      )}
      <div className="wf-section">
        <h3>{id === "input" ? "必填输入" : "节点输出"}</h3>
        {outs.map((key) => (
          <div key={key} className="wf-output">
            <span>{labels[key]}</span>
            <code>{key}</code>
            <small>{dataType(key)}</small>
          </div>
        ))}
      </div>
      {log && (
        <div className="wf-section">
          <h3>
            最近试跑 <Status state={log.state} />
          </h3>
          <Evidence log={log} />
        </div>
      )}
      <div className="wf-test-actions">
        <Button variant="outline" size="sm" onClick={() => test("only")}>
          仅测本节点
        </Button>
        <Button variant="secondary" size="sm" onClick={() => test("until")}>
          <Play />
          运行到这里
        </Button>
      </div>
    </div>
  );
}
export function Issues({ editor: e }: { editor: Editor }) {
  return (
    <div className="wf-form">
      <div className="wf-section">
        <h2>{e.issues.length ? "待修正 · " + e.issues.length : "校验通过"}</h2>
        <p>检查必填字段、连线、互斥分支与助手交付类型。</p>
        {e.issues.map((i, index) => (
          <button
            className="wf-issue"
            key={index}
            onClick={() => (step(e.g, i.id) ? e.pick(i.id) : e.add(i.id))}
          >
            <AlertTriangle size={16} />
            <span>
              <b>{step(e.g, i.id)?.name || titles[i.id]}</b>
              <br />
              {i.message}
            </span>
            {step(e.g, i.id) ? <ChevronRight size={16} /> : <Plus size={16} />}
          </button>
        ))}
        {!e.issues.length && (
          <div className="wf-ok">
            <CircleCheck size={18} />
            可以开始模拟试跑
          </div>
        )}
      </div>
      <div className="wf-section">
        <h3>节点清单</h3>
        {kinds.map((id) => (
          <button
            key={id}
            className="wf-row wf-inventory"
            onClick={() => (step(e.g, id) ? e.pick(id) : e.add(id))}
          >
            <Icon id={id} size={16} />
            {step(e.g, id)?.name || titles[id]}
            {step(e.g, id) ? <ChevronRight size={16} /> : <Plus size={16} />}
          </button>
        ))}
      </div>
    </div>
  );
}
export function RunHistory({
  items,
  pick,
  index,
  choose,
  resume,
}: {
  index: number;
  choose: (i: number) => void;
  resume?: () => void;
  items: { run: Trial; names: Partial<Record<Kind, string>> }[];
  pick: (id: Kind) => void;
}) {
  const item = items[index] ?? items[0];
  if (!item)
    return (
      <div className="wf-form">
        <CircleDashed size={26} />
        <h2>暂无试跑记录</h2>
        <p>选择上方「试运行」填写样例。</p>
      </div>
    );
  const run = item.run;
  return (
    <div className="wf-form">
      <NativeSelect
        className="wf-select"
        aria-label="试跑历史"
        value={index}
        onChange={(ev) => choose(Number(ev.target.value))}
      >
        {items.map(({ run: r }, i) => (
          <option key={i} value={i}>
            第 {items.length - i} 次 ·{" "}
            {r.scope === "whole"
              ? "整图"
              : r.scope === "until"
                ? "运行到这里"
                : "仅测节点"}{" "}
            ·{" "}
            {r.status === "succeeded"
              ? "完成"
              : r.status === "waiting"
                ? "等待"
                : "失败"}
          </option>
        ))}
      </NativeSelect>
      <p>
        仅本页模拟 ·{" "}
        {run.scope === "whole"
          ? run.sample.cups + " 杯，每箱 " + run.sample.capacity + " 杯"
          : item.names[run.target]}
      </p>
      {resume && (
        <Button variant="outline" onClick={resume}>
          模拟库存返回 · {run.sample.stock} 箱
        </Button>
      )}
      <Trace key={index} run={run} names={item.names} focus={pick} />
    </div>
  );
}
