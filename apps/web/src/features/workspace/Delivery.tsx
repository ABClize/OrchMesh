import { useState } from "react";
import type { ToolCallMessagePartComponent } from "@assistant-ui/react";
import { Button } from "@/components/ui/button-clean";
import { deliveredFiles, deliveryEnvelope, downloadFile } from "./files";

export const Delivery: ToolCallMessagePartComponent = ({
  result,
  status,
  isError,
}) =>
  !isError && deliveryEnvelope(result)?.kind === "orchmesh.pending.v1" ? (
    <p role="status" className="rounded-xl border p-4 text-sm">
      文件已准备好，等待任务完成后发布。
    </p>
  ) : (
    <DeliveryFiles
      files={deliveredFiles(result)}
      running={status.type === "running"}
      isError={isError}
    />
  );

export function DeliveryFiles({
  files,
  running = false,
  isError = false,
  title = "交付文件",
}: {
  files: ReturnType<typeof deliveredFiles>;
  running?: boolean;
  isError?: boolean;
  title?: string;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <section aria-label={title} className="rounded-xl border p-4">
      <p className="font-medium">
        {isError ? "文件交付失败" : running ? "正在准备文件…" : title}
      </p>
      {files.map((file) => (
        <div key={file.path} className="flex items-center gap-3 py-2">
          <div className="min-w-0 flex-1 [overflow-wrap:anywhere]">
            <bdi>{file.name}</bdi>
            {file.size !== undefined && (
              <span className="ml-2 whitespace-nowrap text-xs text-muted-foreground">
                {Math.ceil(file.size / 1024)} KB
              </span>
            )}
            {file.description && (
              <p className="text-xs text-muted-foreground">
                {file.description}
              </p>
            )}
          </div>
          <Button
            aria-label={`下载 ${file.name}`}
            variant="secondary"
            size="sm"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              setError("");
              try {
                await downloadFile(file.path);
              } catch (e) {
                setError((e as Error).message);
              } finally {
                setBusy(false);
              }
            }}
          >
            下载
          </Button>
        </div>
      ))}
      {(error || (isError && !files.length)) && (
        <p role="alert">
          {error || "文件未交付，请让助手检查路径与文件大小。"}
        </p>
      )}
    </section>
  );
}
