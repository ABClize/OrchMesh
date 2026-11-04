const PALETTE_SIZE = 8;

/** Keep visible identities stable and fill unused slots before repeating a color. */
export function assignIdentityColors(
  previous: ReadonlyMap<string, number>,
  ids: string[],
) {
  const next = new Map(previous);
  const used = new Set<number>();
  const pending: string[] = [];
  for (const id of [...new Set(ids)].sort()) {
    const old = previous.get(id);
    if (old !== undefined && !used.has(old)) used.add(old);
    else pending.push(id);
  }
  for (const id of pending) {
    const free = Array.from(
      { length: PALETTE_SIZE },
      (_, index) => index + 1,
    ).find((slot) => !used.has(slot));
    const slot = free ?? ((used.size + pending.indexOf(id)) % PALETTE_SIZE) + 1;
    next.set(id, slot);
    used.add(slot);
  }
  return next;
}
