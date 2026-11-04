import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import type { ChartScope } from "./detailsStore";

export function ChartScopeControl({
  label,
  value,
  onChange,
}: {
  label: string;
  value: ChartScope;
  onChange: (scope: ChartScope) => void;
}) {
  return (
    <ToggleGroup
      type="single"
      variant="outline"
      size="sm"
      spacing={0}
      aria-label={label}
      value={value}
      onValueChange={(next) => {
        if (next === "request" || next === "conversation") onChange(next);
      }}
    >
      <ToggleGroupItem value="request">当前请求</ToggleGroupItem>
      <ToggleGroupItem value="conversation">整个会话</ToggleGroupItem>
    </ToggleGroup>
  );
}
