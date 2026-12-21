import { expect, test } from "vitest";
import { selectedCapabilities } from "./capabilities";
import { nativeSkillText, skillDirective } from "./skillTokens";

const skill = {
  id: "own-draft",
  revision: "frozen-revision",
  kind: "draft" as const,
  name: "agent-creator",
  description: "",
  category: "",
};

test("skill chips carry identity and version and submit slash commands", () => {
  const text = `${skillDirective(skill)} 帮我创建周报助手`;
  expect(text).toContain("draft:own-draft:frozen-revision");
  expect(nativeSkillText(text)).toBe("/agent-creator 帮我创建周报助手");
  expect(selectedCapabilities(text, { skills: [] })).toEqual({
    skills: [skill],
  });
});
test("a saved builtin directive keeps its full ID instead of selecting a same-name draft", () => {
  const restored =
    ":skill[agent-creator]{name=published:builtin:agent-creator:frozen-revision}";
  expect(nativeSkillText(restored)).toBe("/agent-creator");
  expect(selectedCapabilities(restored, { skills: [skill] }).skills).toEqual([
    { ...skill, kind: "published", id: "builtin:agent-creator" },
  ]);
});
test("reserved characters in identity fields cannot collide with separators", () => {
  const item = { ...skill, id: "private:one%3A", revision: "rev:2" };
  const text = skillDirective(item);
  expect(selectedCapabilities(text, { skills: [] }).skills).toEqual([item]);
});
test("pasted and restored chip references work without an in-memory selection", () => {
  const text = `请使用${skillDirective(skill)}完成配置`;
  expect(nativeSkillText(text)).toBe("请使用 /agent-creator 完成配置");
  expect(selectedCapabilities(text, { skills: [] }).skills[0]).toEqual(skill);
});
test("deleting a chip removes explicit invocation even if a prior selection remains", () => {
  expect(selectedCapabilities("普通任务", { skills: [skill] })).toEqual({
    skills: [],
  });
});
test("a chip wins over a same-name stale slash selection", () => {
  expect(
    selectedCapabilities(skillDirective(skill), {
      skills: [{ ...skill, revision: "stale" }],
    }),
  ).toEqual({ skills: [skill] });
});
test("plain text paths and whitespace round-trip unchanged", () => {
  const text = "  查看 /tmp/test\n不要改写文本  ";
  expect(nativeSkillText(text)).toBe(text);
});
test.each(["missing-version", "draft:id:version:extra", "published:id:%ZZ"])(
  "malformed skill reference %s cannot silently become an unversioned invocation",
  (id) => {
    const text = `:skill[agent-creator]{name=${id}}`;
    expect(() => nativeSkillText(text)).toThrow("技能引用不完整");
    expect(() => selectedCapabilities(text, { skills: [] })).toThrow(
      "技能引用不完整",
    );
  },
);
