import { useState, type Dispatch, type SetStateAction } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { platformRequest } from "@/lib/platform";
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
}: {
  id?: string;
  disabled: boolean;
  onRemove?: () => void;
  draftFiles?: readonly [Attachment[], Dispatch<SetStateAction<Attachment[]>>];
}) {
  const query = useQueryClient();
  const [session] = useState(getToken);
  const localFiles = useState<Attachment[]>([]);
  const [files, setFiles] = draftFiles ?? localFiles;

  function select(selection: File[]) {
    const added = selection.map<Attachment>((file) => ({
      key: crypto.randomUUID(),
      file,
      status: file.size > 20 * 1024 * 1024 ? "oversized" : "pending",
    }));
    setFiles((current) => [...current, ...added]);
    if (id) void uploadPending(id, added);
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
  const header = files.length > 0 && (
    <ul
      aria-label="本次附件"
      aria-live="polite"
      className="max-h-32 overflow-y-auto px-2 text-sm"
    >
      {files.map((item) => {
        const { key, file, status, error } = item;
        return (
          <li key={key} className="flex flex-wrap items-center gap-x-2">
            <bdi className="min-w-0 truncate" title={file.name}>
              {file.name}
            </bdi>
            <span
              className={
                error || status === "oversized"
                  ? "text-xs text-destructive"
                  : "text-xs text-muted-foreground"
              }
            >
              {labels[status]}
            </span>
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
