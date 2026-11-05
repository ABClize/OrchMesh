import { useEffect, useRef, useState, type ReactNode } from "react";
import { Maximize, Minus, Plus } from "lucide-react";
import { Button } from "@/components/ui/button-clean";

/** A camera for large diagrams; scaling never changes their layout or identities. */
export function DiagramViewport({
  width,
  height,
  children,
}: {
  width: number;
  height: number;
  children: ReactNode;
}) {
  const viewport = useRef<HTMLDivElement>(null);
  const [bounds, setBounds] = useState({ width: 0, height: 0 });
  const [manualScale, setManualScale] = useState<number | null>(null);
  useEffect(() => {
    const element = viewport.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => {
      setBounds({
        width: entry.contentRect.width,
        height: entry.contentRect.height,
      });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const fitted =
    bounds.width && bounds.height
      ? Math.max(
          0.1,
          Math.min(
            1,
            (bounds.width - 32) / width,
            (bounds.height - 32) / height,
          ),
        )
      : 1;
  const scale = manualScale ?? fitted;
  const zoom = (factor: number) =>
    setManualScale(Math.max(0.1, Math.min(2, scale * factor)));
  return (
    <div className="diagram-viewport">
      <div
        className="diagram-viewport-controls"
        role="group"
        aria-label="关系图缩放"
      >
        <Button
          variant="ghost"
          size="sm"
          aria-label="缩小关系图"
          title="缩小"
          onClick={() => zoom(1 / 1.25)}
          disabled={scale <= 0.1}
        >
          <Minus size={14} />
        </Button>
        <Button
          variant="ghost"
          size="sm"
          aria-label="原始大小"
          title="原始大小"
          onClick={() => setManualScale(1)}
        >
          {Math.round(scale * 100)}%
        </Button>
        <Button
          variant="ghost"
          size="sm"
          aria-label="放大关系图"
          title="放大"
          onClick={() => zoom(1.25)}
          disabled={scale >= 2}
        >
          <Plus size={14} />
        </Button>
        <Button
          variant="ghost"
          size="sm"
          icon={<Maximize size={13} />}
          onClick={() => setManualScale(null)}
        >
          适合窗口
        </Button>
      </div>
      <div
        className="diagram-viewport-scroll"
        ref={viewport}
        tabIndex={0}
        aria-label="可滚动的关系图"
      >
        <div
          className="diagram-viewport-stage"
          style={{
            width: Math.max(bounds.width, width * scale + 32),
            height: Math.max(bounds.height, height * scale + 32),
          }}
        >
          <div
            className="diagram-viewport-scaled"
            style={{ width: width * scale, height: height * scale }}
          >
            <div
              className="diagram-viewport-content"
              style={{ width, height, transform: `scale(${scale})` }}
            >
              {children}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
