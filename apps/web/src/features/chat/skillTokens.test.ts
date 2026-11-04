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

test("skill chips carry identity and version and submit native DSH gestures", () => {
  const text = `${skillDirective(skill)} 帮我创建周报助手`;
  expect(text).toContain("draft:own-draft:frozen-revision");
  expect(nativeSkillText(text)).toBe("/agent-creator 帮我创建周报助手");
  expect(selectedCapabilities(text, { skills: [] })).toEqual({
    skills: [skill],
  });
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
test("malformed skill references cannot silently become unversioned invocations", () => {
  const text = ":skill[agent-creator]{name=missing-version}";
  expect(() => nativeSkillText(text)).toThrow("技能引用不完整");
  expect(() => selectedCapabilities(text, { skills: [] })).toThrow(
    "技能引用不完整",
  );
});
