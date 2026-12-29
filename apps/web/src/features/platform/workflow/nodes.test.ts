import { expect, test } from "vitest";
import {
  connect,
  createNode,
  disconnect,
  issues,
  inputPorts,
  outputPorts,
  removeNodes,
} from "./nodes";
import { template } from "./templates";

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
