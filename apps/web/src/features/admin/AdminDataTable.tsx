// Adapted from shadcn-admin TasksTable and row actions; see components/data-table/README.md.
import { useMemo, useState } from "react";
import { LoadingNotice } from "@/components/loading-notice";
import { cn } from "cn";
import {
  flexRender,
  getCoreRowModel,
  useReactTable,
  type ColumnDef,
  type RowSelectionState,
  type VisibilityState,
} from "@tanstack/react-table";
import { MoreHorizontal, SlidersHorizontal, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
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
import { AdminPagination } from "./AdminPagination";
import type { Row } from "./types";

export type ListSection = "users" | "agents";
export type ListPage = { total: number; items: Row[] };
const emptyRows: Row[] = [];
function LoadingRow({ columns }: { columns: number }) {
  return (
    <TableRow>
      <TableCell
        colSpan={columns}
        className="h-16 text-center text-muted-foreground"
      >
        <LoadingNotice />
      </TableCell>
    </TableRow>
  );
}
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
  onOpen?: (row: Row, returnFocus?: HTMLElement) => void;
  onAgents: (row: Row) => void;
  onDelete: (rows: Row[], clear: () => void, returnFocus?: HTMLElement) => void;
}) {
  const [selecting, setSelecting] = useState(false);
  const showSelection = selecting;
  const scope = JSON.stringify({
    offset,
    filters,
    // A background refresh must not move a selection to a newer draft.
    revisions: page?.items.map(({ id, revision }) => [id, revision]),
  });
  const [selection, setSelection] = useState<{
    scope: string;
    rows: RowSelectionState;
  }>({ scope, rows: {} });
  // Advance the remembered scope as well as clearing its visible selection;
  // returning to an earlier page/filter must not resurrect hidden checkboxes.
  if (selection.scope !== scope) setSelection({ scope, rows: {} });
  const rowSelection = selection.scope === scope ? selection.rows : {};
  const [columnVisibility, setColumnVisibility] = useState<VisibilityState>({});
  const labels = {
    name: section === "users" ? "账户" : "名称",
    owner: section === "users" ? "角色" : "所属用户",
    status: "状态",
  };
  const entityName = "智能体";
  const columns = useMemo<ColumnDef<Row>[]>(
    () => [
      ...(section !== "users" && showSelection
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
                  aria-label={`选择智能体 ${row.id.slice(0, 8)}`}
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
        accessorFn: (row) => row.name || row.email,
        header: section === "users" ? "账户" : "名称",
        size: 440,
        enableHiding: false,
        cell: ({ row: { original: row } }) => (
          <div className="flex min-w-0 flex-col gap-1">
            {section === "users" || !onOpen || row.status === "已删除" ? (
              <span className="line-clamp-2 break-words">
                {section === "users" ? row.email : row.name}
              </span>
            ) : (
              <Button
                variant="link"
                data-admin-focus={`agent:${row.id}`}
                className="h-auto max-w-full whitespace-normal p-0 text-center"
                onClick={(event) => onOpen(row, event.currentTarget)}
              >
                <span className="line-clamp-2 break-words" title={row.name}>
                  {row.name}
                </span>
              </Button>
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
            variant={
              section === "users"
                ? row.is_active
                  ? "success"
                  : "secondary"
                : row.status === "已发布"
                  ? "success"
                  : row.status === "草稿"
                    ? "info"
                    : "secondary"
            }
          >
            {section === "users"
              ? row.is_active
                ? "已启用"
                : "已停用"
              : row.status}
          </Badge>
        ),
      },
      {
        id: "actions",
        header: "操作",
        size: 72,
        enableHiding: false,
        cell: ({ row: { original: row } }) =>
          section === "agents" && row.status === "已删除" ? null : (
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
                  {section === "agents" && onOpen && (
                    <DropdownMenuItem onSelect={() => onOpen(row)}>
                      编辑智能体
                    </DropdownMenuItem>
                  )}
                  {section === "users" && (
                    <DropdownMenuItem onSelect={() => onAgents(row)}>
                      查看智能体
                    </DropdownMenuItem>
                  )}
                </DropdownMenuGroup>
                {section === "agents" && (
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
    [section, entityName, onOpen, onAgents, onDelete, showSelection],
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
        {section === "agents" && (
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              table.resetRowSelection();
              setSelecting(!selecting);
            }}
          >
            {selecting ? "取消多选" : "多选"}
          </Button>
        )}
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
        <Table className="min-w-[48rem] table-fixed" aria-busy={pending}>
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
              <LoadingRow columns={table.getVisibleLeafColumns().length} />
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
      <AdminPagination
        total={page?.total ?? 0}
        count={page?.items.length ?? 0}
        offset={offset}
        pending={pending}
        failed={failed}
        onOffset={onOffset}
      />
    </div>
  );
}
