import { draftKey, readLocal, writeLocal } from "./localDrafts";
import { useQuery } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { createContext, useContext, useState } from "react";
import { referencedSkill, skillKey, skillSegments } from "./skillTokens";

export type SkillChoice = {
  id: string;
  revision: string;
  name: string;
  description: string;
  kind: "published" | "draft";
  category: string;
  title?: string;
  has_example?: boolean;
};
export type CapabilityChoices = { skills: SkillChoice[] };
export type CapabilitySelection = { skills: SkillChoice[] };
export const CapabilityContext = createContext<{
  authorId?: string;
  choices?: CapabilityChoices;
  loading: boolean;
  failed: boolean;
  selectSkill: (item: SkillChoice) => void;
} | null>(null);
export const useCapabilities = () => useContext(CapabilityContext);
export function useCapabilityChoices(conversationId?: string) {
  return useQuery({
    queryKey: ["capabilities", conversationId ?? "new"],
    queryFn: ({ signal }) =>
      platformRequest<CapabilityChoices>(
        `/capabilities${conversationId ? `?conversation_id=${encodeURIComponent(conversationId)}` : ""}`,
        "GET",
        undefined,
        signal,
      ),
    refetchOnWindowFocus: true,
  });
}
export function selectedCapabilities(
  text: string,
  selected: CapabilitySelection,
): CapabilitySelection {
  const skillNames = new Set(
    [...text.matchAll(/(?:^|\s)\/([a-z0-9]+(?:-[a-z0-9]+)*)(?=\s|$)/g)].map(
      (m) => m[1],
    ),
  );
  const references = skillSegments(text).flatMap((segment) => {
    const skill = referencedSkill(segment);
    return skill ? [skill] : [];
  });
  const explicitNames = new Set(references.map((skill) => skill.name));
  return {
    skills: [
      ...new Map(
        [
          ...selected.skills.filter(
            (s) => skillNames.has(s.name) && !explicitNames.has(s.name),
          ),
          ...references,
        ].map((skill) => [skillKey(skill), skill]),
      ).values(),
    ],
  };
}

export function useSkillSelection(ownerId: string, conversation: string) {
  const key = draftKey(ownerId, `${conversation}:skills`);
  const [selected, update] = useState<SkillChoice[]>(() => {
    try {
      const value: unknown = JSON.parse(readLocal(key) || "[]");
      return Array.isArray(value)
        ? value.filter(
            (item) =>
              item &&
              typeof item.id === "string" &&
              typeof item.name === "string" &&
              typeof item.revision === "string" &&
              (item.kind === "published" || item.kind === "draft"),
          )
        : [];
    } catch {
      return [];
    }
  });
  function setSelected(
    next: SkillChoice[] | ((previous: SkillChoice[]) => SkillChoice[]),
  ) {
    update((previous) => {
      const value = typeof next === "function" ? next(previous) : next;
      writeLocal(key, value.length ? JSON.stringify(value) : "");
      return value;
    });
  }
  return [selected, setSelected] as const;
}
