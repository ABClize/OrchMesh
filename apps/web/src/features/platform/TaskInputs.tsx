import {
  Popover,
  PopoverTrigger,
  PopoverContent,
} from "@/components/ui/popover";
import { useAuiState } from "@assistant-ui/react";
import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Download, Eye, Paperclip, Plus } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { platformRequest } from "@/lib/platform";
import type { components } from "@/lib/api-schema";
import { downloadFile } from "../workspace/files";
import { FilePreview } from "../workspace/WorkspaceFiles";
import {
  Dialog,
  DialogContent,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";

type ConversationFile = components["schemas"]["ConversationFile"];
export type SelectedFile = Pick<ConversationFile, "id" | "name"> & {
  label: string;
};
const sources = { delivery: "助手交付", upload: "我上传的" };

function fileLabel(file: ConversationFile, fresh: boolean, duplicate: boolean) {
  const source = fresh ? "刚上传" : sources[file.source];
  const time =
    file.created_at && new Date(file.created_at).toLocaleString("zh-CN");
  const suffix = duplicate && `#${file.id.slice(-8)}`;
  return {
    short: [source, suffix].filter(Boolean).join(" · "),
    full: [source, time, suffix].filter(Boolean).join(" · "),
  };
}

export function UserUploads() {
  const files = useAuiState((s) => s.message.metadata.custom.uploads) as
    ConversationFile[] | undefined;
  const [error, setError] = useState("");
  if (!files?.length) return null;
  return (
    <div className="col-span-full flex min-w-0 flex-wrap justify-end gap-2">
      {files.map((file) => {
        const duplicate = files.some(
          (item) => item.name === file.name && item.id !== file.id,
        );
        const label = fileLabel(file, false, duplicate);
        return (
          <div
            key={file.id}
            className="flex min-w-0 max-w-full items-center rounded-xl border px-1"
          >
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="h-auto min-w-0 shrink gap-2 py-2 text-start font-normal whitespace-normal"
              aria-label={`下载核对 ${file.name} ${label.full}`}
              title={`下载核对 · ${label.full}`}
              onClick={() => {
                setError("");
                void downloadFile(file.path).catch((cause: Error) =>
                  setError(cause.message),
                );
              }}
            >
              <Paperclip className="text-muted-foreground" />
              <bdi className="min-w-0 [overflow-wrap:anywhere]">
                {file.name}
              </bdi>
              <span className="shrink-0 text-xs text-muted-foreground">
                {label.short}
              </span>
              <Download className="text-muted-foreground" />
            </Button>
            <Dialog>
              <DialogTrigger asChild>
                <Button
                  type="button"
                  size="icon-sm"
                  variant="ghost"
                  aria-label={`预览原件 ${file.name} ${label.full}`}
                  title="预览原件"
                >
                  <Eye className="text-muted-foreground" />
                </Button>
              </DialogTrigger>
              <DialogContent
                className="grid-cols-1 sm:max-w-3xl"
                aria-describedby={undefined}
              >
                <DialogTitle className="pr-8 leading-snug wrap-anywhere">
                  预览原件 <bdi>{file.name}</bdi>
                </DialogTitle>
                <FilePreview path={file.path} />
              </DialogContent>
            </Dialog>
          </div>
        );
      })}
      {error && (
        <p role="alert" className="w-full text-end text-sm text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}

export function AddTaskFiles({
  disabled,
  onSelect,
  inMenu = false,
}: {
  disabled: boolean;
  onSelect: (files: File[]) => void;
  inMenu?: boolean;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size={inMenu ? "sm" : "icon"}
        className={inMenu ? "self-start" : "composer-add-trigger"}
        aria-label="添加附件"
        title={inMenu ? "上传到此对话" : "添加附件，发送消息时上传"}
        disabled={disabled}
        onClick={() => inputRef.current?.click()}
      >
        {inMenu ? (
          <>
            <Paperclip />
            添加附件
          </>
        ) : (
          <Plus />
        )}
      </Button>
      <input
        ref={inputRef}
        hidden
        aria-label="上传任务附件，每个文件最多 20 MiB"
        type="file"
        multiple
        disabled={disabled}
        onChange={(event) => {
          onSelect(Array.from(event.target.files ?? []));
          event.target.value = "";
        }}
      />
    </>
  );
}

export function TaskInputs({
  id,
  disabled,
  uploading,
  onUpload,
  uploadedIds,
  selected,
  onSelect,
}: {
  id: string;
  disabled: boolean;
  uploading: boolean;
  onUpload: (files: File[]) => void;
  uploadedIds: ReadonlySet<string>;
  selected: SelectedFile[];
  onSelect?: (files: SelectedFile[]) => void;
}) {
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);
  const files = useQuery({
    queryKey: onSelect ? ["inputs", id, "delegable"] : ["inputs", id],
    enabled: open,
    queryFn: ({ signal }) =>
      platformRequest<ConversationFile[]>(
        `/conversations/${id}/inputs${onSelect ? "?delegable=true" : ""}`,
        "GET",
        undefined,
        signal,
      ),
  });
  // A cached list can predate the latest delivery or a revoked grant.
  const available = files.isSuccess && !files.isFetching ? files.data : [];
  const counts = new Map<string, number>();
  for (const file of available)
    counts.set(file.name, (counts.get(file.name) ?? 0) + 1);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="composer-add-trigger relative"
          aria-label={
            selected.length
              ? `添加附件，本次可转交 ${selected.length} 个文件`
              : "添加附件"
          }
          title={onSelect ? "添加附件或选择本次可转交的文件" : "添加附件"}
          disabled={disabled}
        >
          <Plus />
          {selected.length > 0 && (
            <span className="absolute -top-1 -right-1 min-w-4 rounded-full bg-primary px-1 text-[10px] leading-4 text-primary-foreground">
              {selected.length}
            </span>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent
        side="top"
        align="start"
        className="max-h-[var(--radix-popover-content-available-height)] w-96 max-w-[calc(100vw-2rem)] overflow-y-auto"
      >
        <section aria-label="任务附件" className="flex flex-col gap-2">
          <AddTaskFiles
            inMenu
            disabled={disabled}
            onSelect={(files) => {
              onUpload(files);
              if (files.some((file) => file.size === 0)) setOpen(false);
            }}
          />
          {uploading && <p role="status">正在上传…</p>}
          {files.isFetching && <p role="status">正在读取文件…</p>}
          {!onSelect && !!available.length && (
            <p className="text-sm text-muted-foreground [overflow-wrap:anywhere]">
              已上传的附件 {available.map((file) => file.name).join("、")}
            </p>
          )}
          {onSelect && !!(available.length || selected.length) && (
            <>
              <div className="flex items-center justify-between gap-2 border-t pt-2">
                <h3 className="font-medium">对话文件</h3>
                {selected.length > 0 && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={disabled}
                    onClick={() => onSelect([])}
                  >
                    清空
                  </Button>
                )}
              </div>
              <p className="text-xs text-muted-foreground">
                勾选后，主助手可在本次请求中把文件转交给协作者。未勾选的文件仍可由主助手读取和引用。
              </p>
              <ul className="max-h-56 overflow-y-auto">
                {available.map((file) => {
                  const checked = selected.some((item) => item.id === file.id);
                  const label = fileLabel(
                    file,
                    uploadedIds.has(file.id),
                    (counts.get(file.name) ?? 0) > 1,
                  );
                  return (
                    <li
                      key={file.id}
                      className="flex items-center gap-1 rounded-md px-1 hover:bg-muted"
                    >
                      <label className="flex min-w-0 flex-1 items-center gap-2 py-2">
                        <Checkbox
                          checked={checked}
                          disabled={
                            disabled || (!checked && selected.length >= 100)
                          }
                          onCheckedChange={(value) =>
                            onSelect(
                              value === true
                                ? [
                                    ...selected,
                                    {
                                      id: file.id,
                                      name: file.name,
                                      label: label.short,
                                    },
                                  ]
                                : selected.filter(
                                    (item) => item.id !== file.id,
                                  ),
                            )
                          }
                        />
                        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                          <bdi>{file.name}</bdi>
                          <small className="block text-xs text-muted-foreground">
                            {label.full} · {Math.ceil(file.size / 1024)} KB
                          </small>
                        </span>
                      </label>
                      <Button
                        type="button"
                        size="icon-sm"
                        variant="ghost"
                        aria-label={`下载核对 ${file.name} ${label.full}`}
                        title="下载核对"
                        onClick={() =>
                          void downloadFile(file.path).catch((cause: Error) =>
                            setError(cause.message),
                          )
                        }
                      >
                        <Download />
                      </Button>
                    </li>
                  );
                })}
              </ul>
              {selected.length >= 100 && (
                <p role="status">每次最多可选 100 个文件。</p>
              )}
            </>
          )}
          {(error || files.error) && (
            <Alert variant="destructive">
              <AlertDescription>
                {error || files.error?.message}
              </AlertDescription>
              {files.error && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void files.refetch()}
                >
                  重新加载附件
                </Button>
              )}
            </Alert>
          )}
        </section>
      </PopoverContent>
    </Popover>
  );
}
