import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectTrigger,
  SelectValue,
  SelectContent,
  SelectGroup,
  SelectItem,
} from "@/components/ui/select";
import type { ReactNode } from "react";

export type Filters = {
  search: string;
  status: string;
  role: string;
  owner_id: string;
  owner_label: string;
};
export const emptyFilters: Filters = {
  search: "",
  status: "",
  role: "",
  owner_id: "",
  owner_label: "",
};
export function ListFilters({
  section,
  value,
  onChange,
  children,
}: {
  section: "users" | "agents";
  value: Filters;
  onChange: (value: Filters) => void;
  children?: ReactNode;
}) {
  const update = (key: keyof Filters, next: string) =>
    onChange({
      ...value,
      [key]: next,
      ...(key === "owner_id" && !next ? { owner_label: "" } : {}),
    });
  const select = (key: keyof Filters, label: string, options: string[][]) => (
    <Select
      value={value[key] || "all"}
      onValueChange={(next) => update(key, next === "all" ? "" : next)}
    >
      <SelectTrigger aria-label={label} className="w-auto min-w-28">
        <SelectValue placeholder={label} />
      </SelectTrigger>
      <SelectContent>
        <SelectGroup>
          <SelectItem value="all">{label}</SelectItem>
          {options.map(([id, text]) => (
            <SelectItem key={id} value={id}>
              {text}
            </SelectItem>
          ))}
        </SelectGroup>
      </SelectContent>
    </Select>
  );
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Input
        className="min-w-60 flex-1 sm:max-w-sm"
        aria-label="搜索记录"
        placeholder={
          section === "users" ? "搜索用户邮箱" : "搜索智能体名称或用户邮箱"
        }
        value={value.search}
        onChange={(e) => update("search", e.target.value)}
      />
      {select(
        "status",
        "全部状态",
        section === "users"
          ? [
              ["active", "已启用"],
              ["inactive", "已停用"],
            ]
          : [
              ["draft", "草稿"],
              ["published", "已发布"],
              ["archived", "已删除"],
            ],
      )}
      {section === "users" &&
        select("role", "全部角色", [
          ["admin", "管理员"],
          ["member", "普通用户"],
        ])}
      {value.owner_id && (
        <Button
          variant="secondary"
          size="sm"
          onClick={() => update("owner_id", "")}
        >
          <span className="max-w-60 truncate" title={value.owner_label}>
            用户：{value.owner_label || value.owner_id}
          </span>{" "}
          ×
        </Button>
      )}
      {Object.values(value).some(Boolean) && (
        <Button
          variant="ghost"
          size="sm"
          onClick={() => onChange(emptyFilters)}
        >
          清除筛选
        </Button>
      )}
      <div className="ml-auto">{children}</div>
    </div>
  );
}
