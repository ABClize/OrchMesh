import { expect, test } from "vitest";
import { assignIdentityColors } from "./agentIdentityColors";

test("identities that collided under hashing get unique slots within capacity", () => {
  const ids = ["A", "F", "K", "P", "U", "Z", "_", "d"];
  const first = assignIdentityColors(new Map(), ids);
  expect(new Set(ids.map((id) => first.get(id))).size).toBe(8);
  const reordered = assignIdentityColors(first, ids.toReversed());
  for (const id of ids) expect(reordered.get(id)).toBe(first.get(id));
});

test("new members do not recolor visible members and returning subsets reclaim free slots", () => {
  const first = assignIdentityColors(new Map(), ["A", "F"]);
  const added = assignIdentityColors(first, ["0-new", "F", "A"]);
  expect(added.get("A")).toBe(first.get("A"));
  expect(added.get("F")).toBe(first.get("F"));
  expect(added.get("0-new")).not.toBe(first.get("A"));
  expect(first.has("0-new")).toBe(false);
  const many = assignIdentityColors(
    added,
    Array.from({ length: 12 }, (_, i) => `agent-${i}`),
  );
  expect([...many.values()].every((slot) => slot >= 1 && slot <= 8)).toBe(true);
  const subset = ["A", "F", "agent-0", "agent-1"];
  const returned = assignIdentityColors(many, subset);
  expect(new Set(subset.map((id) => returned.get(id))).size).toBe(
    subset.length,
  );
});
