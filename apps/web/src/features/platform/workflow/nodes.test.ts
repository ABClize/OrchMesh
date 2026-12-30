import { expect, test } from "vitest";
import {
  connect,
  createNode,
  disconnect,
  issues,
  inputPorts,
  outputPorts,
  previousResult,
  removeNodes,
  resolvedInputs,
} from "./nodes";
import { starters, template } from "./templates";
import { exampleGraph } from "./workflowFixtures";

test("an empty flow can calculate and deliver a result", () => {
  const g = template("empty");
  for (const op of ["input", "math", "output"] as const)
    g.nodes.push(createNode(op, 0, 0, g.nodes));
  const [input, calc, out] = g.nodes;
  expect(input.inputs ?? {}).toEqual({});
  input.inputs = { units: "quantity", price: "quantity" };
  const units = connect(g, input.id, "units", calc.id, "a");
  const both = connect(units, input.id, "price", calc.id, "b");
  const next = connect(both, calc.id, "result", out.id, "add");
  expect(next.nodes[2].fields).toEqual({ result: calc.id + ".result" });
  expect(issues(next)).toEqual([]);
  expect(g.nodes[2].fields).toEqual({});
  const cut = disconnect(next, calc.id, "result", out.id, "result");
  expect(issues(cut).some((i) => i.id === out.id)).toBe(true);
  expect(removeNodes(next, [calc.id]).nodes[1].fields.result).toBe("");
});
test("user fields keep their names and do not become review controls", () => {
  const g = template("empty");
  const input = createNode("input", 0, 0, []);
  input.inputs = { report: "text", required: "integer", source: "integer" };
  g.nodes.push(input);
  expect(
    outputPorts(input)
      .slice(0, 3)
      .map((p) => p.label),
  ).toEqual(["report", "required", "source"]);
  const human = createNode("human", 0, 0, g.nodes);
  previousResult(g, human, [input.id]);
  expect(human.fields).toEqual({
    report: "input.report",
    required_2: "input.required",
    source: "input.source",
  });
});
test("cannot substitute text for a number, cross a branch or create a cycle", () => {
  const raw = exampleGraph("shipping");
  expect(
    issues(raw)
      .map((i) => i.id)
      .sort(),
  ).toEqual(["packaging", "stock"]);
  const g = {
    ...raw,
    nodes: raw.nodes.map((n) =>
      n.operation === "agent"
        ? { ...n, binding: { agent_id: n.id, version_id: "v3" } }
        : n,
    ),
  };
  expect(issues(g)).toEqual([]);
  expect(connect(g, "full", "advice", "merge", "yes")).toBe(g);
  expect(connect(g, "full", "advice", "output", "advice")).toBe(g);
  expect(connect(g, "stock", "done", "pack", "needs")).toBe(g);
  expect(connect(g, "input", "warehouse", "pack", "a")).toBe(g);
  expect(connect(g, "pack", "done", "stock", "needs")).toBe(g);
});
test("source fields are rechecked on input changes, text content has no effect on branch validation", () => {
  const g = exampleGraph("shipping");
  g.nodes[0].inputs = { cups: "quantity", capacity: "quantity" };
  const condition = g.nodes.find((n) => n.operation === "condition")!;
  condition.threshold = 5;
  expect(issues(g).some((i) => i.id === "full")).toBe(false);
  expect(issues(g)).toEqual(
    expect.arrayContaining([
      expect.objectContaining({
        id: "stock",
        message: expect.stringMatching(/warehouse/),
      }),
    ]),
  );
});
test("a template can only use existing fields", () => {
  const g = exampleGraph("packing");
  const node = createNode("text", 0, 0, g.nodes);
  node.content = "共 {count} 箱，{note}";
  node.fields = { count: "pack.result" };
  g.nodes.push(node);
  g.nodes[2].fields.summary = node.id + ".advice";
  expect(issues(g).some((i) => i.id === node.id)).toBe(true);
  node.content = "共 {count} 箱";
  expect(issues(g)).toEqual([]);
  node.content = "共 {count 箱";
  expect(issues(g).some((i) => i.message.includes("模板引用格式错误"))).toBe(
    true,
  );
});

test("delivery ports keep the supplied order regardless of field names", () => {
  const out = exampleGraph("packing").nodes.at(-1)!;
  out.fields = {
    boxes: "pack.boxes",
    empty_slots: "pack.empty_slots",
    last_box_cups: "pack.last_box_cups",
  };
  expect(
    inputPorts(out)
      .slice(0, 3)
      .map((p) => p.key),
  ).toEqual(["boxes", "empty_slots", "last_box_cups"]);
});

test("a direct MCP node exposes typed ports and only requires mandatory fields", () => {
  const graph = template("empty");
  const input = createNode("input", 0, 0, []);
  input.inputs = { code: "text" };
  const lookup = createNode("mcp", 100, 0, []);
  const extract = createNode("extract", 200, 0, []);
  const end = createNode("output", 300, 0, []);
  graph.nodes = [input, lookup, extract, end];
  expect(
    issues(graph).some((e) => e.id === lookup.id && e.message.includes("MCP")),
  ).toBe(true);
  lookup.tool = {
    key: "a".repeat(64),
    name: "lookup",
    connection: "east",
    parameters: { order: "text", limit: "integer" },
    required: ["order"],
  };
  expect(inputPorts(lookup).map((p) => p.key)).toEqual([
    "order",
    "limit",
    "when",
    "needs",
  ]);
  lookup.fields = { order: "input.code" };
  extract.fields = { source: "mcp.result" };
  extract.result_kind = "integer";
  extract.content = "available_boxes";
  end.fields = { count: "extract.result" };
  expect(issues(graph)).toEqual([]);
  expect(outputPorts(extract)[0].type).toBe("integer");
  expect(
    connect(graph, extract.id, "result", end.id, "add").nodes.at(-1)?.fields
      .available_boxes,
  ).toBe("extract.result");
  lookup.fields.limit = "input.code";
  expect(
    issues(graph).some(
      (e) => e.id === lookup.id && e.message.includes("类型不兼容"),
    ),
  ).toBe(true);
});

test("fixed values skip manual trial inputs, a wire replaces only its own value", () => {
  const g = template("empty");
  for (const op of ["input", "mcp", "output"] as const)
    g.nodes.push(createNode(op, 0, 0, g.nodes));
  const [start, tool, end] = g.nodes;
  start.inputs = { count: "integer" };
  tool.tool = {
    key: "e".repeat(64),
    connection: "east",
    name: "estimate",
    parameters: { count: "integer", commit: "boolean" },
    required: ["count", "commit"],
  };
  tool.constants = { count: 0, commit: false };
  end.fields = { result: tool.id + ".result" };
  expect(resolvedInputs(g, tool)).toEqual([]);
  const wired = connect(g, start.id, "count", tool.id, "count");
  expect(wired.nodes[1].constants).toEqual({ commit: false });
  expect(issues(wired)).toEqual([]);
  expect(resolvedInputs(wired, wired.nodes[1]).map((p) => p.key)).toEqual([
    "count",
  ]);
  wired.nodes[1].constants = { commit: "false" };
  expect(JSON.stringify(issues(wired))).toContain("固定值");
});

test("starter templates use fresh graphs and no hidden agent or credential bindings", () => {
  for (const { key, name } of starters) {
    const graph = template(key);
    expect(graph.name).toBe(name + "副本");
    expect(graph.nodes.length).toBeGreaterThan(2);
    expect(graph.nodes.every((node) => !node.binding && !node.tool)).toBe(true);
    if (graph.nodes.some((n) => n.operation === "agent")) {
      for (const node of graph.nodes) {
        if (node.operation === "agent")
          node.binding = { agent_id: "author", version_id: "published" };
        if (node.operation === "mcp") {
          node.tool = {
            key: "c".repeat(64),
            connection: "warehouse",
            name: "receipt",
            parameters: { order: "text" },
            required: ["order"],
          };
          node.fields.order = "input.order";
        }
      }
    }
    expect(issues(graph)).toEqual([]);
    graph.nodes[1].name = "修改名称";
    expect(template(key).nodes[1].name).not.toBe("修改名称");
  }
});

test("the spending review uses a fixed threshold and hands the agent report to the owner", () => {
  const g = template("approval");
  const [start, agent, gate, review, end] = g.nodes;
  expect(g.nodes.map((n) => n.operation)).toEqual([
    "input",
    "agent",
    "condition",
    "human",
    "output",
  ]);
  expect(gate.fields.value).toBe(start.id + ".amount");
  expect(review.fields).toMatchObject({
    report: agent.id + ".report",
    required: gate.id + ".partial",
    amount: "input.amount",
    risk: "agent.risk",
  });
  expect(end.fields.report).toBe(review.id + ".advice");
});

test("removing a review condition restores mandatory review instead of leaving a dangling condition", () => {
  const graph = removeNodes(template("approval"), ["condition"]);
  expect(graph.nodes.find((n) => n.id === "human")?.fields).not.toHaveProperty(
    "required",
  );
  expect(issues(graph).filter((i) => i.id === "human")).toEqual([]);
});

test("an author may return any field names without opting into legacy rules", () => {
  const graph = template("empty");
  graph.name = "导出原始统计";
  const input = createNode("input", 0, 0, []);
  const end = createNode("output", 300, 0, []);
  input.inputs = {
    boxes: "integer",
    empty_slots: "integer",
    last_box_cups: "integer",
    available_boxes: "integer",
    amount: "integer",
  };
  end.fields = Object.fromEntries(
    Object.keys(input.inputs).map((key) => [key, input.id + "." + key]),
  );
  graph.nodes = [input, end];
  expect(issues(graph)).toEqual([]);
  expect(
    outputPorts(input).find((p) => p.key === "amount")?.label,
  ).not.toContain("元");
});
