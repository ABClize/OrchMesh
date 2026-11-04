import { useEffect, useRef, useSyncExternalStore, type ReactNode } from "react";
import { usePanelRef } from "react-resizable-panels";
import {
  ResizablePanelGroup,
  ResizablePanel,
  ResizableHandle,
} from "@/components/ui/resizable";
import {
  Sheet,
  SheetContent,
  SheetTitle,
  SheetDescription,
} from "@/components/ui/sheet";
import { ConversationDetails } from "@/features/observation/ConversationDetails";
import { useDetails } from "@/features/observation/detailsStore";
import { ConversationGraphProvider } from "@/features/observation/ConversationGraph";
import { ConversationDetailsProvider } from "@/features/observation/ConversationDetailsContext";

const query = "(min-width: 768px)";
function subscribe(listener: () => void) {
  const media = window.matchMedia(query);
  media.addEventListener("change", listener);
  return () => media.removeEventListener("change", listener);
}
export function Workbench({
  children,
  conversationId,
  active = true,
  readOnly = false,
}: {
  children: ReactNode;
  conversationId?: string | null;
  active?: boolean;
  readOnly?: boolean;
}) {
  const desktop = useSyncExternalStore(
    subscribe,
    () => window.matchMedia(query).matches,
    () => true,
  );
  const state = useDetails();
  const open =
    active &&
    state.open &&
    !!conversationId &&
    state.target?.conversationId === conversationId;
  const panel = usePanelRef();
  const previousLayout = useRef({
    open: false,
    desktop,
    expanded: state.expanded,
  });
  useEffect(() => {
    const previous = previousLayout.current;
    previousLayout.current = { open, desktop, expanded: state.expanded };
    // Mounting panels use defaultSize; imperative constraints become available
    // only after the panel is registered with its group.
    if (
      desktop &&
      open &&
      previous.open &&
      previous.desktop &&
      previous.expanded !== state.expanded
    )
      panel.current?.resize(state.expanded ? "70%" : 420);
  }, [desktop, open, state.expanded, panel]);
  useEffect(() => () => useDetails.getState().reset(), []);
  const details = open ? (
    <ConversationDetails
      key={conversationId}
      conversationId={conversationId!}
      readOnly={readOnly}
    />
  ) : null;
  return (
    <ConversationGraphProvider conversationId={conversationId} active={active}>
      <ConversationDetailsProvider
        conversationId={conversationId ?? ""}
        enabled={open}
      >
        <div className="workbench min-w-0 flex-1">
          <ResizablePanelGroup orientation="horizontal">
            <ResizablePanel id="chat" minSize="20%">
              {children}
            </ResizablePanel>
            {desktop && open && (
              <>
                <ResizableHandle withHandle aria-label="调整聊天与详情宽度" />
                <ResizablePanel
                  id="details"
                  panelRef={panel}
                  minSize="340px"
                  maxSize="75%"
                  defaultSize={state.expanded ? "70%" : 420}
                  groupResizeBehavior={
                    state.expanded
                      ? "preserve-relative-size"
                      : "preserve-pixel-size"
                  }
                >
                  {details}
                </ResizablePanel>
              </>
            )}
          </ResizablePanelGroup>
          {!desktop && (
            <Sheet
              open={open}
              onOpenChange={(value) => {
                if (!value) useDetails.getState().close();
              }}
            >
              <SheetContent
                showCloseButton={false}
                className="gap-0 p-0 data-[side=right]:w-full"
              >
                <SheetTitle className="sr-only">详情</SheetTitle>
                <SheetDescription className="sr-only">
                  查看当前请求的执行过程、提示词、甘特图与协作关系
                </SheetDescription>
                {details}
              </SheetContent>
            </Sheet>
          )}
        </div>
      </ConversationDetailsProvider>
    </ConversationGraphProvider>
  );
}
