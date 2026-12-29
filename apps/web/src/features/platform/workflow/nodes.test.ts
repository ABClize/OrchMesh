import { expect, test } from "vitest";
import {
  connect,
  createNode,
  disconnect,
  issues,
  inputPorts,
  outputPorts,
  removeNodes,
  resolvedInputs,
} from "./nodes";
import { starters, template } from "./templates";

test("an empty flow can be wired to pack an order and emit all three quantities", () => {
  const g = template("empty");
  for (const op of ["input", "pack", "output"] as const)
    g.nodes.push(createNode(op, 0, 0, g.nodes));
  const [input, pack, out] = g.nodes;
  expect(input.inputs ?? {}).toEqual({});
  input.inputs = { cups: "quantity", capacity: "quantity" };
  const cups = connect(g, input.id, "cups", pack.id, "cups");
  let next = connect(cups, input.id, "capacity", pack.id, "capacity");
  for (const key of ["boxes", "last_box_cups", "empty_slots"])
    next = connect(next, pack.id, key, out.id, "add");
  expect(next.nodes[2].fields).toEqual({
    boxes: pack.id + ".boxes",
    last_box_cups: pack.id + ".last_box_cups",
    empty_slots: pack.id + ".empty_slots",
  });
  expect(issues(next)).toEqual([]);
  expect(g.nodes[2].fields).toEqual({});
  expect(outputPorts(pack).map((p) => p.key)).toContain("boxes");
  const cut = disconnect(next, pack.id, "boxes", out.id, "boxes");
  expect(issues(cut).some((i) => i.id === out.id)).toBe(true);
  expect(removeNodes(next, [pack.id]).nodes[1].fields.boxes).toBe("");
});

test("cannot substitute available boxes for required boxes, cross a branch or create a cycle", () => {
  const raw = template("shipping");
  expect(
    issues(raw)
      .map((i) => i.id)
      .sort(),
  ).toEqual(["packaging", "stock"]);
  const g = {
    ...raw,
    nodes: raw.nodes.map((n) =>
      ["stock", "packaging"].includes(n.operation)
        ? { ...n, binding: { agent_id: n.id, version_id: "v3" } }
        : n,
    ),
  };
  expect(issues(g)).toEqual([]);
  expect(connect(g, "stock", "available_boxes", "output", "boxes")).toBe(g);
  expect(connect(g, "full", "advice", "merge", "yes")).toBe(g);
  expect(connect(g, "full", "advice", "output", "advice")).toBe(g);
  expect(connect(g, "stock", "done", "pack", "needs")).toBe(g);
  expect(connect(g, "pack", "empty_slots", "stock", "warehouse")).toBe(g);
  expect(connect(g, "pack", "done", "stock", "needs")).toBe(g);
});
test("source fields are rechecked on input changes, branches cannot lie about the last box", () => {
  const g = template("shipping");
  g.nodes[0].inputs = { cups: "quantity", capacity: "quantity" };
  const condition = g.nodes.find((n) => n.operation === "condition")!;
  condition.threshold = 5;
  expect(issues(g)).toEqual(
    expect.arrayContaining([
      expect.objectContaining({ id: "full" }),
      expect.objectContaining({
        id: "stock",
        message: expect.stringMatching(/仓库/),
      }),
    ]),
  );
});
test("a template can only use existing fields", () => {
  const g = template("packing");
  const node = createNode("text", 0, 0, g.nodes);
  node.content = "共 {count} 箱，{note}";
  node.fields = { count: "pack.boxes" };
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

test("delivery ports retain business order after reading PostgreSQL JSON fields", () => {
  const out = template("packing").nodes.at(-1)!;
  out.fields = {
    boxes: "pack.boxes",
    empty_slots: "pack.empty_slots",
    last_box_cups: "pack.last_box_cups",
  };
  expect(
    inputPorts(out)
      .slice(0, 3)
      .map((p) => p.key),
  ).toEqual(["boxes", "last_box_cups", "empty_slots"]);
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
    if (key === "review" || key === "receipt" || key === "shipping") {
      for (const node of graph.nodes) {
        if (["agent", "stock", "packaging"].includes(node.operation))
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
