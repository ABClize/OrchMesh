import {
  useLayoutEffect,
  useRef,
  useState,
  type PointerEvent as RPointer,
} from "react";
import {
  CircleAlert,
  Maximize,
  Minus,
  Plus,
  Unplug,
  Workflow,
  LayoutDashboard,
  PanelLeft,
  Search,
  X,
} from "lucide-react";
import {
  WIDTH as W,
  HEIGHT as H,
  step,
  kinds,
  titles,
  canConnect,
  type Point,
  type Wire,
  type Kind,
  type Side,
  type Step,
} from "./graph";
import {
  Palette,
  Tool,
  Status,
  CheckButton,
  HistoryControls,
  Icon,
  describe,
  type Editor,
} from "./parts";

function port(s: Step, route?: Side) {
  return {
    x: s.x + W * (route === "yes" ? 0.24 : route === "no" ? 0.76 : 0.5),
    y: s.y + H,
  };
}
function curve(a: Point, b: Point, deep = false) {
  const d = deep ? b.y - 36 : (a.y + b.y) / 2;
  const r = Math.min(
    16,
    Math.abs(a.x - b.x) / 2,
    Math.abs(d - a.y) * 0.65,
    Math.abs(b.y - d) * 0.65,
  );
  const dir = Math.sign(b.x - a.x);
  if (a.y >= b.y)
    return (
      "M" +
      a.x +
      " " +
      a.y +
      " C" +
      a.x +
      " " +
      (a.y + 94) +
      " " +
      b.x +
      " " +
      (b.y - 94) +
      " " +
      b.x +
      " " +
      b.y
    );
  return (
    "M" +
    a.x +
    " " +
    a.y +
    " V" +
    (d - r) +
    " Q" +
    a.x +
    " " +
    d +
    " " +
    (a.x + dir * r) +
    " " +
    d +
    " H" +
    (b.x - dir * r) +
    " Q" +
    b.x +
    " " +
    d +
    " " +
    b.x +
    " " +
    (d + r) +
    " V" +
    b.y
  );
}
type View = Point & { zoom: number };

export function Canvas({ editor: e }: { editor: Editor }) {
  const { g, wire } = e;
  const area = useRef<HTMLDivElement>(null);
  const [size, resize] = useState({ w: 900, h: 800 });
  const [camera, move] = useState<View>();
  const [drag, setDrag] = useState<Step>();
  const [pointer, setPointer] = useState<Point>();
  const [hover, highlight] = useState<Wire>();
  const [showLibrary, toggle] = useState(() => window.innerWidth >= 1100);
  const [search, filter] = useState("");
  const [connecting, newWire] = useState(false);
  const viewport = useRef<View>({ x: 0, y: 0, zoom: 1 });
  const activeDrag = useRef<((ev: PointerEvent, up: boolean) => void) | null>(
    null,
  );
  useLayoutEffect(() => {
    const obs = new ResizeObserver(([entry]) =>
      resize({ w: entry.contentRect.width, h: entry.contentRect.height }),
    );
    obs.observe(area.current!);
    return () => obs.disconnect();
  }, []);
  useLayoutEffect(() => {
    const handle = (ev: PointerEvent) => activeDrag.current?.(ev, false);
    const finish = (ev: PointerEvent) => {
      activeDrag.current?.(ev, true);
      activeDrag.current = null;
      newWire(false);
    };
    const cancel = () => {
      activeDrag.current = null;
      setDrag(undefined);
      newWire(false);
    };
    window.addEventListener("pointermove", handle);
    window.addEventListener("pointerup", finish);
    window.addEventListener("pointercancel", cancel);
    return () => {
      window.removeEventListener("pointermove", handle);
      window.removeEventListener("pointerup", finish);
      window.removeEventListener("pointercancel", cancel);
    };
  }, []);
  const all = g.steps;
  const left = Math.min(...all.map((s) => s.x), Infinity),
    right = Math.max(...all.map((s) => s.x + W));
  const top = Math.min(...all.map((s) => s.y)),
    bottom = Math.max(...all.map((s) => s.y + H));
  const scale = Math.min(
    1.2,
    Math.max(
      0.28,
      Math.min((size.w - 58) / (right - left), (size.h - 120) / (bottom - top)),
    ),
  );
  const fitted = all.length
    ? {
        x: (size.w - (right + left) * scale) / 2,
        y: (size.h - (bottom + top) * scale) / 2 - 4,
        zoom: scale,
      }
    : { x: size.w / 2 - W / 2, y: 95, zoom: 1 };
  const v = camera ?? fitted;
  useLayoutEffect(() => {
    viewport.current = v;
  });
  function zoom(factor: number) {
    const n = Math.min(2, Math.max(0.22, v.zoom * factor)),
      ratio = n / v.zoom;
    move({
      x: size.w / 2 + (v.x - size.w / 2) * ratio,
      y: size.h / 2 + (v.y - size.h / 2) * ratio,
      zoom: n,
    });
  }
  const at = (x: number, y: number) => {
    const r = area.current!.getBoundingClientRect(),
      p = viewport.current;
    return { x: (x - r.left - p.x) / p.zoom, y: (y - r.top - p.y) / p.zoom };
  };
  function slide(ev: RPointer, s?: Step) {
    if (ev.button !== 0 || wire) return;
    const { clientX: x, clientY: y } = ev;
    let moved = false;
    activeDrag.current = (next, up) => {
      const dx = next.clientX - x,
        dy = next.clientY - y;
      if (!moved && Math.hypot(dx, dy) < 4) return;
      moved = true;
      if (!s) {
        move({ ...v, x: v.x + dx, y: v.y + dy });
        return;
      }
      const pos = {
        ...s,
        x: Math.round(s.x + dx / v.zoom),
        y: Math.round(s.y + dy / v.zoom),
      };
      move(v);
      if (up) {
        setDrag(undefined);
        e.edit(pos);
      } else setDrag(pos);
    };
  }
  function start(ev: RPointer, from: Kind, route?: Side) {
    ev.stopPropagation();
    ev.preventDefault();
    const picked = { from, route };
    setPointer(at(ev.clientX, ev.clientY));
    e.arm(picked);
    activeDrag.current = (next, up) => {
      if (!up) {
        setPointer(at(next.clientX, next.clientY));
        newWire(true);
        return;
      }
      const over = document
        .elementFromPoint(next.clientX, next.clientY)
        ?.closest<HTMLElement>("[data-node]")?.dataset.node as Kind | undefined;
      if (over && over !== from) e.connect({ ...picked, to: over });
      setPointer(undefined);
    };
  }
  function graphStep(id: Kind) {
    return drag?.id === id ? drag : step(g, id)!;
  }
  function select(id: Kind) {
    if (wire) {
      e.connect({ ...wire, to: id });
    } else e.pick(id);
  }
  function edge(w: Wire) {
    const start = graphStep(w.from),
      end = graphStep(w.to);
    const inactive = e.trial?.logs.find(
      (l) =>
        (l.id === w.from || l.id === w.to) &&
        ["blocked", "skipped"].includes(l.state),
    );
    const used = e.trial?.logs.some(
      (l) => l.id === w.to && l.state === "succeeded",
    );
    const focus = e.selected?.id === w.from || e.selected?.id === w.to;
    const d = curve(
      port(start, w.route),
      { x: end.x + W / 2, y: end.y },
      w.from === "stock" && end.y - start.y > H * 3,
    );
    return (
      <g
        key={w.from + w.to}
        className={
          "wf-link " +
          (hover === w
            ? "hover"
            : inactive
              ? "skip"
              : used
                ? "used"
                : focus
                  ? "focus"
                  : "")
        }
      >
        <path d={d} />
        <path
          className="wf-hit"
          d={d}
          onPointerDown={(evt) => evt.stopPropagation()}
          onClick={() => highlight(hover === w ? undefined : w)}
        />
      </g>
    );
  }
  const selectedEdge = g.wires.find((w) => w === hover);
  return (
    <div className={"wf-canvas-wrap" + (showLibrary ? " with-lib" : "")}>
      {showLibrary && (
        <aside className="wf-rail">
          <div className="wf-row">
            <h2>节点库</h2>
            <Tool
              icon={PanelLeft}
              label="收起节点库"
              action={() => toggle(false)}
            />
          </div>
          <label className="wf-search">
            <Search size={15} />
            <input
              value={search}
              placeholder="搜索节点"
              aria-label="搜索节点"
              onChange={(ev) => filter(ev.target.value)}
            />
          </label>
          <Palette
            editor={{
              ...e,
              pick: (id) => {
                e.pick(id);
                move(undefined);
                if (window.innerWidth < 1100) toggle(false);
              },
              add: (id) => {
                e.add(id);
                move(undefined);
                if (window.innerWidth < 1100) toggle(false);
              },
            }}
            search={search.trim()}
          />
          <div className="wf-pref">
            <label className="wf-checkline">
              <input
                type="checkbox"
                checked={e.automatic}
                onChange={(ev) => e.setAuto(ev.target.checked)}
              />
              自动连线
            </label>
            <p>
              {e.automatic
                ? "添加时按样例连接，可点线断开。"
                : "点下方端口，再选下游节点。"}
              每种节点限一个。
            </p>
          </div>
        </aside>
      )}
      <div
        ref={area}
        className="wf-board"
        role="region"
        aria-label="流程画布"
        onDragOver={(ev) => ev.preventDefault()}
        onDrop={(ev) => {
          ev.preventDefault();
          const id = ev.dataTransfer.getData(
            "application/x-orchmesh-node",
          ) as Kind;
          if (!kinds.includes(id)) return;
          const p = at(ev.clientX, ev.clientY);
          e.add(id, { x: p.x - W / 2, y: p.y - H / 2 });
          move(v);
        }}
      >
        <div
          className="wf-surface"
          style={{
            backgroundPosition: v.x + "px " + v.y + "px",
            backgroundSize:
              Math.max(12, 22 * v.zoom) +
              "px " +
              Math.max(12, 22 * v.zoom) +
              "px",
          }}
          onPointerDown={(ev) => {
            highlight(undefined);
            if (wire) {
              e.arm(undefined);
              return;
            }
            slide(ev);
          }}
          onPointerMove={(ev) => {
            if (wire && !connecting) setPointer(at(ev.clientX, ev.clientY));
          }}
        >
          <div
            className="wf-world"
            data-small={v.zoom < 0.65}
            style={{
              transform:
                "translate(" + v.x + "px," + v.y + "px) scale(" + v.zoom + ")",
            }}
          >
            <svg
              width="1"
              height="1"
              style={{ overflow: "visible", position: "absolute" }}
              aria-hidden
            >
              {g.wires.map(edge)}
              {wire && pointer && step(g, wire.from) && (
                <path
                  className="wf-preview"
                  d={curve(port(graphStep(wire.from), wire.route), pointer)}
                />
              )}
            </svg>
            {all.map((original) => {
              const s = graphStep(original.id);
              const id = s.id,
                selected = e.selected?.id === id,
                log = e.trial?.logs.find((l) => l.id === id);
              const issues = e.issues.filter((i) => i.id === id);
              const routes: (Side | undefined)[] =
                id === "condition"
                  ? ["yes", "no"]
                  : id === "output"
                    ? []
                    : [undefined];
              const connectable = wire && !canConnect(g, { ...wire, to: id });
              return (
                <div
                  key={id}
                  data-node={id}
                  data-current={selected}
                  data-state={log?.state}
                  data-target={connectable}
                  data-invalid={!!issues.length}
                  className="wf-node"
                  style={{ left: s.x, top: s.y, width: W, height: H }}
                  onPointerDown={(ev) => {
                    ev.stopPropagation();
                    slide(ev, original);
                  }}
                >
                  {id !== "input" && (
                    <button
                      type="button"
                      className="wf-port incoming"
                      title={"连接到" + s.name}
                      onPointerDown={(ev) => ev.stopPropagation()}
                      onClick={() => select(id)}
                    />
                  )}
                  <button
                    className="wf-node-body"
                    aria-label={"配置" + s.name}
                    onClick={() => select(id)}
                  >
                    <div className="wf-row">
                      <Icon id={id} size={21} />
                      <strong>{s.name || "未命名"}</strong>
                      {!!issues.length && (
                        <CircleAlert size={18} className="text-destructive" />
                      )}
                    </div>
                    {log ? (
                      <Status state={log.state} />
                    ) : (
                      <span className="wf-node-hint">{describe(s)}</span>
                    )}
                  </button>
                  {routes.map((route) => (
                    <button
                      type="button"
                      key={route ?? "out"}
                      className={"wf-port " + (route ?? "out")}
                      onPointerDown={(ev) => start(ev, id, route)}
                      title={
                        "从" +
                        s.name +
                        (route === "yes" ? "的“是”" : route ? "的“否”" : "") +
                        "连出"
                      }
                      onClick={(ev) => {
                        if (ev.detail === 0) e.arm({ from: id, route });
                      }}
                    >
                      {route && (
                        <b
                          data-hit={
                            log?.state === "succeeded"
                              ? log.output.partial === (route === "yes")
                              : undefined
                          }
                        >
                          {route === "yes" ? "是" : "否"}
                        </b>
                      )}
                    </button>
                  ))}
                </div>
              );
            })}
          </div>
          {!all.length && (
            <div
              className="wf-empty"
              onPointerDown={(ev) => ev.stopPropagation()}
            >
              <Workflow size={38} />
              <h2>从订单输入开始</h2>
              <p>先添加输入，再加入计算和交付节点。</p>
              <button onClick={() => e.add("input")}>
                <Plus size={16} />
                添加订单输入
              </button>
            </div>
          )}
        </div>
        <div className="wf-top-left">
          <div className="wf-floating">
            {!showLibrary && (
              <Tool
                icon={PanelLeft}
                label="打开节点库"
                action={() => toggle(true)}
              />
            )}
            <HistoryControls editor={e} />
            <i />
            <Tool
              icon={LayoutDashboard}
              label="自动排版"
              action={() => {
                e.sort();
                move(undefined);
              }}
            />
          </div>
          <CheckButton editor={e} />
        </div>
        <div className="wf-floating wf-camera">
          <Tool icon={Minus} label="缩小" action={() => zoom(0.85)} />
          <button title="恢复 100%" onClick={() => zoom(1 / v.zoom)}>
            {Math.round(v.zoom * 100)}%
          </button>
          <Tool icon={Plus} label="放大" action={() => zoom(1.18)} />
          <i />
          <Tool
            icon={Maximize}
            label="适应画布"
            action={() => move(undefined)}
          />
        </div>
        {wire ? (
          <div className="wf-hint">
            从{titles[wire.from]}连出，选择下游节点
            <Tool label="取消连接" icon={X} action={() => e.arm(undefined)} />
          </div>
        ) : selectedEdge ? (
          <div className="wf-hint">
            {titles[selectedEdge.from]} → {titles[selectedEdge.to]}
            <Tool
              icon={Unplug}
              label="断开连线"
              action={() => {
                e.cut(selectedEdge);
                highlight(undefined);
              }}
            />
            <Tool icon={X} label="取消" action={() => highlight(undefined)} />
          </div>
        ) : (
          <span className="wf-counter">
            {g.steps.length} 个节点 · {g.wires.length} 条连线
          </span>
        )}
      </div>
    </div>
  );
}
