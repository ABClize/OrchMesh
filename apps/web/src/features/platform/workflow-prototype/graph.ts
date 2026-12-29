// Disposable editor experiment. This schema is deliberately local to the preview.
import dagre from "@dagrejs/dagre";

export const kinds = [
  "input",
  "pack",
  "stock",
  "condition",
  "packaging",
  "full",
  "merge",
  "output",
] as const;
export type Kind = (typeof kinds)[number];
export type Side = "yes" | "no";
export type Wire = { from: Kind; to: Kind; route?: Side };
export type Point = { x: number; y: number };
export type Step = Point & {
  id: Kind;
  name: string;
  fields: Record<string, string>;
  version?: string;
  content?: string;
  warehouse?: boolean;
  shipping?: boolean;
  threshold?: number;
};
export type Graph = { title: string; steps: Step[]; wires: Wire[] };
export type Preset = "shipping" | "packing" | "empty";
export const titles: Record<Kind, string> = {
  input: "订单输入",
  pack: "计算装箱",
  stock: "核对库存",
  condition: "判断尾箱空位",
  packaging: "包装建议",
  full: "整箱说明",
  merge: "汇合分支",
  output: "交付结果",
};
export const labels: Record<string, string> = {
  cups: "总杯数",
  capacity: "每箱容量",
  warehouse: "仓库",
  boxes: "箱数",
  last_box_cups: "尾箱杯数",
  empty_slots: "空位",
  available_boxes: "可用箱数",
  sufficient: "库存充足",
  full_boxes: "满箱数",
  advice: "包装说明",
  partial: "符合条件",
  yes: "是分支",
  no: "否分支",
  report: "文字摘要",
};
export const versions: Record<string, string> = {
  "stock-v3": "库存助手 v3",
  "stock-v4": "库存助手 v4",
  "report-v1": "库存摘要助手 v1",
  "packing-v2": "包装助手 v2",
  "packing-v3": "包装助手 v3",
};
export const WIDTH = 212,
  HEIGHT = 86;
const base = ["cups", "capacity"];
const numbers = ["boxes", "last_box_cups", "empty_slots"];
const fields: Record<Kind, Record<string, string>> = {
  input: {},
  pack: { cups: "input.cups", capacity: "input.capacity" },
  stock: { warehouse: "input.warehouse" },
  condition: { empty_slots: "pack.empty_slots" },
  packaging: {
    cups: "input.cups",
    capacity: "input.capacity",
    boxes: "pack.boxes",
    last_box_cups: "pack.last_box_cups",
    empty_slots: "pack.empty_slots",
  },
  full: {},
  merge: { yes: "packaging.advice", no: "full.advice" },
  output: {
    boxes: "pack.boxes",
    last_box_cups: "pack.last_box_cups",
    empty_slots: "pack.empty_slots",
  },
};
const additional = {
  available_boxes: "stock.available_boxes",
  advice: "merge.advice",
};
export function toggleShipping(s: Step, shipping: boolean) {
  const next = { ...s.fields };
  if (shipping) Object.assign(next, additional);
  else for (const key in additional) delete next[key];
  return { ...s, shipping, fields: next };
}
export function outputs(s: Step): string[] {
  switch (s.id) {
    case "input":
      return s.warehouse ? [...base, "warehouse"] : base;
    case "pack":
      return numbers;
    case "stock":
      return [s.version === "report-v1" ? "report" : "available_boxes"];
    case "condition":
      return ["partial"];
    case "output":
      return s.shipping
        ? [...numbers, "available_boxes", "sufficient", "advice"]
        : numbers;
    default:
      return ["advice"];
  }
}
export function dataType(key: string) {
  if (["advice", "warehouse", "yes", "no", "report"].includes(key))
    return "文本";
  if (["sufficient", "partial"].includes(key)) return "布尔";
  return "整数";
}
export function step(g: Graph, id: Kind) {
  return g.steps.find((s) => s.id === id);
}
export function source(g: Graph, ref: string) {
  const [id, field] = ref.split(".");
  return (
    (step(g, id as Kind)?.name || titles[id as Kind]) + " · " + labels[field]
  );
}
const path: Wire[] = [
  { from: "input", to: "pack" },
  { from: "pack", to: "stock" },
  { from: "pack", to: "condition" },
  { from: "condition", route: "yes", to: "packaging" },
  { from: "condition", route: "no", to: "full" },
  { from: "packaging", to: "merge" },
  { from: "full", to: "merge" },
  { from: "stock", to: "output" },
  { from: "merge", to: "output" },
];
const direct: Wire = { from: "pack", to: "output" };
export function parents(g: Graph, id: Kind) {
  const visited = new Set<Kind>();
  const walk = (to: Kind) => {
    g.wires.forEach((w) => {
      if (w.to === to && !visited.has(w.from)) {
        visited.add(w.from);
        walk(w.from);
      }
    });
  };
  walk(id);
  return visited;
}
export function candidates(g: Graph, id: Kind, field: string) {
  const upstream = parents(g, id);
  return g.steps.flatMap((s) =>
    upstream.has(s.id)
      ? outputs(s)
          .filter((key) => {
            // Quantities have different meanings even though JSON stores them as integers.
            if (id === "condition")
              return s.id === "pack" && numbers.includes(key);
            if (id === "merge")
              return key === "advice" && ["full", "packaging"].includes(s.id);
            if (field === "advice") return s.id === "merge" && key === field;
            if (field === "available_boxes")
              return s.id === "stock" && key === field;
            return (
              key === field &&
              s.id === (numbers.includes(field) ? "pack" : "input")
            );
          })
          .map((key) => s.id + "." + key)
      : [],
  );
}
export function canConnect(g: Graph, wire: Wire) {
  const { from, to, route } = wire;
  if (from === to || parents(g, from).has(to)) return "连线会形成循环";
  if (to === "input" || from === "output") return "开始和结束的连线方向有误";
  if (g.wires.some((w) => w.from === from && w.to === to))
    return "这两个节点已经相连";
  if (route && g.wires.some((w) => w.from === from && w.route === route))
    return "这个分支已经连出，请先断开原连线";
  if (from === "condition" && !route) return "请从对应条件端口连线";
  return "";
}

export function sortSteps(g: Graph) {
  const done = new Set<Kind>();
  const result: Step[] = [];
  for (let i = 0; i < g.steps.length; i++) {
    const ready = g.steps.filter(
      (s) =>
        !done.has(s.id) &&
        g.wires.every((w) => w.to !== s.id || done.has(w.from)),
    );
    if (!ready.length) break;
    for (const s of ready) {
      done.add(s.id);
      result.push(s);
    }
  }
  return result;
}
export function layout(g: Graph): Graph {
  const d = new dagre.graphlib.Graph()
    .setGraph({ rankdir: "TB", nodesep: 54, ranksep: 60 })
    .setDefaultEdgeLabel(() => ({}));
  for (const s of g.steps) d.setNode(s.id, { width: WIDTH, height: HEIGHT });
  for (const w of g.wires) d.setEdge(w.from, w.to);
  dagre.layout(d);
  // Leave the two lanes and the yes/no exits in a stable reading order.
  const standard =
    g.steps.length === 8 &&
    g.wires.length === path.length &&
    path.every((w) =>
      g.wires.some(
        (e) => e.from === w.from && e.to === w.to && e.route === w.route,
      ),
    );
  const fixed: Record<Kind, [number, number]> = {
    input: [197, 0],
    pack: [197, 120],
    stock: [0, 250],
    condition: [397, 250],
    packaging: [259, 390],
    full: [535, 390],
    merge: [397, 520],
    output: [197, 650],
  };
  return {
    ...g,
    steps: g.steps.map((s) => {
      const point = d.node(s.id);
      const [x, y] = standard
        ? fixed[s.id]
        : [point.x - WIDTH / 2, point.y - HEIGHT / 2];
      return { ...s, x, y };
    }),
  };
}
export function add(g: Graph, id: Kind, position?: Point, auto = true): Graph {
  if (step(g, id)) return g;
  const shipping =
    id === "stock" ||
    id === "merge" ||
    !!step(g, "stock") ||
    !!step(g, "merge");
  let n: Step = { id, name: titles[id], x: 0, y: 0, fields: { ...fields[id] } };
  if (id === "input") n.warehouse = shipping;
  if (id === "output" && shipping) n = toggleShipping(n, true);
  if (id === "stock") n.version = "stock-v3";
  if (id === "packaging") n.version = "packing-v2";
  if (id === "condition") n.threshold = 0;
  if (id === "full") n.content = "全部装满。";
  const next: Graph = {
    ...g,
    steps: [
      ...g.steps.map((s) => {
        if (id === "stock" && s.id === "input")
          return { ...s, warehouse: true };
        if (
          (id === "stock" || id === "merge") &&
          s.id === "output" &&
          !s.shipping
        )
          return toggleShipping(s, true);
        return s;
      }),
      n,
    ],
    wires: [...g.wires],
  };
  if (auto && shipping)
    next.wires = next.wires.filter(
      (w) => !(w.from === "pack" && w.to === "output"),
    );
  if (auto)
    for (const w of shipping ? path : [...path.slice(0, -2), direct]) {
      if (
        (w.from === id || w.to === id) &&
        step(next, w.from) &&
        step(next, w.to) &&
        !canConnect(next, w)
      )
        next.wires.push(w);
    }
  if (position) {
    Object.assign(n, position);
    return next;
  }
  if (!g.steps.length) return next;
  return layout(next);
}
export function preset(p: Preset): Graph {
  const ids: readonly Kind[] =
    p === "empty" ? [] : p === "shipping" ? kinds : ["input", "pack", "output"];
  const title =
    p === "packing"
      ? "装箱复核"
      : p === "shipping"
        ? "出货复核"
        : "未命名工作流";
  return ids.reduce<Graph>((g, id) => add(g, id), {
    title,
    steps: [],
    wires: [],
  });
}
export function fingerprint(g: Graph) {
  return JSON.stringify({
    title: g.title,
    steps: g.steps.map((s) => ({ ...s, x: 0, y: 0 })),
    wires: g.wires,
  });
}
export type Issue = { id: Kind; message: string };
export function validate(g: Graph): Issue[] {
  const issues: Issue[] = [];
  const warn = (id: Kind, message: string) => issues.push({ id, message });
  const all = sortSteps(g);
  if (all.length !== g.steps.length)
    warn("input", "连线形成循环，请检查前置节点");
  if (!g.title.trim()) warn("input", "请填写流程名称");
  const end = step(g, "output");
  if (!step(g, "input")) warn("input", "请添加订单输入");
  if (!end) warn("output", "请添加交付结果");
  const dependencies = parents(g, "output");
  for (const s of g.steps) {
    const id = s.id;
    if (!s.name.trim()) warn(id, "节点名称不能为空");
    if (id !== "input" && !parents(g, id).has("input"))
      warn(id, "缺少从订单输入到这里的连线");
    if (id !== "output" && end && !dependencies.has(id))
      warn(id, "没有连到交付结果");
    if (id === "condition") {
      if (!Number.isSafeInteger(s.threshold) || Number(s.threshold) < 0)
        warn(id, "比较值需要非负整数");
      for (const route of ["yes", "no"])
        if (!g.wires.some((w) => w.from === id && w.route === route))
          warn(id, "请连接“" + (route === "yes" ? "是" : "否") + "”分支");
    }
    if (id === "full" && !s.content?.trim()) warn(id, "请填写分支说明");
    if (id === "full" && s.content?.trim().startsWith("全部装满")) {
      const condition = step(g, "condition");
      if (
        condition?.threshold !== 0 ||
        condition.fields.empty_slots !== "pack.empty_slots" ||
        !g.wires.some((w) => w.route === "no" && w.to === "full")
      )
        warn(id, "当前分支不一定满箱，请改写说明，例如“无需额外包装建议”。");
    }
    if (id === "stock" && s.version === "report-v1")
      warn(id, "此助手只交付文字，无法核验可用箱数");
    if (id === "stock" && !parents(g, id).has("pack"))
      warn(id, "库存查询须在计算装箱后执行");
    if (
      ["packaging", "full"].includes(id) &&
      !g.wires.some((w) => w.to === id && w.from === "condition")
    )
      warn(id, "请从条件节点连接一条分支");
    if (id === "merge") {
      const incoming = g.wires.filter((w) => w.to === id);
      if (
        incoming.length !== 2 ||
        !incoming.every((w) => ["full", "packaging"].includes(w.from))
      )
        warn(id, "请汇合两条互斥分支");
      for (const w of incoming) {
        const route = g.wires.find(
          (e) => e.from === "condition" && e.to === w.from,
        )?.route;
        if (route && s.fields[route] !== w.from + ".advice")
          warn(
            id,
            "分支连线与“" +
              (route === "yes" ? "是" : "否") +
              "”的字段来源不一致",
          );
      }
    }
    if (id === "output") {
      if (!s.shipping && (step(g, "stock") || step(g, "merge")))
        warn(id, "请切换为出货结果，或移除多余的库存和包装分支");
      if (!parents(g, id).has("pack")) warn(id, "请先连接计算装箱");
    }
    if (
      id !== "merge" &&
      g.wires.some((w) => w.to === id && ["full", "packaging"].includes(w.from))
    )
      warn(id, "互斥分支必须先汇合再传给下游");
    if (
      id !== "packaging" &&
      id !== "full" &&
      g.wires.some((w) => w.from === "condition" && w.to === id)
    )
      warn(id, "请将条件出口接到包装建议或整箱说明");
    for (const [field, ref] of Object.entries(s.fields)) {
      if (!candidates(g, id, field).includes(ref))
        warn(
          id,
          labels[field] +
            "缺少有效来源" +
            (ref ? "，请检查 " + source(g, ref) : ""),
        );
    }
  }
  return issues;
}
