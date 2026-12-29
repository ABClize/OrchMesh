import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Archive, ArchiveRestore, RefreshCw, Trash2 } from "lucide-react";
import type { components } from "@/lib/api-schema";
import { platformRequest } from "@/lib/platform";
import { Button } from "@/components/ui/button";
import { useConversationSearch } from "./useConversationSearch";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { LoadingNotice } from "@/components/loading-notice";
import {
  Empty,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
  EmptyDescription,
} from "@/components/ui/empty";
import {
  Table,
  TableHeader,
  TableHead,
  TableBody,
  TableRow,
  TableCell,
} from "@/components/ui/table";
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogCancel,
} from "@/components/ui/alert-dialog";

type Conversation = components["schemas"]["ConversationRead"];

function CreatedAt({ value }: { value: string }) {
  return (
    <time dateTime={value} className="tabular-nums">
      {new Date(value).toLocaleString("zh-CN")}
    </time>
  );
}

export type ArchivedConversationsProps = {
  ownerId: string;
  conversations: Conversation[];
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
  onOpen: (conversation: Conversation) => void;
  onDeleted: (id: string) => void;
};

export function ArchivedConversations({
  ownerId,
  conversations,
  loading,
  failed,
  onRetry,
  onOpen,
  onDeleted,
}: ArchivedConversationsProps) {
  const query = useQueryClient();
  const [pending, setPending] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Conversation | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState<{ id: string; text: string } | null>(
    null,
  );
  const searchRef = useRef<HTMLInputElement>(null);
  const returnFocus = useRef<HTMLElement | null>(null);
  const archived = conversations.filter((row) => row.archived);
  const { search, rows, field, searching, matches, emptyMessage } =
    useConversationSearch(ownerId, archived, true, searchRef);

  async function restore(row: Conversation) {
    if (pending) return;
    setPending(row.id);
    setError("");
    setNotice(null);
    try {
      await platformRequest(`/conversations/${row.id}`, "PATCH", {
        archived: false,
      });
      await query.invalidateQueries({ queryKey: ["conversations"] });
      setNotice({
        id: row.id,
        text: `已恢复“${row.title}”，可在最近对话中继续查看。`,
      });
      searchRef.current?.focus();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "恢复失败，请重试。");
    } finally {
      setPending(null);
    }
  }

  async function remove() {
    if (!deleting || pending) return;
    setPending(deleting.id);
    setError("");
    setNotice(null);
    try {
      await platformRequest(`/conversations/${deleting.id}`, "DELETE");
      onDeleted(deleting.id);
      await query.invalidateQueries({ queryKey: ["conversations"] });
      setNotice({ id: deleting.id, text: `已删除“${deleting.title}”。` });
      setDeleting(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "删除失败，请重试。");
    } finally {
      setPending(null);
    }
  }

  return (
    <section
      className="flex min-w-0 flex-col gap-4"
      aria-label="已归档对话管理"
    >
      <div>
        <h2 className="text-lg font-medium">已归档对话</h2>
        <p className="mt-2 text-sm text-muted-foreground">
          归档对话会从最近列表中收起，你可以在这里查看或恢复。
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {field}
        <Button
          variant="outline"
          size="sm"
          disabled={!!pending || loading}
          onClick={onRetry}
        >
          <RefreshCw data-icon="inline-start" />
          刷新
        </Button>
      </div>
      {failed && (
        <Alert variant="destructive">
          <AlertDescription>加载对话失败，请刷新后重试。</AlertDescription>
        </Alert>
      )}
      {error && !deleting && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      {notice && !archived.some((row) => row.id === notice.id) && (
        <p role="status" className="text-sm text-muted-foreground">
          {notice.text}
        </p>
      )}
      {loading ? (
        <LoadingNotice label="正在加载已归档对话…" className="min-h-16" />
      ) : rows.length ? (
        <div className="overflow-hidden rounded-xl border">
          <Table aria-label="已归档对话">
            <TableHeader>
              <TableRow>
                <TableHead>名称</TableHead>
                <TableHead className="hidden text-center sm:table-cell">
                  创建时间
                </TableHead>
                <TableHead className="text-right">操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => (
                <TableRow key={row.id}>
                  <TableCell className="w-full min-w-0 whitespace-normal py-4">
                    <Button
                      variant="link"
                      className="h-auto justify-start whitespace-normal p-0 text-left"
                      disabled={!!pending}
                      onClick={() => onOpen(row)}
                    >
                      {row.is_branch && (
                        <span className="shrink-0 text-xs text-muted-foreground">
                          分支
                        </span>
                      )}
                      <span className="line-clamp-2 break-words">
                        {row.trial_name && (
                          <>
                            {row.trial_name} · 修订 {row.trial_revision}
                            <br />
                          </>
                        )}
                        {row.title}
                      </span>
                    </Button>
                    {matches.get(row.id) && (
                      <div className="mt-1 line-clamp-1 text-xs text-muted-foreground wrap-anywhere">
                        {matches.get(row.id)}
                      </div>
                    )}
                    <div className="mt-1 text-xs text-muted-foreground sm:hidden">
                      <CreatedAt value={row.created_at} />
                    </div>
                  </TableCell>
                  <TableCell className="hidden text-center text-muted-foreground sm:table-cell">
                    <CreatedAt value={row.created_at} />
                  </TableCell>
                  <TableCell>
                    <div className="flex items-center justify-end gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={!!pending}
                        aria-label={`恢复对话“${row.title}”`}
                        onClick={() => void restore(row)}
                      >
                        <ArchiveRestore data-icon="inline-start" />
                        {pending === row.id ? "正在处理…" : "恢复"}
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        disabled={!!pending}
                        aria-label={`删除对话“${row.title}”`}
                        title="删除对话"
                        onClick={(event) => {
                          returnFocus.current = event.currentTarget;
                          setError("");
                          setDeleting(row);
                        }}
                      >
                        <Trash2 />
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      ) : !failed && !searching && (!search || emptyMessage) ? (
        <Empty className="min-h-56 border">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <Archive />
            </EmptyMedia>
            <EmptyTitle>{search ? emptyMessage : "暂无归档对话"}</EmptyTitle>
            <EmptyDescription>
              {!search && "在对话的更多菜单中选择“归档”后，可以在这里找回。"}
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      ) : null}
      {!loading && !failed && (
        <p className="text-sm text-muted-foreground">
          共 {archived.length} 个已归档对话
        </p>
      )}
      <AlertDialog
        open={!!deleting}
        onOpenChange={(open) => {
          if (!open && !pending) {
            setDeleting(null);
            setError("");
          }
        }}
      >
        <AlertDialogContent
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            (returnFocus.current?.isConnected
              ? returnFocus.current
              : searchRef.current
            )?.focus();
          }}
        >
          <AlertDialogHeader>
            <AlertDialogTitle>删除“{deleting?.title}”？</AlertDialogTitle>
            <AlertDialogDescription>
              此操作无法恢复这段对话。已交付的文件、执行记录和已有分支会保留。
            </AlertDialogDescription>
          </AlertDialogHeader>
          {error && (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={!!pending}>取消</AlertDialogCancel>
            <Button
              variant="destructive"
              disabled={!!pending}
              onClick={() => void remove()}
            >
              {pending ? "正在删除…" : "删除对话"}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
