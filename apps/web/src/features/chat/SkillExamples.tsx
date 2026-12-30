import { useEffect, useState, useEffectEvent } from "react";
import { useAui, useAuiState } from "@assistant-ui/react";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { platformRequest } from "@/lib/platform";
import { type Detail, skillTitle, usageGuide } from "../skills/catalog";
import { useCapabilities, type SkillChoice } from "./capabilities";
import { skillDirective } from "./skillTokens";

export function SkillExamples() {
  const context = useCapabilities();
  const query = useQueryClient();
  const aui = useAui();
  const empty = useAuiState((s) => s.composer.isEmpty && !s.thread.isDisabled);
  const [loading, select] = useState<SkillChoice>();
  const [error, warn] = useState("");
  const onSelect = useEffectEvent((skill: SkillChoice) =>
    context?.selectSkill(skill),
  );
  useEffect(() => {
    if (!loading) return;
    let current = true;
    const skill = loading;
    async function fill() {
      try {
        const path = "/skills/" + encodeURIComponent(skill.id);
        const item = await query.fetchQuery({
          queryKey: ["skill", skill.id],
          queryFn: ({ signal }) =>
            platformRequest<Detail>(path, "GET", undefined, signal),
        });
        if (
          !current ||
          !aui.composer.getState().isEmpty ||
          aui.thread.getState().isDisabled
        )
          return;
        const guide = usageGuide(item);
        if (
          !guide ||
          !item.enabled ||
          !item.installed ||
          skill.revision !== item.revision ||
          skill.id !== item.id
        ) {
          warn("技能已更新或不可用，请在技能库查看。");
          return;
        }
        onSelect(skill);
        aui.composer.setText(skillDirective(skill) + " " + guide.example);
      } catch {
        if (current) warn("未能读取技能，请稍后再试。");
      } finally {
        if (current) select(undefined);
      }
    }
    void fill();
    return () => {
      current = false;
    };
  }, [loading, aui, query]);
  const available =
    context?.choices?.skills
      .filter((s) => s.kind === "published" && s.has_example)
      .slice(0, 3) ?? [];
  if (!available.length) return null;
  return (
    <div className="mt-4 flex flex-wrap gap-2">
      {available.map((skill) => (
        <Button
          key={skill.id}
          variant="outline"
          size="sm"
          disabled={!empty || !!loading}
          onClick={() => {
            warn("");
            select(skill);
          }}
        >
          {skillTitle(skill)}
        </Button>
      ))}
      {error && (
        <p className="w-full text-sm" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
