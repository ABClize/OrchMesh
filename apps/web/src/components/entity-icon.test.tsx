import { expect, test } from "vitest";
import { entityColor, toolEntityKind } from "./entity-icon";

test("operations share the tool role while resources retain semantic colors", () => {
  expect(toolEntityKind("bash")).toBe("tool");
  expect(toolEntityKind("read")).toBe("tool");
  expect(toolEntityKind("write")).toBe("tool");
  expect(entityColor(toolEntityKind("bash"))).toBe(entityColor("tool"));
  expect(entityColor(toolEntityKind("skill"))).toBe(entityColor("skill"));
  expect(entityColor(toolEntityKind("search_knowledge"))).toBe(
    entityColor("knowledge"),
  );
});
test("unknown plugin names and Object prototype keys keep their own generic identity", () => {
  for (const name of [
    "plugin_read_invoice",
    "private_skill",
    "constructor",
    "__proto__",
  ])
    expect(toolEntityKind(name)).toBe("tool");
});
