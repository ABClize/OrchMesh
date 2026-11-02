// Adapted from shadcn-admin TasksTable and row actions; see components/data-table/README.md.
import { useMemo, useState } from "react";
import { cn } from "cn";
import {
  flexRender,
  getCoreRowModel,
  useReactTable,
  type ColumnDef,
  type RowSelectionState,
  type VisibilityState,
} from "@tanstack/react-table";
import {
  ChevronFirst,
  ChevronLast,
  ChevronLeft,
  ChevronRight,
  MoreHorizontal,
  SlidersHorizontal,
  Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuCheckboxItem,
  DropdownMenuSeparator,
  DropdownMenuLabel,
} from "@/components/ui/dropdown-menu";
import { DataTableBulkActions } from "@/components/data-table/bulk-actions";
import { ListFilters, type Filters } from "./ListFilters";
import type { Row } from "./types";

export type ListSection = "users" | "tasks" | "agents";
export type ListPage = { total: number; items: Row[] };
const emptyRows: Row[] = [];
const statuses: Record<string, string> = {
  queued: "排队中",
  running: "执行中",
  waiting: "等待中",
  completed: "已完成",
  failed: "失败",
  stopped: "已停止",
};

export function AdminDataTable({
  section,
  page,
  pending,
  failed,
  offset,
  filters,
  onOffset,
  onFilters,
  onOpen,
  onTasks,
  onAgents,
  onDelete,
}: {
  section: ListSection;
  page?: ListPage;
  pending: boolean;
  failed: boolean;
  offset: number;
  filters: Filters;
  onOffset: (offset: number) => void;
  onFilters: (filters: Filters) => void;
  onOpen: (row: Row) => void;
  onTasks: (row: Row) => void;
  onAgents: (row: Row) => void;
  onDelete: (rows: Row[], clear: () => void, returnFocus?: HTMLElement) => void;
}) {
  const scope = JSON.stringify({ offset, filters });
  const [selection, setSelection] = useState<{
    scope: string;
    rows: RowSelectionState;
  }>({ scope, rows: {} });
  const rowSelection = selection.scope === scope ? selection.rows : {};
  const [columnVisibility, setColumnVisibility] = useState<VisibilityState>({});
  const labels = {
    name: section === "users" ? "账户" : "名称",
    owner: section === "users" ? "角色" : "所属用户",
    status: "状态",
  };
  const entityName = section === "agents" ? "智能体" : "主任务";
  const columns = useMemo<ColumnDef<Row>[]>(
    () => [
      ...(section !== "users"
        ? [
            {
              id: "select",
              size: 48,
              enableHiding: false,
              header: ({ table }) => (
                <Checkbox
                  className="mx-auto"
                  aria-label={`选择本页可删除的${entityName}`}
                  disabled={
                    !table.getRowModel().rows.some((row) => row.getCanSelect())
                  }
                  checked={
                    table.getIsAllPageRowsSelected() ||
                    (table.getIsSomePageRowsSelected() && "indeterminate")
                  }
                  onCheckedChange={(checked) =>
                    table.toggleAllPageRowsSelected(checked === true)
                  }
                />
              ),
              cell: ({ row }) => (
                <Checkbox
                  className="mx-auto"
                  aria-label={`选择${section === "agents" ? "智能体" : "任务"} ${row.id.slice(0, 8)}`}
                  title={row.original.delete_block_reason ?? undefined}
                  disabled={!row.getCanSelect()}
                  checked={row.getCanSelect() && row.getIsSelected()}
                  onCheckedChange={(checked) =>
                    row.toggleSelected(checked === true)
                  }
                />
              ),
            } satisfies ColumnDef<Row>,
          ]
        : []),
      {
        id: "name",
        accessorFn: (row) => row.name || row.title || row.email,
        header: section === "users" ? "账户" : "名称",
        size: 440,
        enableHiding: false,
        cell: ({ row: { original: row } }) => (
          <div className="flex min-w-0 flex-col gap-1">
            {section === "users" ? (
              row.email
            ) : (
              <Button
                variant="link"
                className="h-auto max-w-full whitespace-normal p-0 text-center"
                onClick={() => onOpen(row)}
              >
                <span
                  className="line-clamp-2 break-words"
                  title={
                    section === "agents" ? row.name : row.title || row.name
                  }
                >
                  {section === "agents" ? row.name : row.title || row.name}
                </span>
              </Button>
            )}
            {section === "tasks" && (
              <p className="text-xs text-muted-foreground">
                {row.name} ·{" "}
                {row.created_at
                  ? new Date(row.created_at).toLocaleString()
                  : ""}{" "}
                · {row.id.slice(0, 8)}
              </p>
            )}
          </div>
        ),
      },
      {
        id: "owner",
        accessorFn: (row) => row.owner ?? row.email,
        header: section === "users" ? "角色" : "所属用户",
        size: 240,
        cell: ({ row: { original: row } }) => (
          <span title={row.owner}>
            {section === "users"
              ? row.is_superuser
                ? "管理员"
                : "普通用户"
              : row.owner}
          </span>
        ),
      },
      {
        id: "status",
        accessorKey: "status",
        header: "状态",
        size: 110,
        cell: ({ row: { original: row } }) => (
          <Badge
            variant={row.status === "failed" ? "destructive" : "secondary"}
          >
            {section === "users"
              ? row.is_active
                ? "已启用"
                : "已停用"
              : (statuses[row.status ?? ""] ?? row.status)}
          </Badge>
        ),
      },
      {
        id: "actions",
        header: "操作",
        size: 72,
        enableHiding: false,
        cell: ({ row: { original: row } }) => (
          <DropdownMenu modal={false}>
            <DropdownMenuTrigger asChild>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={`记录 ${row.id.slice(0, 8)} 的操作`}
              >
                <MoreHorizontal />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-44">
              <DropdownMenuGroup>
                {section !== "users" && (
                  <DropdownMenuItem onSelect={() => onOpen(row)}>
                    {section === "tasks"
                      ? "查看详情"
                      : row.status === "已删除"
                        ? "查看智能体"
                        : "编辑智能体"}
                  </DropdownMenuItem>
                )}
                {section !== "tasks" && (
                  <DropdownMenuItem onSelect={() => onTasks(row)}>
                    查看任务
                  </DropdownMenuItem>
                )}
                {section === "users" && (
                  <DropdownMenuItem onSelect={() => onAgents(row)}>
                    查看智能体
                  </DropdownMenuItem>
                )}
              </DropdownMenuGroup>
              {section === "tasks" && (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuGroup>
                    <DropdownMenuItem
                      variant="destructive"
                      disabled={!row.can_delete}
                      title={row.delete_block_reason ?? undefined}
                      onSelect={() => onDelete([row], () => {})}
                    >
                      <Trash2 />
                      {row.parent_id ? "随主任务删除" : "删除任务"}
                    </DropdownMenuItem>
                  </DropdownMenuGroup>
                </>
              )}
              {section === "agents" && row.status !== "已删除" && (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuGroup>
                    <DropdownMenuItem
                      variant="destructive"
                      onSelect={() => onDelete([row], () => {})}
                    >
                      <Trash2 />
                      删除智能体
                    </DropdownMenuItem>
                  </DropdownMenuGroup>
                </>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        ),
      },
    ],
    [section, entityName, onOpen, onTasks, onAgents, onDelete],
  );
  // TanStack Table v8 exposes a mutable table instance; keep its own state model.
  const table = useReactTable({
    data: page?.items ?? emptyRows,
    columns,
    getCoreRowModel: getCoreRowModel(),
    getRowId: (row) => row.id,
    manualPagination: true,
    manualFiltering: true,
    pageCount: Math.max(1, Math.ceil((page?.total ?? 0) / 50)),
    state: {
      rowSelection,
      columnVisibility,
      pagination: { pageIndex: offset / 50, pageSize: 50 },
    },
    enableRowSelection: (row) =>
      section !== "users" && !!row.original.can_delete,
    onRowSelectionChange: (next) =>
      setSelection({
        scope,
        rows: typeof next === "function" ? next(rowSelection) : next,
      }),
    onColumnVisibilityChange: setColumnVisibility,
    onPaginationChange: (next) => {
      const previous = { pageIndex: offset / 50, pageSize: 50 };
      const value = typeof next === "function" ? next(previous) : next;
      onOffset(value.pageIndex * 50);
    },
  });
  const selected = table
    .getSelectedRowModel()
    .rows.filter((row) => row.getCanSelect())
    .map((row) => row.original);
  return (
    <div className="flex flex-col gap-4">
      <ListFilters section={section} value={filters} onChange={onFilters}>
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <Button variant="outline" size="sm">
              <SlidersHorizontal data-icon="inline-start" />
              显示列
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-40">
            <DropdownMenuLabel>显示列</DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuGroup>
              {table
                .getAllColumns()
                .filter((column) => column.getCanHide())
                .map((column) => (
                  <DropdownMenuCheckboxItem
                    key={column.id}
                    checked={column.getIsVisible()}
                    onCheckedChange={(checked) =>
                      column.toggleVisibility(!!checked)
                    }
                  >
                    {labels[column.id as keyof typeof labels]}
                  </DropdownMenuCheckboxItem>
                ))}
            </DropdownMenuGroup>
          </DropdownMenuContent>
        </DropdownMenu>
      </ListFilters>
      <DataTableBulkActions table={table} entityName={entityName}>
        <Button
          variant="destructive"
          onClick={(event) =>
            onDelete(
              selected,
              () => table.resetRowSelection(),
              event.currentTarget,
            )
          }
        >
          <Trash2 data-icon="inline-start" />
          批量删除（{selected.length}）
        </Button>
      </DataTableBulkActions>
      <div className="overflow-hidden rounded-xl border">
        <Table className="min-w-[48rem] table-fixed">
          <TableHeader>
            {table.getHeaderGroups().map((group) => (
              <TableRow key={group.id}>
                {group.headers.map((header) => (
                  <TableHead
                    key={header.id}
                    className={cn(
                      "px-2 text-center",
                      header.column.id === "select" && "px-0",
                    )}
                    style={{ width: header.getSize() }}
                  >
                    {header.isPlaceholder
                      ? null
                      : flexRender(
                          header.column.columnDef.header,
                          header.getContext(),
                        )}
                  </TableHead>
                ))}
              </TableRow>
            ))}
          </TableHeader>
          <TableBody>
            {pending ? (
              Array.from({ length: 4 }, (_, i) => (
                <TableRow key={i}>
                  <TableCell
                    colSpan={table.getVisibleLeafColumns().length}
                    className="p-4"
                  >
                    <Skeleton className="h-12 w-full" />
                  </TableCell>
                </TableRow>
              ))
            ) : table.getRowModel().rows.length ? (
              table.getRowModel().rows.map((row) => (
                <TableRow
                  key={row.id}
                  data-state={
                    row.getCanSelect() && row.getIsSelected()
                      ? "selected"
                      : undefined
                  }
                >
                  {row.getVisibleCells().map((cell) => (
                    <TableCell
                      key={cell.id}
                      className={cn(
                        "overflow-hidden whitespace-normal px-2 py-4 text-center",
                        cell.column.id === "select" && "px-0",
                      )}
                    >
                      {flexRender(
                        cell.column.columnDef.cell,
                        cell.getContext(),
                      )}
                    </TableCell>
                  ))}
                </TableRow>
              ))
            ) : (
              <TableRow>
                <TableCell
                  colSpan={table.getVisibleLeafColumns().length}
                  className="h-28 text-center text-muted-foreground"
                >
                  {failed ? "查询失败，请重试。" : "没有符合条件的记录。"}
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3 text-sm text-muted-foreground">
        <span>
          {pending
            ? "正在查询…"
            : failed
              ? "查询失败"
              : `第 ${offset / 50 + 1}/${table.getPageCount()} 页 · ${page?.total ? offset + 1 : 0}–${offset + (page?.items.length ?? 0)} 条，共 ${page?.total ?? 0} 条`}
        </span>
        <div className="flex items-center gap-2">
          <span className="mr-2">每页 50 条</span>
          <Button
            variant="outline"
            size="icon-sm"
            aria-label="第一页"
            disabled={pending || !table.getCanPreviousPage()}
            onClick={() => table.firstPage()}
          >
            <ChevronFirst />
          </Button>
          <Button
            variant="outline"
            size="icon-sm"
            aria-label="上一页"
            disabled={pending || !table.getCanPreviousPage()}
            onClick={() => table.previousPage()}
          >
            <ChevronLeft />
          </Button>
          <Button
            variant="outline"
            size="icon-sm"
            aria-label="下一页"
            disabled={pending || !table.getCanNextPage()}
            onClick={() => table.nextPage()}
          >
            <ChevronRight />
          </Button>
          <Button
            variant="outline"
            size="icon-sm"
            aria-label="最后一页"
            disabled={pending || !table.getCanNextPage()}
            onClick={() => table.lastPage()}
          >
            <ChevronLast />
          </Button>
        </div>
      </div>
    </div>
  );
}
