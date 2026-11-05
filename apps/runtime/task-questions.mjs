// Platform policy over the pinned official DSH question service and tool.
import { UserQuestionService } from "@deepseek-ai/dsh-user-questions";
import * as Ask from "@deepseek-ai/dsh-tool-ask-user";

export const QUESTION_TIMEOUT_SECONDS = 300;

export function questionTimeoutNotice(seconds = QUESTION_TIMEOUT_SECONDS) {
  return `The user has not answered within ${seconds} seconds. This timeout is not approval or an answer. Do not call ask_user_question again in this request. Briefly tell the user they can reply with a normal chat message when ready, then end this turn and wait. Do not poll, sleep, or keep execution resources alive while waiting.`;
}

export async function mountTaskQuestions(
  ctx,
  request,
  { timeoutSeconds = QUESTION_TIMEOUT_SECONDS } = {},
) {
  await ctx.plugin(UserQuestionService);
  await ctx.plugin(Ask, { mode: "timed", timeout: timeoutSeconds });
  const official = ctx.tools.get("ask_user_question");
  const registrations = new WeakMap();
  const expired = new WeakSet();
  const timedOut = new WeakSet();
  function expire(agent) {
    if (expired.has(agent)) return;
    expired.add(agent);
    registrations.get(agent.ctx)?.();
    // The global official definition is inherited after the scoped wrapper is removed.
    agent.ctx.tools.restrict({ deny: ["ask_user_question"] });
  }
  // Post-execute policies may still resolve the definition to render its value.
  // Remove it only after the timeout result has been fully finalized.
  ctx.on("tools/result", (exec) => {
    if (exec.name === "ask_user_question" && timedOut.delete(exec.agent))
      expire(exec.agent);
  });
  ctx.on(
    "user-questions/request",
    (question) =>
      request(
        "user_question",
        {
          questions: question.questions,
          deadline: Date.now() + timeoutSeconds * 1000,
        },
        question.wait.callId,
        question.signal,
      ),
    { global: true },
  );
  return {
    expire,
    install(scope) {
      const parameters = structuredClone(official.parameters);
      parameters.properties.timeout.description = `Platform wait is fixed at ${timeoutSeconds} seconds, including when timeout is -1. Omit this parameter.`;
      const dispose = scope.tools.register({
        ...official,
        parameters,
        description: `${official.description} The platform ends this request's question wait after ${timeoutSeconds} seconds without an answer; then wait for an ordinary chat message, without asking again.`,
        async execute(args, exec) {
          // Per-call -1 and oversized model arguments cannot disable the platform limit.
          const value = await official.execute(
            { ...args, timeout: timeoutSeconds },
            exec,
          );
          if (value.pending === true) {
            timedOut.add(exec.agent);
            return { ...value, message: questionTimeoutNotice(timeoutSeconds) };
          }
          return value;
        },
      });
      registrations.set(scope, dispose);
    },
  };
}

export function questionWait(
  events,
  questions,
  timeoutSeconds,
  now = Date.now(),
) {
  if (!timeoutSeconds || !questions.length) return { expired: false };
  const active = new Set(questions.map((q) => q.callId));
  let deadline = Infinity;
  let pending = false;
  for (const event of events) {
    if (event.type === "tool/call" && active.has(event.data.callId))
      deadline = Math.min(deadline, event.time + timeoutSeconds * 1000);
    const content =
      event.type === "tool/result" && active.has(event.data.message.toolCallId)
        ? event.data.message.content
        : event.type === "tool/ptc-dispatch" && active.has(event.data.subCallId)
          ? event.data.content
          : [];
    for (const part of content) {
      if (part.type !== "text") continue;
      try {
        pending ||= JSON.parse(part.text).pending === true;
      } catch {
        /* Non-JSON results are not timeouts. */
      }
    }
  }
  return {
    expired: pending || deadline <= now,
    pending,
    ...(Number.isFinite(deadline) ? { deadline } : {}),
  };
}
