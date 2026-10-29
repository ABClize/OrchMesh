import { useEffect, useState } from "react";
import { readLocal, writeLocal } from "../chat/localDrafts";

type Selection = {
  ownerId: string | null;
  id: string | null;
  restoring: boolean;
};

function selectionKey(ownerId: string) {
  return `orchmesh:conversation:${ownerId}`;
}

function initialSelection(ownerId: string | null): Selection {
  return {
    ownerId,
    id: ownerId ? readLocal(selectionKey(ownerId)) || null : null,
    restoring: !!ownerId,
  };
}

export function useConversationSelection(
  ownerId: string | null,
  conversations: readonly { id: string }[] | undefined,
) {
  const [selection, setSelection] = useState(() => initialSelection(ownerId));
  // Never render another account's selected conversation, even for one frame.
  if (selection.ownerId !== ownerId) setSelection(initialSelection(ownerId));
  useEffect(() => {
    if (selection.ownerId !== ownerId || !selection.restoring || !conversations)
      return;
    const id = conversations.some((row) => row.id === selection.id)
      ? selection.id
      : null;
    setSelection({ ownerId, id, restoring: false });
    if (ownerId) writeLocal(selectionKey(ownerId), id ?? "");
  }, [ownerId, conversations, selection]);

  function setId(id: string | null) {
    setSelection({ ownerId, id, restoring: false });
    if (ownerId) writeLocal(selectionKey(ownerId), id ?? "");
  }
  return {
    id:
      selection.ownerId === ownerId && !selection.restoring
        ? selection.id
        : null,
    restoring: selection.ownerId !== ownerId || selection.restoring,
    setId,
  };
}
