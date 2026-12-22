import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Search,
  Archive,
  Pin,
  PinOff,
  MoreHorizontal,
  Pencil,
  GitBranch,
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
export function Navigation({
  conversations,
  id,
  onSelect,
  onArchive,
  loading = false,
  failed = false,
}: {
  conversations: Conversation[];
  id: string | null;
  onSelect: (conversation: Conversation) => void;
  onArchive: (id: string) => void;
  loading?: boolean;
  failed?: boolean;
}) {
  const query = useQueryClient();
  const [renaming, setRenaming] = useState<Conversation | null>(null);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const visible = conversations
    .filter(
      (row) =>
        !row.archived &&
        row.title.toLocaleLowerCase().includes(search.toLocaleLowerCase()),
    )
    .sort((a, b) => Number(b.pinned) - Number(a.pinned));
  async function update(row: Conversation, change: unknown) {
    setError("");
    try {
      await platformRequest(`/conversations/${row.id}`, "PATCH", change);
      if ((change as { archived?: boolean }).archived) onArchive(row.id);
      await query.invalidateQueries({ queryKey: ["conversations"] });
      setRenaming(null);
    } catch (cause) {
      setError((cause as Error).message);
    }
  }
  return (
    <TooltipProvider delayDuration={400}>
      <nav
        className="flex min-h-40 flex-1 flex-col gap-2 overflow-y-auto"
        aria-label="对话列表"
      >
        <div className="conversation-search">
          <Search aria-hidden="true" />
          <Input
            aria-label="搜索对话"
            placeholder="搜索对话…"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </div>
        {error && <p role="alert">{error}</p>}
        <p className="sidebar-section-label">
          最近对话{!loading && !failed ? ` · ${visible.length}` : ""}
        </p>
        {loading && (
          <LoadingNotice label="正在读取对话…" className="min-h-16" />
        )}
        {!loading && !failed && !visible.length && (
          <p className="px-3 py-6 text-sm text-muted-foreground">
            {search ? "没有匹配的对话" : "开始一段新对话"}
          </p>
        )}
        {visible.map((row) => (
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
                  className="conversation-title min-w-0 flex-1 justify-start"
                  onClick={() => onSelect(row)}
                >
                  {row.pinned && <Pin />}
                  {row.trial_revision != null && (
                    <span className="text-xs text-muted-foreground">
                      试运行
                    </span>
                  )}
                  <span className="truncate">{row.title}</span>
                </Button>
              </TooltipTrigger>
              <TooltipContent side="right" className="max-w-80 break-words">
                {row.title}
                {row.agent_version && (
                  <>
                    {" "}
                    · {row.trial_revision != null ? "试运行" : "版本"}{" "}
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
                  aria-label={`${row.title} 的操作`}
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
        ))}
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
