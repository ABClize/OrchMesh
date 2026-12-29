import {
  fingerprint,
  parents,
  sortSteps,
  step,
  validate,
  labels,
  dataType,
  type Graph,
  type Kind,
  type Step,
} from "./graph";

export type Sample = {
  cups: string;
  capacity: string;
  warehouse: string;
  stock: string;
  mode: "ok" | "failed" | "waiting" | "invalid";
};
export const sample: Sample = {
  cups: "38",
  capacity: "9",
  warehouse: "东仓",
  stock: "6",
  mode: "ok",
};
export type Values = Record<string, number | string | boolean>;
export type Log = {
  id: Kind;
  state: "succeeded" | "skipped" | "waiting" | "failed" | "blocked";
  inputs: Values;
  output: Values;
  error?: string;
};
export type Trial = {
  sample: Sample;
  signature: string;
  logs: Log[];
  scope: "whole" | "until" | "only";
  target: Kind;
  status: "succeeded" | "waiting" | "failed";
  summary: string;
};
export const states = {
  succeeded: "已完成",
  skipped: "已跳过",
  waiting: "等待中",
  failed: "失败",
  blocked: "未执行",
};
export function show(v: Values[string]) {
  return typeof v === "boolean" ? (v ? "是" : "否") : String(v);
}
function number(value: string, key: string, zero = false) {
  const n = Number(value);
  if (
    !/^\d+$/.test(value) ||
    !Number.isSafeInteger(n) ||
    n < (zero ? 0 : 1) ||
    n > 1e9
  )
    throw Error(labels[key] + "须为 " + (zero ? 0 : 1) + " 到 10 亿的整数");
  return n;
}
function manualValues(s: Step, raw: Record<string, string>) {
  const values: Values = {};
  for (const k in s.fields) {
    const v = raw[k] ?? "";
    if (dataType(k) === "整数")
      values[k] = number(v, k, ["available_boxes", "empty_slots"].includes(k));
    else if (!v.trim() && s.id !== "merge") throw Error("请填写" + labels[k]);
    else if (v.trim()) values[k] = v.trim();
  }
  return values;
}
export function simulate(
  g: Graph,
  order: Sample,
  scope: Trial["scope"],
  target: Kind,
  manual: Record<string, string> = {},
  pending?: Trial,
): Trial {
  const logs: Log[] = [];
  const only = scope === "only";
  const scopeIds = parents(g, target);
  scopeIds.add(target);
  const run: Trial = {
    signature: fingerprint(g),
    sample: { ...order },
    logs,
    scope,
    target,
    status: "succeeded",
    summary: "",
  };
  const relevant = only
    ? [step(g, target)!]
    : sortSteps(g).filter((s) => scope === "whole" || scopeIds.has(s.id));
  const issue = validate(g).find(
    (i) =>
      scope === "whole" ||
      (!only && scopeIds.has(i.id) && i.message !== "没有连到交付结果"),
  );
  if (issue) return { ...run, status: "failed", summary: issue.message };
  const logFor = (id: Kind) => logs.find((l) => l.id === id);
  for (const s of relevant) {
    const id = s.id;
    const prior = pending?.logs.find((row) => row.id === id);
    if (prior && prior.state !== "waiting" && prior.state !== "blocked") {
      logs.push(prior);
      continue;
    }
    const log: Log = { id, inputs: {}, output: {}, state: "succeeded" };
    logs.push(log);
    const needs = only ? [] : g.wires.filter((w) => w.to === id);
    if (
      needs.some((w) =>
        ["blocked", "waiting", "failed"].includes(
          logFor(w.from)?.state ?? "blocked",
        ),
      )
    ) {
      log.state = "blocked";
      continue;
    }
    if (
      needs.some(
        (w) =>
          w.route && logFor(w.from)?.output.partial !== (w.route === "yes"),
      )
    ) {
      log.state = "skipped";
      continue;
    }
    try {
      if (only) log.inputs = prior?.inputs ?? manualValues(s, manual);
      else
        for (const [key, ref] of Object.entries(s.fields)) {
          const [owner, field] = ref.split(".");
          const val = logFor(owner as Kind)?.output[field];
          if (val !== undefined) log.inputs[key] = val;
          else if (id !== "merge") throw Error(labels[key] + " 没有取得值");
        }
      const m = log.inputs;
      switch (id) {
        case "input": {
          m.cups = number(order.cups, "cups");
          m.capacity = number(order.capacity, "capacity");
          if (s.warehouse) {
            if (!order.warehouse.trim() || order.warehouse.length > 100)
              throw Error("请填写 1 到 100 字的仓库名");
            m.warehouse = order.warehouse;
          }
          log.output = { ...m };
          break;
        }
        case "pack": {
          const cups = Number(m.cups),
            capacity = Number(m.capacity);
          if (!cups || !capacity) throw Error("总杯数和容量必须为正整数");
          const boxes = Math.ceil(cups / capacity);
          log.output = {
            boxes,
            last_box_cups: cups - (boxes - 1) * capacity,
            empty_slots: capacity * boxes - cups,
          };
          break;
        }
        case "condition":
          if (!Number.isSafeInteger(s.threshold) || Number(s.threshold) < 0)
            throw Error("请填写比较值");
          log.output = { partial: Number(m.empty_slots) > Number(s.threshold) };
          break;
        case "stock":
          if (s.version === "report-v1")
            throw Error("只有文字摘要，无法核验可用箱数");
          if (order.mode === "waiting") {
            log.state = "waiting";
            break;
          }
          if (order.mode === "failed")
            throw Error("模拟库存服务不可用，未获得库存原件");
          if (order.mode === "invalid")
            throw Error("模拟原件缺少 available_boxes");
          log.output = {
            available_boxes: number(order.stock, "available_boxes", true),
          };
          break;
        case "packaging":
          m.full_boxes = Number(m.boxes) - (Number(m.empty_slots) > 0 ? 1 : 0);
          log.output = {
            advice:
              s.version === "packing-v3"
                ? "用缓冲材料逐杯包裹，再填实空位。"
                : "用隔板分开杯子，填充尾箱空位。",
          };
          break;
        case "full":
          if (!s.content?.trim()) throw Error("请填写分支说明");
          log.output = { advice: s.content };
          break;
        case "merge":
          if (Object.keys(m).length !== 1)
            throw Error("汇合时只取实际执行的一支，请填写其中一项");
          log.output = { advice: m.yes ?? m.no };
          break;
        case "output":
          log.output = { ...m };
          if (s.shipping)
            log.output.sufficient =
              Number(m.available_boxes) >= Number(m.boxes);
          run.summary =
            "共需 " +
            m.boxes +
            " 箱，尾箱 " +
            m.last_box_cups +
            " 杯，空 " +
            m.empty_slots +
            " 位。" +
            (s.shipping
              ? "可用 " +
                m.available_boxes +
                " 箱，库存" +
                (log.output.sufficient ? "充足" : "不足") +
                "。"
              : "");
      }
    } catch (err) {
      log.state = "failed";
      log.error = (err as Error).message;
      run.status = "failed";
      run.summary = s.name + " · " + log.error;
    }
  }
  if (run.status !== "failed" && logs.some((l) => l.state === "waiting")) {
    run.status = "waiting";
    run.summary = "等待库存助手返回，暂时无法判断库存。";
  }
  if (!run.summary)
    run.summary =
      logFor(target)?.state === "skipped"
        ? "未命中此分支，已跳过。"
        : only
          ? "仅测试当前节点，未执行上游。"
          : "已运行到所选节点。";
  return run;
}
