import { useState, useSyncExternalStore, type ReactNode } from "react";
import {
  ResizablePanelGroup,
  ResizablePanel,
  ResizableHandle,
} from "@/components/ui/resizable";

function subscribe(listener: () => void) {
  const queries = [
    window.matchMedia("(min-width: 768px)"),
    window.matchMedia("(min-width: 1280px)"),
  ];
  queries.forEach((query) => query.addEventListener("change", listener));
  return () =>
    queries.forEach((query) => query.removeEventListener("change", listener));
}
type SidebarSize = "wide" | "desktop" | "mobile";
function getSize(): SidebarSize {
  return window.matchMedia("(min-width: 1280px)").matches
    ? "wide"
    : window.matchMedia("(min-width: 768px)").matches
      ? "desktop"
      : "mobile";
}
export function useSidebar(detailsOpen: boolean) {
  const size = useSyncExternalStore<SidebarSize>(
    subscribe,
    getSize,
    () => "wide",
  );
  const compact = size === "mobile" || (size === "desktop" && detailsOpen);
  const [collapsed, setCollapsed] = useState(false);
  const [opened, setOpened] = useState(false);
  return {
    size,
    visible: compact ? opened : !collapsed,
    toggle: () => (compact ? setOpened(!opened) : setCollapsed(!collapsed)),
    setOpened,
  };
}

export function SidebarLayout({
  sidebar,
  children,
  size,
  visible,
}: {
  sidebar: ReactNode;
  children: ReactNode;
  size: SidebarSize;
  visible: boolean;
}) {
  return (
    <div className="flex h-full min-w-0 flex-1">
      {size === "mobile" && visible && sidebar}
      <ResizablePanelGroup
        orientation="horizontal"
        className={size === "mobile" && visible ? "hidden" : ""}
      >
        {visible && size !== "mobile" && (
          <>
            {/* A fresh panel ID restores the pixel default after navigation remounts. */}
            <ResizablePanel
              defaultSize={256}
              minSize={224}
              maxSize={288}
              groupResizeBehavior="preserve-pixel-size"
            >
              {sidebar}
            </ResizablePanel>
            <ResizableHandle
              className="hover:bg-primary/50"
              aria-label="调整会话列表宽度"
            />
          </>
        )}
        <ResizablePanel
          id="workbench"
          minSize="50%"
          className={size === "mobile" && visible ? "hidden" : ""}
        >
          {children}
        </ResizablePanel>
      </ResizablePanelGroup>
    </div>
  );
}
