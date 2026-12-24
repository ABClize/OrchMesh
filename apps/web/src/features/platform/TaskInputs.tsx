import {
  Popover,
  PopoverTrigger,
  PopoverContent,
} from "@/components/ui/popover";
import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Download, Paperclip, Plus } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { platformRequest } from "@/lib/platform";
import type { components } from "@/lib/api-schema";
import { downloadFile } from "../workspace/files";

type ConversationFile = components["schemas"]["ConversationFile"];
const sources = { delivery: "助手交付", upload: "我上传的" };

function fileLabel(file: ConversationFile, fresh: boolean, duplicate: boolean) {
  const source = fresh ? "刚上传" : sources[file.source];
  const time =
    file.created_at && new Date(file.created_at).toLocaleString("zh-CN");
  return [source, time, duplicate && `#${file.id.slice(-8)}`]
    .filter(Boolean)
    .join(" · ");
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
  selected: string[];
  onSelect?: (ids: string[]) => void;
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
          <AddTaskFiles inMenu disabled={disabled} onSelect={onUpload} />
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
                  const checked = selected.includes(file.id);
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
                                ? [...selected, file.id]
                                : selected.filter((item) => item !== file.id),
                            )
                          }
                        />
                        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                          <bdi>{file.name}</bdi>
                          <small className="block text-xs text-muted-foreground">
                            {label} · {Math.ceil(file.size / 1024)} KB
                          </small>
                        </span>
                      </label>
                      <Button
                        type="button"
                        size="icon-sm"
                        variant="ghost"
                        aria-label={`下载核对 ${file.name} ${label}`}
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
