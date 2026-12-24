import { useQuery } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
export type Skill = {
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
