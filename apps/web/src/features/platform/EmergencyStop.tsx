import { useId } from "react";
import { Checkbox } from "@/components/ui/checkbox";

export function EmergencyStop({
  scope,
  checked,
  disabled,
  onChange,
}: {
  scope: string;
  checked: boolean;
  disabled: boolean;
  onChange: (checked: boolean) => void;
}) {
  const id = useId();
  return (
    <div className="space-y-1.5 text-sm">
      <label className="flex items-center gap-2 font-medium">
        <Checkbox
          checked={checked}
          disabled={disabled}
          onCheckedChange={(value) => onChange(value === true)}
          aria-describedby={id}
        />
        紧急撤权，同时停止相关任务
      </label>
      <p id={id} className="text-muted-foreground">
        勾选并确认后，{scope}
        将整组停止，包括主任务和所有子任务。沙盒回收需要时间。已发出的外部请求和已交付的内容无法追回。
      </p>
    </div>
  );
}

export function stoppingNotice(count: number) {
  return count
    ? `已请求停止 ${count} 组任务，请等待沙盒回收。`
    : "本次没有新增停止请求。";
}
