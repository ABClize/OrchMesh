import { useEffect, useId, useMemo, useRef, useState } from "react";
import { CodeBlockCopyButton, type CustomRendererProps } from "streamdown";
import { DownloadIcon, MaximizeIcon, MinimizeIcon } from "lucide-react";

import { Button, buttonVariants } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { downloadDiagram, type DiagramFormat } from "./diagram-export";
import { renderPeleDiagram } from "./pele-diagram";

type RenderResult = {
  source: string;
  attempt: number;
  svg?: string;
  error?: string;
};

function DiagramImage({
  svg,
  idPrefix,
  fullscreen = false,
}: {
  svg: string;
  idPrefix: string;
  fullscreen?: boolean;
}) {
  // Reuse the rendered SVG in fullscreen, without duplicate document IDs or
  // another parser/render invocation. The string only contains Pele output.
  const markup = useMemo(
    () =>
      fullscreen ? svg.replaceAll(idPrefix, `${idPrefix}-fullscreen`) : svg,
    [svg, idPrefix, fullscreen],
  );
  return (
    <div
      className="mermaid-diagram-canvas"
      data-streamdown="mermaid"
      role="img"
      aria-label="Mermaid 图表"
      dangerouslySetInnerHTML={{ __html: markup }}
    />
  );
}

// A completed fence becomes ordinary responsive SVG. No pan/zoom component,
// wheel or pointer handlers, ResizeObserver, or transform animation is mounted.
export function MermaidDiagram({ code, isIncomplete }: CustomRendererProps) {
  const id = useId();
  const idPrefix = `diagram-${id.replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const container = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(
    () => typeof IntersectionObserver === "undefined",
  );
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<RenderResult>();
  const [exportError, setExportError] = useState("");

  useEffect(() => {
    if (visible || !container.current) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return;
        observer.disconnect();
        setVisible(true);
      },
      { rootMargin: "400px" },
    );
    observer.observe(container.current);
    return () => observer.disconnect();
  }, [visible]);

  useEffect(() => {
    if (!visible || isIncomplete) return;
    let active = true;
    void renderPeleDiagram(idPrefix, code).then(
      (svg) => {
        if (active) setResult({ source: code, attempt, svg });
      },
      (error: unknown) => {
        if (active) setResult({ source: code, attempt, error: String(error) });
      },
    );
    return () => {
      active = false;
    };
  }, [code, idPrefix, isIncomplete, visible, attempt]);

  const current = result?.source === code && result.attempt === attempt;
  const svg = current && !isIncomplete ? result.svg : undefined;
  const error = current && !isIncomplete ? result.error : undefined;
  const exportFile = (format: DiagramFormat) => {
    setExportError("");
    void downloadDiagram(
      code,
      container.current?.querySelector<SVGSVGElement>(
        '[data-streamdown="mermaid"] > svg',
      ) ?? null,
      format,
    ).catch((reason: unknown) => setExportError(String(reason)));
  };
  const actions = (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label="下载图表"
            title="下载图表"
          >
            <DownloadIcon />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuGroup>
            <DropdownMenuItem onSelect={() => exportFile("mmd")}>
              下载 Mermaid 源码
            </DropdownMenuItem>
            <DropdownMenuItem
              disabled={!svg}
              onSelect={() => exportFile("svg")}
            >
              下载 SVG
            </DropdownMenuItem>
            <DropdownMenuItem
              disabled={!svg}
              onSelect={() => exportFile("png")}
            >
              下载 PNG
            </DropdownMenuItem>
          </DropdownMenuGroup>
        </DropdownMenuContent>
      </DropdownMenu>
      <CodeBlockCopyButton
        code={code}
        className={buttonVariants({ variant: "ghost", size: "icon-sm" })}
      />
    </>
  );

  return (
    <Dialog>
      <div
        ref={container}
        className="mermaid-diagram"
        data-streamdown="mermaid-block"
      >
        <div className="mermaid-diagram-header">
          <div
            className="mermaid-diagram-actions"
            data-streamdown="mermaid-block-actions"
          >
            {actions}
            <DialogTrigger asChild>
              <Button
                variant="ghost"
                size="icon-sm"
                disabled={!svg}
                aria-label="全屏查看"
                title="全屏查看"
              >
                <MaximizeIcon />
              </Button>
            </DialogTrigger>
          </div>
        </div>
        {svg ? (
          <DiagramImage svg={svg} idPrefix={idPrefix} />
        ) : error ? (
          <div className="mermaid-diagram-error">
            <p role="alert">图表未能渲染，请检查 Mermaid 语法。</p>
            <details>
              <summary>查看源码与错误</summary>
              <pre>{code}</pre>
              <p>{error}</p>
            </details>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setAttempt((value) => value + 1)}
            >
              重试渲染
            </Button>
          </div>
        ) : (
          <div className="mermaid-diagram-pending" role="status">
            {isIncomplete ? "图表生成中…" : "图表加载中…"}
          </div>
        )}
        {exportError && <p role="alert">{exportError}</p>}
      </div>
      <DialogContent
        className="mermaid-diagram-fullscreen"
        showCloseButton={false}
        aria-describedby={undefined}
      >
        <DialogTitle className="sr-only">全屏查看</DialogTitle>
        <div className="mermaid-diagram-actions">
          {actions}
          <DialogClose asChild>
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="退出全屏"
              title="退出全屏"
            >
              <MinimizeIcon />
            </Button>
          </DialogClose>
        </div>
        <div className="mermaid-diagram-fullscreen-body">
          {svg && <DiagramImage svg={svg} idPrefix={idPrefix} fullscreen />}
          {exportError && <p role="alert">{exportError}</p>}
        </div>
      </DialogContent>
    </Dialog>
  );
}
