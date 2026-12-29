import { useState, type Dispatch, type SetStateAction } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { platformRequest } from "@/lib/platform";
import type { SelectedFile } from "./TaskInputs";
import { getToken } from "@/lib/session";

export type Attachment = {
  key: string;
  file: File;
  id?: string;
  error?: string;
  status: keyof typeof labels;
};

const labels = {
  pending: "待上传",
  uploading: "正在上传…",
  uploaded: "已上传",
  failed: "上传失败",
  unconfirmed: "上传结果未知",
  oversized: "超过 20 MiB，请移除",
};

function attachment(file: File): Attachment {
  return {
    key: crypto.randomUUID(),
    file,
    status: file.size > 20 * 1024 * 1024 ? "oversized" : "pending",
  };
}

function responseUncertain(error: unknown) {
  if (error instanceof Error && "status" in error)
    return Number(error.status) >= 500;
  return (
    error instanceof TypeError ||
    error instanceof SyntaxError ||
    error instanceof DOMException
  );
}

function uploadError(error: unknown) {
  if (error instanceof Error) {
    if ("status" in error && error.status === 409)
      return "请等待当前任务结束后再上传。";
    if (/[\u4e00-\u9fff]/.test(error.message)) return error.message;
  }
  return "请检查网络和文件后重试。";
}

export function useTaskUploads({
  id,
  disabled,
  onRemove,
  draftFiles,
  transfers = [],
  onCancelTransfer,
}: {
  id?: string;
  disabled: boolean;
  onRemove?: () => void;
  transfers?: SelectedFile[];
  onCancelTransfer?: (id: string) => void;
  draftFiles?: readonly [Attachment[], Dispatch<SetStateAction<Attachment[]>>];
}) {
  const query = useQueryClient();
  const [session] = useState(getToken);
  const localFiles = useState<Attachment[]>([]);
  const [files, setFiles] = draftFiles ?? localFiles;

  function select(selection: File[], replaceKey?: string) {
    if (!selection.length) return;
    const added = selection.map(attachment);
    setFiles((current) =>
      replaceKey
        ? current.map((item) => (item.key === replaceKey ? added[0] : item))
        : [...current, ...added],
    );
    // Follow-up uploads are immutable. Leave empty files local until confirmed.
    if (id)
      void uploadPending(
        id,
        added.filter((item) => item.file.size > 0),
      );
  }

  function update(next: Attachment) {
    setFiles((current) =>
      current.map((item) => (item.key === next.key ? next : item)),
    );
  }

  async function uploadPending(conversation: string, selection = files) {
    for (const { key, file, status } of selection) {
      if (status === "uploaded" || status === "oversized") continue;
      if (getToken() !== session) {
        if (id) return;
        throw new Error("登录状态已改变，请重新登录。");
      }
      update({ key, file, status: "uploading" });
      const data = new FormData();
      data.append("file", file);
      try {
        const uploaded = await platformRequest<{ id: string }>(
          `/conversations/${conversation}/inputs`,
          "POST",
          data,
        );
        update({ key, file, status: "uploaded", id: uploaded.id });
        if (id && getToken() === session)
          void query.invalidateQueries({ queryKey: ["inputs", id] });
      } catch (error) {
        // A lost response can leave a real, immutable input in this conversation.
        if (!id && (status === "unconfirmed" || responseUncertain(error))) {
          const message =
            "未确认文件是否上传成功。直接重发可能重复上传，建议换新对话重选附件。";
          update({ key, file, status: "unconfirmed", error: message });
          throw new Error("消息未发送，请核对附件。", { cause: error });
        }
        update({ key, file, status: "failed", error: uploadError(error) });
        if (!id)
          throw new Error("消息未发送，请重新发送或移除上传失败的附件。", {
            cause: error,
          });
      }
    }
  }

  const uploading = files.some((item) => item.status === "uploading");
  const header = (files.length > 0 || transfers.length > 0) && (
    <ul
      aria-label="本次附件"
      aria-live="polite"
      className="composer-selection flex max-h-32 flex-wrap gap-2 overflow-y-auto px-1 text-sm"
    >
      {transfers.map(({ id, name, label }) => (
        <li
          key={id}
          className="flex min-w-0 max-w-full items-center gap-2 rounded-lg border bg-sidebar ps-2 pe-1 py-1"
        >
          <span className="shrink-0 text-xs text-primary">本轮可转交</span>
          <span className="min-w-0 [overflow-wrap:anywhere]">
            <bdi>{name}</bdi>
            <span className="ms-2 text-xs text-muted-foreground">{label}</span>
          </span>
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            disabled={disabled || uploading}
            aria-label={`取消转交 ${name} ${label}`}
            title="取消本轮转交授权"
            onClick={() => onCancelTransfer?.(id)}
          >
            <X />
          </Button>
        </li>
      ))}
      {files.map((item) => {
        if (item.id && transfers.some((file) => file.id === item.id))
          return null;
        const { key, file, status, error } = item;
        const empty = file.size === 0 && status === "pending";
        return (
          <li
            key={key}
            className="flex min-w-0 max-w-full flex-wrap items-center gap-x-2 rounded-lg border bg-sidebar px-2 py-1"
          >
            <bdi className="min-w-0 max-w-full truncate" title={file.name}>
              {file.name}
            </bdi>
            {empty ? (
              <>
                <span className="text-xs text-warning">
                  0 字节，可能选错了文件
                </span>
                <span className="inline-flex items-center gap-1">
                  <label className="cursor-pointer rounded px-1 py-1 text-xs text-primary hover:underline focus-within:ring-2 focus-within:ring-ring has-disabled:pointer-events-none has-disabled:opacity-50">
                    更换
                    <input
                      type="file"
                      className="sr-only"
                      aria-label={`更换 ${file.name}`}
                      disabled={disabled || uploading}
                      onChange={(event) => {
                        const replacement = event.target.files?.[0];
                        if (replacement) select([replacement], key);
                      }}
                    />
                  </label>
                  {id && (
                    <Button
                      type="button"
                      size="xs"
                      variant="link"
                      disabled={disabled || uploading}
                      aria-label={`继续上传 ${file.name}`}
                      onClick={() => void uploadPending(id, [item])}
                    >
                      继续上传
                    </Button>
                  )}
                </span>
              </>
            ) : (
              <span
                className={
                  error || status === "oversized"
                    ? "text-xs text-destructive"
                    : "text-xs text-muted-foreground"
                }
              >
                {labels[status]}
                {file.size === 0 && " · 0 字节"}
              </span>
            )}
            {id && status === "failed" && (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                disabled={disabled || uploading}
                aria-label={`重试上传 ${file.name}`}
                onClick={() => void uploadPending(id, [item])}
              >
                重试
              </Button>
            )}
            {(status === "pending" ||
              status === "oversized" ||
              status === "failed") && (
              <Button
                type="button"
                size="icon-sm"
                variant="ghost"
                disabled={disabled || uploading}
                aria-label={`移除 ${file.name}`}
                onClick={() => {
                  setFiles((current) =>
                    current.filter((item) => item.key !== key),
                  );
                  if (status === "failed") onRemove?.();
                }}
              >
                <X />
              </Button>
            )}
            {error && (
              <span className="w-full text-xs text-destructive [overflow-wrap:anywhere]">
                {error}
              </span>
            )}
          </li>
        );
      })}
    </ul>
  );
  const blocked = files.some(
    (item) => item.status === "oversized" || (id && item.status !== "uploaded"),
  );
  const uploadedIds = new Set(files.flatMap((item) => item.id ?? []));
  return {
    select,
    uploadPending,
    header,
    blocked,
    uploading,
    uploadedIds,
    hasStoredInputs: files.some(
      (item) => item.status === "uploaded" || item.status === "unconfirmed",
    ),
    clear: () => setFiles([]),
  };
}
