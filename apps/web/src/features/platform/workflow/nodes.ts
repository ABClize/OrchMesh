import type { GraphNode, Operation, Port, WorkflowGraph } from "./types";

export const titles: Record<Operation, string> = {
  input: "工作流输入",
  output: "交付结果",
  agent: "智能体",
  human: "人工复核",
  subflow: "子流程",
  mcp: "MCP 工具",
  extract: "提取 JSON 字段",
  text: "文本模板",
  math: "整数运算",
  condition: "条件判断",
  merge: "汇合分支",
  note: "便签",
};
export const operations = Object.keys(titles) as Operation[];
export const descriptions: Record<Operation, string> = {
  input: "主助手发起工作流前需要收集的字段。",
  output: "将选定的字段交给主助手，作为工作流结果。",
  subflow: "调用已发布的工作流，按固定版本返回各字段。",
  mcp: "使用个人连接，执行到这里时调用指定工具。",
  extract: "从 JSON 对象中读取一个字段，按指定类型交给下游。",
  agent: "按任务要求使用已绑定的技能和 MCP，交付分析结果。",
  human: "由任务发起人复核。可连接条件，未连接时每次都需确认。",
  text: "使用 {字段名} 插入上游的值。",
  math: "对两个整数进行运算。整除结果向下取整。",
  condition: "比较一个整数与阈值，成立时走“是”分支，否则走“否”分支。",
  merge: "汇合同一条件的两条分支，只读取实际执行的一支。",
  note: "在画布上添加说明。便签不会参与执行。",
};
export const commonSteps: Operation[] = [
  "input",
  "agent",
  "condition",
  "human",
  "output",
];

export const portLabels: Record<string, string> = {
  partial: "条件成立",
  advice: "文本",
  report: "报告",
  reviewed: "已复核",
  required: "需要复核",
  result: "结果",
  source: "JSON 文本",
  value: "比较字段",
  yes: "是",
  no: "否",
  a: "左值",
  b: "右值",
  when: "执行条件",
  needs: "等待",
  done: "完成",
  add: "添加字段",
};
export const typeNames: Record<Port["type"], string> = {
  quantity: "正整数",
  integer: "整数",
  text: "文本",
  boolean: "是或否",
  branch: "条件分支",
  any: "任意",
  control: "执行顺序",
};
export const dynamic = (node: GraphNode) =>
  ["agent", "text", "output"].includes(node.operation);
export const conditional = (node: GraphNode) =>
  ["agent", "text", "mcp", "subflow"].includes(node.operation);
export function validKey(key: string) {
  return (
    /^[a-zA-Z][a-zA-Z0-9_]{0,39}$/.test(key) &&
    !(key in Object.prototype) &&
    !["prototype", "when", "done", "needs", "add"].includes(key)
  );
}
const placeholder = /\{([a-zA-Z][a-zA-Z0-9_]*)\}/g;
// Drafts and exports contain only regular input mappings. Keep track of
// fields introduced during this edit, so deleting text never deletes a
// manual field, an imported mapping, or a wire.
const generated = Symbol("template parameters");
type EditableNode = GraphNode & { [generated]?: string[] };

export function contentPatch(
  node: EditableNode,
  content: string,
): Partial<EditableNode> {
  if (node.operation !== "text") return { content };
  const fields = { ...node.fields };
  const names = new Set(Array.from(content.matchAll(placeholder), (m) => m[1]));
  const implicit = (node[generated] ?? []).filter((key) => {
    if (fields[key] !== "") return false;
    if (names.has(key)) return true;
    delete fields[key];
    return false;
  });
  let size = Object.keys(fields).length;
  for (const key of names) {
    if (size >= 32) break;
    if (validKey(key) && !Object.hasOwn(fields, key)) {
      fields[key] = "";
      implicit.push(key);
      size++;
    }
  }
  return { content, fields, [generated]: implicit };
}

function field(key: string, type: Port["type"]): Port {
  return { key, label: key, type };
}
function port(key: string, type: Port["type"]): Port {
  return {
    key,
    label: portLabels[key] ?? key,
    type,
  };
}
const inputs: Partial<Record<Operation, Record<string, Port["type"]>>> = {
  condition: { value: "integer" },
  human: { report: "text", required: "boolean" },
  merge: { yes: "text", no: "text" },
  math: { a: "integer", b: "integer" },
  extract: { source: "text" },
};
const outputs: Partial<Record<Operation, Record<string, Port["type"]>>> = {
  human: { advice: "text", reviewed: "boolean" },
  condition: { partial: "boolean", yes: "branch", no: "branch" },
  math: { result: "integer" },
  mcp: { result: "text" },
  merge: { advice: "text" },
  text: { advice: "text" },
  agent: { advice: "text" },
};

export function orderedFields(values: Record<string, unknown>) {
  return Object.keys(values);
}
export function orderedEntries(
  data?: Record<string, unknown> | null,
): [string, unknown][] {
  return data ? orderedFields(data).map((key) => [key, data[key]]) : [];
}
export function inputPorts(node: GraphNode): Port[] {
  const ports = dynamic(node)
    ? orderedFields(node.fields).map((k) => field(k, "any"))
    : node.operation === "subflow"
      ? Object.entries(node.subflow?.inputs ?? {}).map(([k, t]) => field(k, t))
      : node.operation === "mcp"
        ? Object.entries(node.tool?.parameters ?? {}).map(([key, type]) => ({
            key,
            type,
            label: key + (node.tool?.required.includes(key) ? "" : "（可选）"),
          }))
        : Object.entries(inputs[node.operation] ?? {}).map(([k, t]) =>
            port(k, t),
          );
  if (node.operation === "human")
    ports.push(
      ...orderedFields(node.fields)
        .filter((key) => !["report", "required"].includes(key))
        .map((key) => field(key, "any")),
    );
  if ((dynamic(node) || node.operation === "human") && ports.length < 32)
    ports.push(port("add", "any"));
  if (conditional(node)) ports.push(port("when", "branch"));
  if (!["input", "note"].includes(node.operation))
    ports.push(port("needs", "control"));
  return ports;
}
export function outputPorts(node: GraphNode): Port[] {
  const data =
    node.operation === "agent" && Object.keys(node.report_fields ?? {}).length
      ? node.report_fields
      : node.operation === "input"
        ? node.inputs
        : node.operation === "subflow"
          ? node.subflow?.outputs
          : node.operation === "extract"
            ? { result: node.result_kind ?? "text" }
            : outputs[node.operation];
  const make =
    node.operation === "input" ||
    node.operation === "subflow" ||
    (node.operation === "agent" && Object.keys(node.report_fields ?? {}).length)
      ? field
      : port;
  const ports = Object.entries(data ?? {}).map(([k, t]) => make(k, t));
  if (!["note", "output"].includes(node.operation) && !node.when)
    ports.push(port("done", "control"));
  return ports;
}
function find(graph: WorkflowGraph, id: string) {
  return graph.nodes.find((n) => n.id === id);
}
export function resolvedInputs(graph: WorkflowGraph, node: GraphNode): Port[] {
  if (node.operation === "input")
    return outputPorts(node).filter((p) => p.type !== "control");
  return inputPorts(node)
    .filter(
      (p) =>
        !["when", "needs", "add"].includes(p.key) &&
        !(
          node.operation === "human" &&
          p.key === "required" &&
          !node.fields.required
        ) &&
        !(
          node.operation === "mcp" && Object.hasOwn(node.constants ?? {}, p.key)
        ) &&
        (node.operation !== "mcp" ||
          node.tool?.required.includes(p.key) ||
          !!node.fields[p.key]),
    )
    .map((p) => {
      if (p.type !== "any") return p;
      const [id, key] = node.fields[p.key].split(".");
      const source = find(graph, id);
      const output = source && outputPorts(source).find((o) => o.key === key);
      return { ...p, type: output?.type ?? "text" };
    });
}
export function createNode(
  operation: Operation,
  x: number,
  y: number,
  nodes: GraphNode[],
): GraphNode {
  let id: string = operation;
  for (let i = 2; nodes.some((node) => node.id === id); i++)
    id = operation + "_" + i;
  const name =
    titles[operation] +
    (operation === id ? "" : " " + id.slice(operation.length + 1));
  const node: GraphNode = { id, name, operation, x, y, fields: {} };
  if (operation === "input") node.inputs = {};
  if (operation === "condition") {
    node.operator = ">";
    node.threshold = 0;
  }
  if (operation === "math") node.operator = "+";
  return node;
}

// Materialize ordinary wires so publishing, undo and access checks use the
// same field mappings as hand wiring. Never guess across parallel branches.
export function previousResult(
  graph: WorkflowGraph,
  node: GraphNode,
  selected: string[] | null,
) {
  if (node.operation === "input") node.inputs = { request: "text" };
  if (node.operation === "agent")
    node.content = "根据收到的资料完成任务，说明结论、依据和待确认事项。";
  if (!selected || !["agent", "human", "output"].includes(node.operation))
    return;
  const used = new Set(graph.nodes.flatMap(depends));
  const sources = graph.nodes.filter(
    (n) => n.operation !== "note" && !used.has(n.id),
  );
  const source =
    selected.length === 1
      ? find(graph, selected[0])
      : !selected.length && sources.length === 1
        ? sources[0]
        : undefined;
  if (
    !source ||
    source.when ||
    !["input", "agent", "human", "merge", "subflow", "text"].includes(
      source.operation,
    )
  )
    return;
  const ports = outputPorts(source).filter(
    (p) => p.type !== "control" && p.type !== "branch",
  );
  if (!ports.length || ports.length > 32) return;
  if (node.operation === "human") {
    const texts = ports.filter((p) => p.type === "text");
    const report =
      texts.find((p) => p.key === "report") ??
      (texts.length === 1 ? texts[0] : undefined);
    if (!report) return;
    node.fields = { report: source.id + "." + report.key };
    for (const item of ports) {
      if (item !== report)
        node.fields[freeKey(node, item.key)] = source.id + "." + item.key;
    }
  } else {
    node.fields = Object.fromEntries(
      ports.map((p) => [p.key, source.id + "." + p.key]),
    );
  }
  return source;
}

export function depends(node: GraphNode) {
  const refs = Object.values(node.fields);
  if (node.when) refs.push(node.when);
  return [
    ...(node.needs ?? []),
    ...refs.filter(Boolean).map((r) => r.split(".")[0]),
  ];
}
export function ancestors(graph: WorkflowGraph, id: string) {
  const seen = new Set<string>();
  const visit = (key: string) => {
    const node = find(graph, key);
    if (!node || seen.has(key)) return;
    seen.add(key);
    depends(node).forEach(visit);
  };
  visit(id);
  return seen;
}

function incompatible(from: GraphNode, p: Port, to: GraphNode, q: Port) {
  const targetKey = q.key;
  if (!["add", "when", "needs"].includes(targetKey) && !validKey(targetKey))
    return "字段名不可用";
  if (
    p.type !== q.type &&
    !(
      ["integer", "quantity"].includes(p.type) &&
      ["integer", "quantity"].includes(q.type)
    ) &&
    !(q.type === "any" && !["branch", "control"].includes(p.type))
  )
    return "端口类型不兼容";
  if (
    to.operation === "human" &&
    targetKey === "required" &&
    from.operation !== "condition"
  )
    return "请连接条件判断的结果";
  if (targetKey === "needs") return "";
  if (from.when && to.operation !== "merge") return "条件分支必须先汇合";
  if (
    to.operation === "merge" &&
    (!from.when || from.when.split(".")[1] !== targetKey)
  )
    return "请选择对应的条件分支";
  return "";
}
export function connectionError(
  graph: WorkflowGraph,
  source: string,
  sourceKey: string,
  target: string,
  targetKey: string,
) {
  const from = find(graph, source),
    to = find(graph, target);
  if (!from || !to) return "节点已移除";
  const p = outputPorts(from).find((p) => p.key === sourceKey),
    q = inputPorts(to).find((p) => p.key === targetKey);
  if (!p || !q) return "端口已移除";
  return (
    incompatible(from, p, to, q) ||
    (ancestors(graph, source).has(target) ? "连线会形成循环" : "")
  );
}

// The mapping view can display many ports. Walk the graph once per source,
// rather than again for every option in every dropdown.
export function sourceOptions(graph: WorkflowGraph) {
  const all = graph.nodes.flatMap((n) => {
    const before = ancestors(graph, n.id);
    const duplicate = graph.nodes.some((o) => o !== n && o.name === n.name);
    return outputPorts(n).map((p) => ({
      n,
      p,
      before,
      ref: n.id + "." + p.key,
      label: n.name + (duplicate ? " (" + n.id + ")" : "") + " · " + p.label,
    }));
  });
  return (target: GraphNode, key: string) => {
    const q = inputPorts(target).find((p) => p.key === key);
    return q
      ? all.filter(
          ({ n, p, before }) =>
            !before.has(target.id) && !incompatible(n, p, target, q),
        )
      : [];
  };
}
function replace(graph: WorkflowGraph, node: GraphNode) {
  return {
    ...graph,
    nodes: graph.nodes.map((n) => (n.id === node.id ? node : n)),
  };
}
function freeKey(node: GraphNode, preferred: string) {
  let key = preferred;
  for (
    let n = 2;
    Object.hasOwn(node.fields, key) ||
    (node.operation === "human" && ["report", "required"].includes(key));
    n++
  )
    key = preferred.slice(0, 36) + "_" + n;
  return key;
}
export function connect(
  graph: WorkflowGraph,
  source: string,
  sourceKey: string,
  target: string,
  targetKey: string,
) {
  if (connectionError(graph, source, sourceKey, target, targetKey))
    return graph;
  const node = find(graph, target)!;
  const ref = source + "." + sourceKey;
  if (targetKey === "when") return replace(graph, { ...node, when: ref });
  if (targetKey === "needs")
    return node.needs?.includes(source)
      ? graph
      : replace(graph, { ...node, needs: [...(node.needs ?? []), source] });
  let key = targetKey;
  if (key === "add") {
    const origin = find(graph, source);
    const preferred =
      origin?.operation === "extract" &&
      origin.content &&
      validKey(origin.content)
        ? origin.content
        : sourceKey;
    key = freeKey(node, preferred);
  }
  const next = { ...node, fields: { ...node.fields, [key]: ref } };
  if (node.constants && Object.hasOwn(node.constants, key)) {
    next.constants = { ...node.constants };
    delete next.constants[key];
  }
  return replace(graph, next);
}
export function disconnect(
  graph: WorkflowGraph,
  source: string,
  sourceKey: string,
  target: string,
  targetKey: string,
) {
  const node = find(graph, target);
  if (!node) return graph;
  const ref = source + "." + sourceKey;
  if (targetKey === "when" && node.when === ref)
    return replace(graph, { ...node, when: null });
  if (targetKey === "needs")
    return replace(graph, {
      ...node,
      needs: node.needs?.filter((n) => n !== source),
    });
  if (node.fields[targetKey] !== ref) return graph;
  const fields = { ...node.fields, [targetKey]: "" };
  if (
    node.operation === "mcp" ||
    (node.operation === "human" && targetKey !== "report")
  )
    delete fields[targetKey];
  return replace(graph, { ...node, fields });
}
export function removeNodes(
  graph: WorkflowGraph,
  ids: string[],
): WorkflowGraph {
  const remaining = graph.nodes.filter((n) => !ids.includes(n.id));
  return {
    ...graph,
    nodes: remaining.map((n) => {
      if (!depends(n).some((id) => ids.includes(id))) return n;
      return {
        ...n,
        fields: Object.fromEntries(
          Object.entries(n.fields)
            .filter(
              ([k, v]) =>
                !(
                  n.operation === "mcp" ||
                  (n.operation === "human" && k === "required")
                ) || !ids.includes(v.split(".")[0]),
            )
            .map(([k, v]) => [k, ids.includes(v.split(".")[0]) ? "" : v]),
        ),
        when: n.when && ids.includes(n.when.split(".")[0]) ? null : n.when,
        needs: n.needs?.filter((id) => !ids.includes(id)),
      };
    }),
  };
}

export function issues(graph: WorkflowGraph) {
  const errors: { id: string; message: string }[] = [];
  if (!graph.name.trim()) errors.push({ id: "", message: "请填写工作流名称" });
  const output = graph.nodes.find((n) => n.operation === "output");
  const used = output ? ancestors(graph, output.id) : new Set<string>();
  for (const kind of ["input", "output"] as const) {
    const matches = graph.nodes.filter((n) => n.operation === kind);
    if (matches.length !== 1)
      errors.push({
        id: matches[1]?.id ?? "",
        message: "请保留一个" + titles[kind] + "节点",
      });
  }
  for (const node of graph.nodes) {
    const { id, operation: op, fields } = node;
    if (op === "note") continue;
    const warn = (message: string) => errors.push({ id, message });
    if (!node.name.trim()) warn("请填写节点名称");
    if (output && !used.has(id)) warn("未连接到交付结果");
    if (op === "subflow" && !node.subflow) warn("请选择已发布的工作流");
    if (op !== "subflow" && node.subflow) warn("此节点不能绑定子流程");
    if (op === "mcp" && !node.tool) warn("请选择已检测的 MCP 工具");
    for (const [key, value] of Object.entries(node.constants ?? {})) {
      const type = node.tool?.parameters[key];
      if (op !== "mcp" || !type || Object.hasOwn(fields, key))
        warn(key + " 固定值与参数或连线冲突");
      else if (
        type === "text"
          ? typeof value !== "string" || !value.trim() || value.length > 4000
          : type === "integer"
            ? typeof value !== "number" ||
              !Number.isInteger(value) ||
              Math.abs(value) > 1e9
            : typeof value !== "boolean"
      )
        warn(key + " 固定值不符合要求");
    }
    if (op !== "mcp" && node.tool) warn("此节点不接受工具绑定");
    if (
      op === "extract" &&
      (!node.content?.trim() || node.content.length > 128)
    )
      warn("请填写 JSON 字段名，最多 128 字");
    if (op === "agent") {
      if (!node.binding) warn("请选择已发布的智能体版本");
    } else if (node.binding) warn("此节点不接受智能体绑定");
    if (op !== "input" && Object.keys(node.inputs ?? {}).length)
      warn("只有输入节点可以声明流程输入");
    if (node.when != null && (!conditional(node) || !node.when))
      warn("执行条件必须关联条件节点的分支");
    if (op === "condition") {
      if (![">", ">=", "<", "<=", "==", "!="].includes(node.operator ?? ">"))
        warn("不支持此比较运算");
      if (
        !Number.isInteger(node.threshold ?? 0) ||
        Math.abs(node.threshold ?? 0) > 1e9
      )
        warn("阈值须为 −10 亿至 10 亿的整数");
    }
    if (
      op === "math" &&
      !["+", "-", "*", "//", "%"].includes(node.operator ?? ">")
    )
      warn("不支持此整数运算");
    if (["agent", "text"].includes(op) && !node.content?.trim())
      warn(op === "agent" ? "请填写委派说明" : "请填写文本");
    if (op === "text") {
      const template = node.content ?? "";
      if (/\{[a-zA-Z]/.test(template.replace(placeholder, "")))
        warn("模板引用格式错误，请使用 {字段名}");
      for (const [, key] of template.matchAll(placeholder)) {
        if (!validKey(key)) {
          warn("模板参数名 " + key + " 不可用");
          break;
        }
        if (!Object.hasOwn(fields, key)) {
          warn(
            Object.keys(fields).length >= 32
              ? "模板最多 32 个字段，请移除未使用的字段"
              : "模板参数 " + key + " 未定义",
          );
          break;
        }
      }
    }
    if (op === "input" && !Object.keys(node.inputs ?? {}).length)
      warn("请添加至少一个输入字段");
    if (op === "output" && !Object.keys(fields).length)
      warn("请添加至少一个交付字段");
    const parameters = inputPorts(node);
    for (const p of parameters) {
      if (p.key === "add" || p.key === "needs") continue;
      const ref = p.key === "when" ? node.when : fields[p.key];
      if (!ref) {
        if (
          op === "human" &&
          p.key === "required" &&
          !Object.hasOwn(fields, "required")
        )
          continue;
        if (op === "mcp" && Object.hasOwn(node.constants ?? {}, p.key))
          continue;
        if (
          p.key !== "when" &&
          (op !== "mcp" || node.tool?.required.includes(p.key))
        )
          warn(p.label + "缺少来源");
        continue;
      }
      const [source, key, extra] = ref.split(".");
      const error = connectionError(graph, source, key, id, p.key);
      if (error || extra !== undefined)
        warn(p.label + " · " + (error || "字段来源无效"));
    }
    for (const key of Object.keys(fields))
      if (!parameters.some((p) => p.key === key)) warn("多余字段 " + key);
    for (const upstream of node.needs ?? []) {
      const error = connectionError(graph, upstream, "done", id, "needs");
      if (error) warn("前置节点 · " + error);
    }
    if (op === "merge" && fields.yes && fields.no) {
      const gate = (ref: string) =>
        find(graph, ref.split(".")[0])?.when?.split(".")[0];
      if (gate(fields.yes) !== gate(fields.no))
        warn("请汇合同一条件的两条分支");
    }
  }
  return errors;
}

// Keep changes to a port and all its references within one undo step.
// Removing an input leaves its consumers visibly unconnected.
export function editField(
  graph: WorkflowGraph,
  node: GraphNode,
  from: string,
  to: string,
): WorkflowGraph {
  const input = node.operation === "input";
  if (node.operation === "human") {
    if ([from, to].some((key) => key === "report" || key === "required"))
      return graph;
  } else if (!input && !dynamic(node)) return graph;
  const current = input ? (node.inputs ?? {}) : node.fields;
  if (
    from === to ||
    (from && !Object.hasOwn(current, from)) ||
    (to && (!validKey(to) || Object.hasOwn(current, to)))
  )
    return graph;
  if (!from && Object.keys(current).length >= 32) return graph;
  function change<T extends string>(data: Record<string, T>, initial: T) {
    const pairs = Object.entries(data).flatMap(([key, value]) =>
      key !== from ? [[key, value]] : to ? [[to, value]] : [],
    );
    if (!from) pairs.push([to, initial]);
    return Object.fromEntries(pairs) as Record<string, T>;
  }
  const oldRef = node.id + "." + from;
  return {
    ...graph,
    nodes: graph.nodes.map((n) => {
      if (n.id === node.id) {
        if (input) return { ...n, inputs: change(n.inputs ?? {}, "text") };
        const next: EditableNode = { ...n, fields: change(n.fields, "") };
        if (next[generated])
          next[generated] = next[generated].filter(
            (key) => key !== from && key !== to,
          );
        if (n.operation === "text" && from && to && n.content)
          next.content = n.content.replaceAll("{" + from + "}", "{" + to + "}");
        return next;
      }
      if (!input || !from || !Object.values(n.fields).includes(oldRef))
        return n;
      return {
        ...n,
        fields: Object.fromEntries(
          Object.entries(n.fields).map(([key, ref]) => [
            key,
            ref === oldRef ? (to ? node.id + "." + to : "") : ref,
          ]),
        ),
      };
    }),
  };
}
