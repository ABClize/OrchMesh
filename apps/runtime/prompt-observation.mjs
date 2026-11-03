// Observe DSH model input without changing the request or loop ownership.
import { writeFileSync, renameSync } from "node:fs";
export function installPromptObservation(ctx, config) {
  ctx.on("llm/stream", async function* (options, next) {
    if (
      options.sessionId === (config.sessionId ?? config.task) &&
      !options.purpose
    ) {
      const snapshot = {
        captured_at: new Date().toISOString(),
        task_id: config.task,
        session_id: options.sessionId,
        model: options.model,
        boundary: "dsh-llm-stream",
        input: {
          system: options.system ?? null,
          messages: options.messages,
          tools: options.tools ?? [],
        },
      };
      // Serialize synchronously before continuing: preserve the observed array
      // and content order, without copying headers, credentials or provider config.
      // Provider adapters may normalize this input; it is not an HTTP body.
      // Observation failures must not break agent execution.
      try {
        const target = config.root + "/effective-prompt.json";
        writeFileSync(target + ".tmp", JSON.stringify(snapshot), {
          mode: 0o600,
        });
        renameSync(target + ".tmp", target);
      } catch {
        console.error("Prompt observation unavailable");
      }
    }
    yield* next();
  });
}
