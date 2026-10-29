// Drafts stay on this browser and are isolated by account and conversation.
export function draftKey(ownerId: string, conversation: string) {
  return `orchmesh:draft:${ownerId}:${conversation}`;
}

export function readLocal(key: string): string {
  try {
    return localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

const changed = "orchmesh:local-draft-changed";

export function subscribeLocal(
  key: string,
  source: symbol,
  update: () => void,
) {
  const local = (event: Event) => {
    const detail = (event as CustomEvent<{ key: string; source?: symbol }>)
      .detail;
    if (detail.key === key && detail.source !== source) update();
  };
  const external = (event: StorageEvent) => {
    if (event.key === key || event.key === null) update();
  };
  window.addEventListener(changed, local);
  window.addEventListener("storage", external);
  return () => {
    window.removeEventListener(changed, local);
    window.removeEventListener("storage", external);
  };
}

export function writeLocal(
  key: string,
  value: string,
  source?: symbol,
): boolean {
  try {
    if (value) localStorage.setItem(key, value);
    else localStorage.removeItem(key);
    window.dispatchEvent(new CustomEvent(changed, { detail: { key, source } }));
    return true;
  } catch {
    return false;
  }
}
