import { useEffect, useId } from "react";
import { create } from "zustand";
const editing = new Set<string>();
export const useLeaveConfirmation = create<{
  pending: (() => void) | null;
  setPending: (pending: (() => void) | null) => void;
}>((set) => ({ pending: null, setPending: (pending) => set({ pending }) }));
export function requestNavigation(action: () => void) {
  if (editing.size) useLeaveConfirmation.getState().setPending(action);
  else action();
}
export function useUnsavedChanges(dirty: boolean) {
  const id = useId();
  useEffect(() => {
    if (!dirty) return;
    editing.add(id);
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => {
      editing.delete(id);
      window.removeEventListener("beforeunload", warn);
    };
  }, [dirty, id]);
}
