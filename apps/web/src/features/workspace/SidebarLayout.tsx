import { useSyncExternalStore, type ReactNode } from "react";
import {
  ResizablePanelGroup,
  ResizablePanel,
  ResizableHandle,
} from "@/components/ui/resizable";
import { useDetails } from "@/features/observation/detailsStore";

function subscribe(listener: () => void) {
  const queries = [
    window.matchMedia("(min-width: 768px)"),
    window.matchMedia("(min-width: 1280px)"),
  ];
  queries.forEach((query) => query.addEventListener("change", listener));
  return () =>
    queries.forEach((query) => query.removeEventListener("change", listener));
}
function getSize() {
  return window.matchMedia("(min-width: 1280px)").matches
    ? "wide"
    : window.matchMedia("(min-width: 768px)").matches
      ? "desktop"
      : "mobile";
}
export function SidebarLayout({
  sidebar,
  children,
  showConversations,
  hideSidebar = false,
}: {
  sidebar: ReactNode;
  children: ReactNode;
  showConversations: boolean;
  hideSidebar?: boolean;
}) {
  const size = useSyncExternalStore(subscribe, getSize, () => "wide");
  const open = useDetails((state) => state.open);
  const visible =
    !hideSidebar &&
    (size === "wide" ||
      (size === "desktop" ? !open || showConversations : showConversations));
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
            {<ResizableHandle withHandle aria-label="调整会话列表宽度" />}
          </>
        )}
        <ResizablePanel
          id="workbench"
          minSize="50%"
          className={size === "mobile" && showConversations ? "hidden" : ""}
        >
          {children}
        </ResizablePanel>
      </ResizablePanelGroup>
    </div>
  );
}
