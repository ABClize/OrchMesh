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
import { downloadFile } from "../workspace/files";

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
      platformRequest<
        { id: string; name: string; size: number; path: string }[]
      >(
        `/conversations/${id}/inputs${onSelect ? "?delegable=true" : ""}`,
        "GET",
        undefined,
        signal,
      ),
  });
  const counts = new Map<string, number>();
  for (const file of files.data ?? [])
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
        className="max-h-[var(--radix-popover-content-available-height)] w-80 max-w-[calc(100vw-2rem)] overflow-y-auto"
      >
        <section aria-label="任务附件" className="flex flex-col gap-2">
          <AddTaskFiles inMenu disabled={disabled} onSelect={onUpload} />
          {uploading && <p role="status">正在上传…</p>}
          {files.isLoading && <p role="status">正在读取文件…</p>}
          {!onSelect && !!files.data?.length && (
            <p className="text-sm text-muted-foreground [overflow-wrap:anywhere]">
              已上传的附件 {files.data.map((file) => file.name).join("、")}
            </p>
          )}
          {onSelect && !!(files.data?.length || selected.length) && (
            <>
              <div className="flex items-center justify-between gap-2 border-t pt-2">
                <h3 className="font-medium">本次可转交给协作者的文件</h3>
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
                仅勾选的文件可由主助手直接转交。本设置不限制主助手读取文件或在委派说明中引用内容。
              </p>
              <ul className="max-h-56 overflow-y-auto">
                {files.data?.map((file) => {
                  const checked = selected.includes(file.id);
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
                        <bdi className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                          {file.name}
                          {uploadedIds.has(file.id) && (
                            <small className="block text-muted-foreground">
                              刚上传
                            </small>
                          )}
                          {(counts.get(file.name) ?? 0) > 1 && (
                            <small className="block text-muted-foreground">
                              #{file.id.slice(-8)}
                            </small>
                          )}
                        </bdi>
                        <span className="text-xs text-muted-foreground">
                          {Math.ceil(file.size / 1024)} KB
                        </span>
                      </label>
                      <Button
                        type="button"
                        size="icon-sm"
                        variant="ghost"
                        aria-label={`下载核对 ${file.name}`}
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
