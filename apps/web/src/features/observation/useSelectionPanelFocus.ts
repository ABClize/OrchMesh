import { useEffect, useRef } from "react";

/** Chart selections reveal their inline panel and return focus to the opener. */
export function useSelectionPanelFocus(identity: string) {
  const element = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  useEffect(() => {
    const active = document.activeElement;
    // StrictMode may replay this after the panel has already received focus.
    if (active instanceof HTMLElement && !element.current?.contains(active))
      opener.current = active;
    element.current?.scrollIntoView?.({ block: "nearest" });
    element.current?.focus({ preventScroll: true });
  }, [identity]);
  return {
    element,
    restoreFocus: () => {
      if (opener.current?.isConnected)
        opener.current.focus({ preventScroll: true });
    },
  };
}
