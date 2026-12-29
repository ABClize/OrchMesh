import { activityLabel } from "@/features/observation/model";
import { useConversationSearch } from "./useConversationSearch";
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  ChevronRight,
  Pin,
  PinOff,
  MoreHorizontal,
  Pencil,
  GitBranch,
  X,
} from "lucide-react";
import type { components } from "@/lib/api-schema";
import { platformRequest } from "@/lib/platform";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { LoadingNotice } from "@/components/loading-notice";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { Field, FieldLabel } from "@/components/ui/field";
import {
  Dialog,
  DialogContent,
  DialogTitle,
  DialogHeader,
  DialogDescription,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
} from "@/components/ui/dropdown-menu";
type Conversation = components["schemas"]["ConversationRead"];
function isTrial(row: Conversation) {
  return row.trial_revision != null || row.trial_card_id != null;
}

export function Navigation({
  ownerId,
  conversations,
  id,
  onSelect,
  onArchive,
  loading = false,
  failed = false,
}: {
  ownerId: string;
  conversations: Conversation[];
  id: string | null;
  onSelect: (conversation: Conversation) => void;
  onArchive: (id: string) => void;
  loading?: boolean;
  failed?: boolean;
}) {
  const query = useQueryClient();
  const [renaming, setRenaming] = useState<Conversation | null>(null);
  const [lastArchivedId, setLastArchivedId] = useState<string | null>(null);
  const lastArchived =
    lastArchivedId &&
    conversations.find((row) => row.id === lastArchivedId && row.archived);
  const [restoring, setRestoring] = useState(false);
  const [error, setError] = useState("");
  const { search, rows, field, searching, matches, emptyMessage } =
    useConversationSearch(ownerId, conversations, false);
  const recent: Conversation[] = [];
  const trials: Conversation[] = [];
  for (const row of rows.sort((a, b) => Number(b.pinned) - Number(a.pinned))) {
    if (!search && !row.pinned && isTrial(row)) trials.push(row);
    else recent.push(row);
  }
  async function update(
    row: Conversation,
    change: components["schemas"]["ConversationUpdate"],
  ) {
    if (change.archived === false) setRestoring(true);
    setError("");
    try {
      await platformRequest(`/conversations/${row.id}`, "PATCH", change);
      if (change.archived) {
        setLastArchivedId(row.id);
        onArchive(row.id);
      } else if (change.archived === false) {
        setLastArchivedId((last) => (last === row.id ? null : last));
      }
      await query.invalidateQueries({ queryKey: ["conversations"] });
      setRenaming(null);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      if (change.archived === false) setRestoring(false);
    }
  }
  function renderRow(row: Conversation) {
    const snippet = matches.get(row.id);
    const trial = isTrial(row);
    const sample = snippet || (trial ? row.title : null);
    const revision =
      row.trial_revision != null ? `修订 ${row.trial_revision}` : "";
    const status = row.trial_status
      ? activityLabel(row.trial_status)
      : !row.agent_version
        ? "待试运行"
        : "";
    const detail = [revision, status].filter(Boolean).join(" · ");
    const label =
      trial && row.trial_name
        ? [row.trial_name, detail].filter(Boolean).join(" · ")
        : "";
    return (
      <div
        key={row.id}
        data-selected={row.id === id}
        className="conversation-row flex items-center gap-1"
      >
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              aria-current={row.id === id ? "page" : undefined}
              className="conversation-title min-w-0 flex-1 flex-col items-stretch gap-0 text-left"
              data-snippet={!!sample}
              aria-label={label || undefined}
              aria-description={sample ?? undefined}
              onClick={() => onSelect(row)}
            >
              <span className="flex min-w-0 items-center gap-1.5">
                {row.pinned && <Pin />}
                {row.is_branch && (
                  <span className="shrink-0 text-xs text-muted-foreground">
                    分支
                  </span>
                )}
                {trial ? (
                  <span className="flex min-w-0 flex-wrap items-baseline gap-x-2">
                    <span className="truncate">
                      {row.trial_name || "试运行"}
                    </span>
                    {detail && (
                      <span className="text-xs text-muted-foreground">
                        {detail}
                      </span>
                    )}
                  </span>
                ) : (
                  <span className="truncate">{row.title}</span>
                )}
              </span>
              {sample && (
                <span
                  aria-hidden="true"
                  className="truncate text-xs text-muted-foreground"
                >
                  {trial && (row.pinned || search) && "试运行 · "}
                  <span>{sample}</span>
                </span>
              )}
            </Button>
          </TooltipTrigger>
          <TooltipContent side="right" className="max-w-80 break-words">
            {label && (
              <>
                {label}
                <br />
              </>
            )}
            {row.title}
            {row.agent_version && (
              <>
                {" "}
                · {isTrial(row) ? "试运行" : "版本"}{" "}
                {row.agent_version.slice(0, 8)}
              </>
            )}
          </TooltipContent>
        </Tooltip>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              aria-label={`${label ? label + " · " : ""}${row.title} 的操作`}
            >
              <MoreHorizontal />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent>
            <DropdownMenuGroup>
              <DropdownMenuItem onSelect={() => setRenaming(row)}>
                <Pencil />
                重命名
              </DropdownMenuItem>
              <DropdownMenuItem
                onSelect={() => void update(row, { pinned: !row.pinned })}
              >
                {row.pinned ? <PinOff /> : <Pin />}
                {row.pinned ? "取消置顶" : "置顶"}
              </DropdownMenuItem>
              <DropdownMenuItem
                onSelect={() => {
                  void update(row, { archived: true });
                }}
              >
                <Archive />
                归档
              </DropdownMenuItem>
              <DropdownMenuItem
                onSelect={() => {
                  void platformRequest<Conversation>(
                    `/conversations/${row.id}/fork`,
                    "POST",
                  )
                    .then(async (value) => {
                      await query.invalidateQueries({
                        queryKey: ["conversations"],
                      });
                      onSelect(value);
                    })
                    .catch((cause) => setError(cause.message));
                }}
              >
                <GitBranch />
                在新对话继续
              </DropdownMenuItem>
            </DropdownMenuGroup>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    );
  }
  return (
    <TooltipProvider delayDuration={400}>
      <nav
        className="flex min-h-40 flex-1 flex-col gap-2 overflow-y-auto"
        aria-label="对话列表"
      >
        {field}
        {error && <p role="alert">{error}</p>}
        <p className="sidebar-section-label">
          最近对话
          {!loading && !failed && !searching && recent.length > 0
            ? ` · ${recent.length}`
            : ""}
        </p>
        {loading && (
          <LoadingNotice label="正在读取对话…" className="min-h-16" />
        )}
        {!loading &&
          !failed &&
          !searching &&
          !rows.length &&
          (!search || emptyMessage) && (
            <p className="px-3 py-6 text-sm text-muted-foreground">
              {search ? emptyMessage : "开始一段新对话"}
            </p>
          )}
        {recent.map(renderRow)}
        {trials.length > 0 && (
          <details
            className="group flex-none"
            open={trials.some((row) => row.id === id)}
          >
            <summary className="flex cursor-pointer items-center gap-1 rounded-lg px-3 py-2 text-xs font-medium text-muted-foreground hover:bg-accent">
              <ChevronRight className="size-3.5 group-open:rotate-90" />
              试运行 · {trials.length}
            </summary>
            {trials.map(renderRow)}
          </details>
        )}
        {lastArchived && (
          <div
            role="status"
            className="sticky bottom-0 flex shrink-0 items-center gap-1 rounded-lg bg-muted py-1 pr-1 pl-3 text-xs"
          >
            <span
              className="min-w-0 flex-1 truncate"
              title={lastArchived.title}
            >
              已归档「{lastArchived.title}」
            </span>
            <Button
              size="xs"
              variant="link"
              disabled={restoring}
              onClick={() => void update(lastArchived, { archived: false })}
            >
              {restoring ? "恢复中" : "恢复"}
            </Button>
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="关闭归档提示"
              onClick={() => setLastArchivedId(null)}
            >
              <X />
            </Button>
          </div>
        )}
        <Dialog
          open={!!renaming}
          onOpenChange={(open) => {
            if (!open) setRenaming(null);
          }}
        >
          <DialogContent>
            <DialogHeader>
              <DialogTitle>重命名对话</DialogTitle>
              <DialogDescription>更改列表中的名称。</DialogDescription>
            </DialogHeader>
            <form
              onSubmit={(event) => {
                event.preventDefault();
                if (renaming)
                  void update(renaming, {
                    title: String(
                      new FormData(event.currentTarget).get("title"),
                    ),
                  });
              }}
            >
              <Field>
                <FieldLabel htmlFor="rename">名称</FieldLabel>
                <Input
                  id="rename"
                  name="title"
                  defaultValue={renaming?.title}
                  required
                  maxLength={120}
                />
                <Button type="submit">保存</Button>
              </Field>
            </form>
          </DialogContent>
        </Dialog>
      </nav>
    </TooltipProvider>
  );
}
