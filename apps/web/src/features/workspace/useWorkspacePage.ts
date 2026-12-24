import { useEffect, useRef, useState } from "react";
import { adminSection, type AdminSection } from "@/features/admin/AdminPanel";
import { requestNavigation } from "@/lib/unsavedChanges";

const pages = [
  "chat",
  "agents",
  "context",
  "settings",
  "admin",
  "skills",
  "mcp",
] as const;
type Page = (typeof pages)[number];
export type Destination = Page | "settings/archived" | `admin/${AdminSection}`;

function readDestination(): Destination {
  if (!location.hash.startsWith("#/")) return "chat";
  const path = location.hash.slice(2);
  if (path.startsWith("admin/")) return `admin/${adminSection(path)}`;
  if (path === "settings/archived") return path;
  return pages.find((page) => page === path) ?? "chat";
}

function pageOf(destination: Destination): Page {
  return destination.split("/")[0] as Page;
}

function url(destination: Destination) {
  return (
    location.pathname +
    location.search +
    (destination === "chat" ? "" : "#/" + destination)
  );
}

export function useWorkspacePage(
  isAdmin: boolean | undefined,
  onChange: () => void,
) {
  const [destination, setDestination] = useState(readDestination);
  const denied = isAdmin === false && pageOf(destination) === "admin";
  const page = denied ? "chat" : pageOf(destination);
  useEffect(() => {
    if (denied) {
      history.replaceState(history.state, "", url("chat"));
      setDestination("chat");
    }
  }, [denied]);
  const current = useRef<number>(history.state?.index ?? 0);
  useEffect(() => {
    if (history.state?.index == null)
      history.replaceState({ index: current.current, back: 0 }, "");
    let approved: number | null = null;
    let restoring = false;
    function pop() {
      if (history.state?.index == null)
        history.replaceState({ index: current.current + 1, back: 1 }, "");
      const index: number = history.state.index;
      const delta = index - current.current;
      if (!delta) {
        restoring = false;
        if (approved !== null) history.go(approved - index);
        return;
      }

      function accept() {
        current.current = index;
        setDestination(readDestination());
        onChange();
      }

      if (approved === index) {
        approved = null;
        accept();
        return;
      }

      // popstate fires after the URL changes. While a leave dialog is open,
      // undo that move, preserving the browser's forward and back entries.
      let deferred = false;
      requestNavigation(() => {
        if (!deferred) return accept();
        approved = index;
        if (!restoring) history.go(delta);
      });
      if (current.current !== index) {
        deferred = restoring = true;
        history.go(-delta);
      }
    }
    window.addEventListener("popstate", pop);
    return () => window.removeEventListener("popstate", pop);
  }, [onChange]);

  function activatePage(next: Destination) {
    if (next !== readDestination()) {
      // The header skips tabs within a page. Browser Back still visits each tab.
      const back =
        pageOf(next) === page
          ? history.state?.back
            ? history.state.back + 1
            : 0
          : 1;
      history.pushState({ index: ++current.current, back }, "", url(next));
      setDestination(next);
    }
    onChange();
  }
  function backPage() {
    if (history.state?.back) history.go(-history.state.back);
    else requestNavigation(() => activatePage("chat"));
  }

  return { page, destination, activatePage, backPage };
}
