import { useMemo, useState } from "react";
import { MessageNotSentError, type ComposerRuntime } from "@assistant-ui/react";
import { draftKey, readLocal, subscribeLocal, writeLocal } from "./localDrafts";

type Composer = Pick<ComposerRuntime, "getState" | "setText" | "subscribe">;

// The official composer clears text before invoking onNew. Keep the submitted
// text in browser storage until admission succeeds. The composer restores
// the original text and quote together on MessageNotSentError.
export function createComposerDraft(key: string) {
  let composer: Composer | null = null;
  let pending: string | null = null;
  let currentText = readLocal(key);
  let lastStored = currentText;
  const source = Symbol(key);
  let onStorageError: (failed: boolean) => void = () => {};
  function save(text: string) {
    const saved = writeLocal(key, text, source);
    if (saved) lastStored = text;
    onStorageError(!saved);
  }
  return {
    attach(value: Composer, onError: (failed: boolean) => void) {
      composer = value;
      onStorageError = onError;
      value.setText(currentText);
      const unsubscribe = value.subscribe(() => {
        const text = value.getState().text;
        if (text === currentText) return;
        currentText = text;
        save(text || pending || "");
      });
      const unsubscribeStorage = subscribeLocal(key, source, () => {
        currentText = readLocal(key);
        value.setText(currentText);
      });
      return () => {
        unsubscribe();
        unsubscribeStorage();
        composer = null;
        onStorageError = () => {};
      };
    },
    async send<T>(text: string, action: () => Promise<T>): Promise<T> {
      pending = text;
      save(text);
      try {
        const result = await action();
        pending = null;
        // A remounted composer may already contain a newer draft. An old
        // response can settle only the text this instance last persisted.
        if (composer || readLocal(key) === lastStored) save(currentText);
        return result;
      } catch (error) {
        pending = null;
        throw new MessageNotSentError((error as Error).message);
      }
    },
  };
}

export function useComposerDraft(ownerId: string, conversation: string) {
  const draft = useMemo(
    () => createComposerDraft(draftKey(ownerId, conversation)),
    [ownerId, conversation],
  );
  const [storageError, setStorageError] = useState(false);
  return { draft, storageError, setStorageError };
}
