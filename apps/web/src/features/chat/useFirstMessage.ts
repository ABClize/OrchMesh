import { useState, type SetStateAction } from "react";
import { create } from "zustand";
import { getToken, watchSession } from "@/lib/session";
import type { Attachment } from "@/features/platform/TaskUploads";
import { createDraftSender } from "./commands";
import { draftKey } from "./localDrafts";

// Keep upload receipts together with the sender that owns their conversation.
// Both belong to this login and tab only, never to localStorage.
type Sender = ReturnType<typeof createDraftSender>;
type FirstMessage = {
  files: Attachment[];
  sender?: Sender;
  pending?: Promise<string>;
  modelId?: string;
  reasoning: string;
};
const empty: FirstMessage = { files: [], reasoning: "default" };
const useDrafts = create<Record<string, FirstMessage>>(() => ({}));
watchSession(() => useDrafts.setState({}, true));

export function useFirstMessage(
  ownerId: string,
  scope: string,
  ...target: Parameters<typeof createDraftSender>
) {
  const key = draftKey(ownerId, scope);
  const [session] = useState(getToken);
  const current = useDrafts((all) => all[key] ?? empty);
  function update(change: (previous: FirstMessage) => FirstMessage) {
    if (getToken() !== session) return;
    useDrafts.setState((all) => ({ [key]: change(all[key] ?? empty) }));
  }
  function setFiles(change: SetStateAction<Attachment[]>) {
    update((previous) => ({
      ...previous,
      files: typeof change === "function" ? change(previous.files) : change,
    }));
  }
  const sender = current.sender ?? createDraftSender(...target);
  const send: Sender = async (...args) => {
    if (getToken() !== session) throw new Error("登录状态已改变，请重新登录。");
    const pending = sender(...args);
    update((previous) => ({ ...previous, sender, pending }));
    try {
      const conversation = await pending;
      update(() => empty);
      return conversation;
    } catch (error) {
      update((previous) => ({ ...previous, pending: undefined }));
      throw error;
    }
  };
  return {
    draftFiles: [current.files, setFiles] as const,
    // Inputs are immutable in the original conversation. Start the next
    // submission with a new sender, without changing the text or preferences.
    resetAttachments: () =>
      update(({ modelId, reasoning }) => ({ modelId, reasoning, files: [] })),
    send,
    pending: current.pending,
    modelId: current.modelId,
    reasoning: current.reasoning,
    setModelId: (modelId: string) => update((draft) => ({ ...draft, modelId })),
    setReasoning: (reasoning: string) =>
      update((draft) => ({ ...draft, reasoning })),
  };
}
