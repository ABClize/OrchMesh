import {
  assistantStreamFirstTokenTime,
  lastAssistantStreamChunk,
} from "@deepseek-ai/dsh-llm";

/** Read derived timing through the SDK; never publish the raw provider stream. */
export function modelObservation(event) {
  if (
    !["assistant/message", "assistant/attempt"].includes(event.type) ||
    !Array.isArray(event.data.stream)
  )
    return event;
  const first = assistantStreamFirstTokenTime(event.data.stream);
  const finishReason = lastAssistantStreamChunk(event.data.stream, "finish")
    ?.reason.kind;
  return {
    ...event,
    data: {
      ...event.data,
      timing: {
        firstTokenTime: Number.isFinite(first) ? first : null,
        ...(finishReason ? { finishReason } : {}),
      },
    },
  };
}
