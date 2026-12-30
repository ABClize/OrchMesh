import { useQuery } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
export type Skill = {
  title?: string;
  id: string;
  name: string;
  description: string;
  source: string;
  revision: string;
  enabled: boolean;
  installed?: boolean;
  builtin?: boolean;
};
export type Detail = Skill & {
  files: Record<string, string>;
  used_by: { id: string; name: string }[];
  definition: {
    content: string;
    warnings: string[];
    invocation: { modelInvocable: boolean; userInvocable: boolean };
  };
};

// Catalog names are unique, but a private draft can reuse a built-in name.
// Older installations also keep their original generated IDs.
export function skillDescription(
  skill: Pick<Skill, "name" | "description" | "builtin"> & {
    kind?: "draft" | "published";
  },
) {
  return skill.name === "skill-creator" &&
    (skill.builtin || skill.kind === "published")
    ? "用对话创建或改进技能，试跑示例，检查效果。"
    : skill.description;
}

export function useSkills() {
  return useQuery({
    queryKey: ["skills"],
    queryFn: ({ signal }) =>
      platformRequest<Skill[]>("/skills", "GET", undefined, signal),
  });
}
export function decode(value: string) {
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(
      Uint8Array.from(atob(value), (c) => c.charCodeAt(0)),
    );
  } catch {
    return null;
  }
}

// The stable slash command remains the identity, even when the label changes.
export function skillTitle(skill: { name: string; title?: string | null }) {
  const title = skill.title?.trim();
  return title && title.length <= 80 && !/\p{C}/u.test(title)
    ? title
    : skill.name;
}

export type SkillExample = Pick<Skill, "id" | "revision"> & {
  title: string;
  example: string;
  prepare: string;
};

// Bundles are untrusted. Only offer a short, visible, plain text question.
// Never pass through slash commands, mentions or hidden control characters.
export function usageGuide(item: Pick<Detail, "files">) {
  const file = item.files["usage.json"];
  if (!file || file.length > 16384) return;
  try {
    const { example, prepare, result, scope } = JSON.parse(decode(file) ?? "");
    if (
      ![example, prepare, result, scope].every(
        (v) =>
          typeof v === "string" &&
          v.trim() &&
          v.length <= 500 &&
          !/\p{C}/u.test(v),
      )
    )
      return;
    if (
      !/^[\p{L}\p{M}\p{N} ，。？！、：；,.?!（）()“”「」…—·%-]{1,200}$/u.test(
        example,
      )
    )
      return;
    return {
      example: String(example),
      prepare: String(prepare),
      result: String(result),
      scope: String(scope),
    };
  } catch {
    return;
  }
}
