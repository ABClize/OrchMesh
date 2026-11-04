import {
  ComposerPrimitive,
  type TriggerAdapter,
  type TriggerItem,
  type DirectiveFormatter,
} from "@assistant-ui/react";
import { useMemo } from "react";
import { useCapabilities, type SkillChoice } from "./capabilities";

const formatter: DirectiveFormatter = {
  serialize: (item) => `/${item.label}`,
  parse: (text) => [{ kind: "text", text }],
};
function adapter(items: TriggerItem[]): TriggerAdapter {
  return {
    categories: () => [],
    categoryItems: () => items,
    search: (query) =>
      items.filter((item) =>
        `${item.label} ${item.description ?? ""}`
          .toLowerCase()
          .includes(query.toLowerCase()),
      ),
  };
}
export function CapabilityTriggers() {
  const context = useCapabilities();
  const skillAdapter = useMemo(
    () =>
      adapter(
        (context?.choices?.skills ?? []).map((item) => ({
          id: `${item.kind}:${item.id}:${item.revision}`,
          type: "skill",
          label: item.name,
          description: `${item.category} · ${item.description}`,
        })),
      ),
    [context?.choices?.skills],
  );
  if (!context) return null;
  function selected(item: TriggerItem) {
    if (item.type === "skill") {
      const skill = context?.choices?.skills.find(
        (s) => `${s.kind}:${s.id}:${s.revision}` === item.id,
      );
      if (skill) context?.selectSkill(skill);
    }
  }
  return (
    <>
      <Picker
        char="/"
        title="选择技能"
        adapter={skillAdapter}
        onSelected={selected}
        loading={context.loading}
        failed={context.failed}
      />
    </>
  );
}
function Picker({
  char,
  title,
  adapter,
  onSelected,
  loading,
  failed,
}: {
  char: string;
  title: string;
  adapter: TriggerAdapter;
  onSelected: (item: TriggerItem) => void;
  loading: boolean;
  failed: boolean;
}) {
  return (
    <ComposerPrimitive.TriggerPopover
      char={char}
      adapter={adapter}
      isLoading={loading}
      aria-label={title}
      className="absolute inset-x-0 bottom-full mb-2 max-h-72 overflow-y-auto rounded-lg border bg-popover p-2 text-popover-foreground shadow-md"
    >
      <ComposerPrimitive.TriggerPopover.Directive
        formatter={formatter}
        onInserted={onSelected}
      />
      <ComposerPrimitive.TriggerPopoverItems>
        {(items) => (
          <>
            <p className="px-2 py-1 text-xs text-muted-foreground">
              {title}
              {loading
                ? " · 正在读取…"
                : failed
                  ? " · 读取失败，请稍后重试"
                  : ""}
            </p>
            {items.length ? (
              items.map((item) => (
                <ComposerPrimitive.TriggerPopoverItem
                  key={item.id}
                  item={item}
                  className="flex w-full flex-col gap-1 rounded-md px-2 py-2 text-left text-sm hover:bg-accent data-highlighted:bg-accent"
                >
                  <span>
                    {char}
                    {item.label}
                  </span>
                  <span className="line-clamp-2 text-xs text-muted-foreground">
                    {item.description}
                  </span>
                </ComposerPrimitive.TriggerPopoverItem>
              ))
            ) : (
              <p className="px-2 py-2 text-sm text-muted-foreground">
                没有匹配的技能。
              </p>
            )}
          </>
        )}
      </ComposerPrimitive.TriggerPopoverItems>
    </ComposerPrimitive.TriggerPopover>
  );
}
export function addSkill(previous: SkillChoice[], item: SkillChoice) {
  return [...previous.filter((s) => s.name !== item.name), item];
}
