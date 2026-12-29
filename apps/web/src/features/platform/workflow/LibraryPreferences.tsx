import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";

type Pins = {
  favorites: string[];
  recent: string[];
};

const Preferences = createContext<
  | (Pins & {
      toggle: (token: string) => void;
      remember: (token: string) => void;
    })
  | undefined
>(undefined);

export function useLibraryPreferences() {
  return useContext(Preferences);
}

function read(key: string): Pins {
  const ids = (value: unknown): string[] =>
    Array.isArray(value)
      ? Array.from(new Set(value.filter((s) => typeof s === "string")))
      : [];
  try {
    const stored = JSON.parse(localStorage.getItem(key) ?? "{}");
    return {
      favorites: ids(stored?.favorites),
      recent: ids(stored?.recent).slice(0, 12),
    };
  } catch {
    return { favorites: [], recent: [] };
  }
}

// An account change must remount local state before any persistence effects run.
// Only store identifiers, then resolve availability from the live catalog.
export function LibraryPreferences({
  ownerId,
  children,
}: {
  ownerId: string;
  children: ReactNode;
}) {
  return (
    <Account key={ownerId} storageKey={"orchmesh:workflow-library:" + ownerId}>
      {children}
    </Account>
  );
}
function Account({
  storageKey,
  children,
}: {
  storageKey: string;
  children: ReactNode;
}) {
  const [pins, set] = useState(() => read(storageKey));
  useEffect(() => {
    try {
      localStorage.setItem(storageKey, JSON.stringify(pins));
    } catch {
      /* Private browsing can block storage. Pins still work until the editor closes. */
    }
  }, [storageKey, pins]);
  const toggle = (token: string) =>
    set((p) => ({
      ...p,
      favorites: p.favorites.includes(token)
        ? p.favorites.filter((f) => f !== token)
        : [token, ...p.favorites],
    }));
  const remember = (token: string) =>
    set((p) => ({
      ...p,
      recent: [token, ...p.recent.filter((t) => t !== token)].slice(0, 12),
    }));
  return (
    <Preferences.Provider value={{ ...pins, toggle, remember }}>
      {children}
    </Preferences.Provider>
  );
}
