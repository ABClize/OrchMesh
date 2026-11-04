import {
  defaultDirectiveFormatter,
  type DirectiveSegment,
} from "@assistant-ui/react";
import type { SkillChoice } from "./capabilities";

const skillName = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
export function skillKey(skill: Pick<SkillChoice, "kind" | "id" | "revision">) {
  return `${skill.kind}:${skill.id}:${skill.revision}`;
}
export function skillDirective(skill: SkillChoice) {
  return defaultDirectiveFormatter.serialize({
    type: "skill",
    id: skillKey(skill),
    label: skill.name,
  });
}
export function referencedSkill(segment: DirectiveSegment): SkillChoice | null {
  if (segment.kind !== "mention" || segment.type !== "skill") return null;
  const [kind, id, revision, extra] = segment.id.split(":");
  if (
    (kind !== "published" && kind !== "draft") ||
    !id ||
    !revision ||
    extra !== undefined ||
    !skillName.test(segment.label)
  ) {
    throw new Error("技能引用不完整，请删除标签后重新选择。");
  }
  return {
    kind,
    id,
    revision,
    name: segment.label,
    description: "",
    category: "",
  };
}
export function skillSegments(text: string) {
  return defaultDirectiveFormatter.parse(text);
}
// The editor keeps identity-bearing directives. DSH receives its native slash
// gesture, alongside the separately authorized immutable Skill references.
export function nativeSkillText(text: string) {
  const segments = skillSegments(text);
  return segments
    .map((segment, index) => {
      if (segment.kind === "text") return segment.text;
      const skill = referencedSkill(segment);
      if (skill) {
        const before = segments[index - 1];
        const after = segments[index + 1];
        const prefix =
          before && (before.kind !== "text" || !/\s$/.test(before.text))
            ? " "
            : "";
        const suffix =
          after && (after.kind !== "text" || !/^\s/.test(after.text))
            ? " "
            : "";
        return `${prefix}/${skill.name}${suffix}`;
      }
      return defaultDirectiveFormatter.serialize({
        type: segment.type,
        id: segment.id,
        label: segment.label,
      });
    })
    .join("");
}
