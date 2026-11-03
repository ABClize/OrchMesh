import {
  ChevronFirst,
  ChevronLast,
  ChevronLeft,
  ChevronRight,
} from "lucide-react";
import { Button } from "@/components/ui/button";

export function AdminPagination({
  total,
  count,
  offset,
  pending,
  failed,
  onOffset,
  unit = "条",
  prefix = "",
  compact = false,
}: {
  total: number;
  count: number;
  offset: number;
  pending: boolean;
  failed: boolean;
  onOffset: (offset: number) => void;
  unit?: string;
  prefix?: string;
  compact?: boolean;
}) {
  const pages = Math.max(1, Math.ceil(total / 50));
  return (
    <div
      aria-label={`${prefix || "记录"}分页`}
      className="flex flex-wrap items-center justify-between gap-3 text-sm text-muted-foreground"
    >
      <span>
        {pending
          ? "正在查询…"
          : failed
            ? "查询失败"
            : `第 ${offset / 50 + 1}/${pages} 页 · ${total ? offset + 1 : 0}–${offset + count} ${unit}，共 ${total} ${unit}`}
      </span>
      {(!compact || pages > 1 || offset > 0) && (
        <div className="flex items-center gap-2">
          <span className="mr-2">每页 50 {unit}</span>
          <Button
            variant="outline"
            size="icon-sm"
            aria-label={`${prefix}第一页`}
            disabled={pending || offset === 0}
            onClick={() => onOffset(0)}
          >
            <ChevronFirst />
          </Button>
          <Button
            variant="outline"
            size="icon-sm"
            aria-label={`${prefix}上一页`}
            disabled={pending || offset === 0}
            onClick={() => onOffset(Math.max(0, offset - 50))}
          >
            <ChevronLeft />
          </Button>
          <Button
            variant="outline"
            size="icon-sm"
            aria-label={`${prefix}下一页`}
            disabled={pending || offset + 50 >= total}
            onClick={() => onOffset(offset + 50)}
          >
            <ChevronRight />
          </Button>
          <Button
            variant="outline"
            size="icon-sm"
            aria-label={`${prefix}最后一页`}
            disabled={pending || offset + 50 >= total}
            onClick={() => onOffset((pages - 1) * 50)}
          >
            <ChevronLast />
          </Button>
        </div>
      )}
    </div>
  );
}
