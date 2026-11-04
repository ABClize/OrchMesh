import { create } from "zustand";

export type DetailsTab = "process" | "prompt" | "waterfall" | "relations";
export type DetailsChart = "waterfall" | "relations";
export type ChartScope = "request" | "conversation";
export type DetailsTarget = {
  conversationId: string;
  taskId?: string;
  toolCallId?: string;
  tab?: DetailsTab;
};

type DetailsState = {
  open: boolean;
  expanded: boolean;
  target: DetailsTarget | null;
  navigationVersion: number;
  opener: HTMLElement | null;
  show: (target: DetailsTarget) => void;
  close: () => void;
  setExpanded: (expanded: boolean) => void;
  reset: () => void;
};

export const useDetails = create<DetailsState>((set, get) => ({
  open: false,
  expanded: false,
  target: null,
  navigationVersion: 0,
  opener: null,
  show: (target) =>
    set((state) => ({
      open: true,
      expanded:
        state.target?.conversationId === target.conversationId
          ? state.expanded
          : false,
      target,
      opener:
        typeof document !== "undefined" &&
        document.activeElement instanceof HTMLElement
          ? document.activeElement
          : null,
      // Opening the same tool again is a new navigation action.
      navigationVersion: state.navigationVersion + 1,
    })),
  close: () => {
    const origin = get().opener;
    set({ open: false, expanded: false });
    if (origin?.isConnected) origin.focus({ preventScroll: true });
    else if (typeof document !== "undefined")
      document
        .querySelector<HTMLElement>("[data-details-trigger]")
        ?.focus({ preventScroll: true });
  },
  setExpanded: (expanded) => set({ expanded }),
  reset: () =>
    set({ open: false, expanded: false, target: null, opener: null }),
}));
