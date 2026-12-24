import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronDown, LoaderCircle, Zap } from "lucide-react";
import { EntityIcon } from "@/components/entity-icon";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuLabel,
  DropdownMenuItem,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
} from "@/components/ui/dropdown-menu";
import type { useChatModels } from "./useChatModels";
import { api } from "@/lib/api";

const labels: Record<string, string> = {
  default: "自动",
  off: "关闭",
  minimal: "极低",
  low: "低",
  medium: "中",
  high: "高",
  xhigh: "极高",
  max: "最高",
};
const descriptions: Record<string, string> = {
  default: "使用模型默认策略",
  off: "直接回答，适合日常对话",
  minimal: "少量推理，适合改写或提取信息",
  low: "适合简单归纳和比较",
  medium: "兼顾分析深度和响应速度",
  high: "深入分析复杂任务",
  xhigh: "适合多步推理，可能需要更长时间",
  max: "使用最高推理强度，可能增加用量",
};

/** Composer controls share the model capability query; only configured efforts are actionable. */
export function ReasoningSettings({
  id,
  value,
  catalog,
  onModelChange,
  running,
  onChange,
}: {
  id?: string;
  value: string;
  catalog: ReturnType<typeof useChatModels>;
  onModelChange?: (value: string) => void;
  running: boolean;
  onChange?: (value: string) => void;
}) {
  const [modelOpen, setModelOpen] = useState(false);
  const [open, setOpen] = useState(false);
  const query = useQueryClient();
  const { info, selected } = catalog;
  const change = useMutation({
    mutationKey: ["model-preference", id ?? "draft"],
    mutationFn: async (preference: {
      reasoning?: string;
      model_id?: string;
    }) => {
      if (!id) {
        if (preference.model_id) {
          const model = info.data?.models.find(
            (m) => m.id === preference.model_id,
          );
          onModelChange?.(preference.model_id);
          if (!model?.efforts.some((e) => e.id === value))
            onChange?.("default");
        } else if (preference.reasoning) onChange?.(preference.reasoning);
        return;
      }
      const { error } = await api.PUT(
        "/api/conversations/{conversation_id}/reasoning",
        { params: { path: { conversation_id: id } }, body: preference },
      );
      if (error) throw new Error("未能保存，请重试；原设置已保留。");
    },
    onSuccess: async () => {
      await query.invalidateQueries({ queryKey: ["conversations"] });
      setOpen(false);
      setModelOpen(false);
    },
  });
  if (info.data?.models.length === 0) {
    const admin = query.getQueryData<{ is_superuser: boolean }>([
      "me",
    ])?.is_superuser;
    return (
      <span role="status" className="text-sm text-muted-foreground">
        尚未配置模型，
        {admin ? (
          <a
            className="text-foreground underline underline-offset-4"
            href="#/admin/models"
          >
            添加模型
          </a>
        ) : (
          "请联系管理员。"
        )}
      </span>
    );
  }
  const efforts = [
    { id: "default", label: "自动" },
    ...(selected?.efforts ?? []).filter((e) => e.id !== "default"),
  ];
  return (
    <div className="composer-model-controls">
      <DropdownMenu
        open={modelOpen}
        onOpenChange={(next) => {
          if (!change.isPending) {
            setModelOpen(next);
            if (next) change.reset();
          }
        }}
      >
        <DropdownMenuTrigger asChild>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="composer-model-trigger"
            aria-label="选择模型"
            disabled={running || change.isPending}
          >
            <EntityIcon kind="model" data-icon="inline-start" />
            <span>
              {selected?.name ??
                (info.isError
                  ? "模型不可用"
                  : info.data
                    ? "请选择模型"
                    : "读取模型…")}
            </span>
            <ChevronDown data-icon="inline-end" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent
          side="top"
          align="start"
          sideOffset={10}
          className="composer-picker w-72"
        >
          <DropdownMenuLabel>当前模型</DropdownMenuLabel>
          <DropdownMenuGroup>
            {info.data?.models.map((model) => (
              <DropdownMenuItem
                key={model.id}
                className="composer-model-option"
                disabled={change.isPending}
                onSelect={(event) => {
                  event.preventDefault();
                  change.mutate({ model_id: model.id });
                }}
              >
                <EntityIcon kind="model" />
                <span className="flex-1">{model.name}</span>
                {selected?.id === model.id && <Check />}
              </DropdownMenuItem>
            ))}
            {info.isError && (
              <DropdownMenuItem
                onSelect={(event) => {
                  event.preventDefault();
                  void info.refetch();
                }}
              >
                重新读取模型
              </DropdownMenuItem>
            )}
          </DropdownMenuGroup>
          <DropdownMenuSeparator />
          <p className="picker-hint">
            {info.isError
              ? info.error.message
              : "切换应用于下一次发送；思考选项随模型变化。"}
          </p>
          {change.error && (
            <p className="picker-error" role="alert">
              {change.error.message}
            </p>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      <DropdownMenu
        open={open}
        onOpenChange={(next) => {
          if (!change.isPending) {
            setOpen(next);
            if (next) change.reset();
          }
        }}
      >
        <DropdownMenuTrigger asChild>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="composer-effort-trigger"
            aria-label={`思考强度：${labels[value] ?? value}`}
            disabled={
              running ||
              change.isPending ||
              info.isPending ||
              info.isError ||
              !selected ||
              efforts.length === 1
            }
          >
            {change.isPending ? (
              <LoaderCircle className="animate-spin motion-reduce:animate-none" />
            ) : value === "off" ? (
              <Zap />
            ) : (
              <EntityIcon kind="reasoning" />
            )}
            <span>{labels[value] ?? value}</span>
            <ChevronDown />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent
          side="top"
          align="start"
          sideOffset={10}
          className="composer-picker w-60"
        >
          <DropdownMenuLabel>思考强度</DropdownMenuLabel>
          <DropdownMenuRadioGroup
            value={value}
            onValueChange={(next) => change.mutate({ reasoning: next })}
          >
            {efforts.map((e) => (
              <DropdownMenuRadioItem
                key={e.id}
                value={e.id}
                disabled={change.isPending}
                onSelect={(event) => event.preventDefault()}
              >
                <span className="flex flex-col gap-0.5">
                  <span>{labels[e.id] ?? e.label}</span>
                  <span className="picker-option-note">
                    {descriptions[e.id] ?? "调整模型的推理投入"}
                  </span>
                </span>
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
          <DropdownMenuSeparator />
          <p className="picker-hint">应用于下一次发送</p>
          {change.error && (
            <p className="picker-error" role="alert">
              {change.error.message}
            </p>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}
