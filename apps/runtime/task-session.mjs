// Session owns conversation history; a Task owns only one contiguous log range.
import { createHash } from "node:crypto";
import { Context } from "@deepseek-ai/cordis";
import { freezeMessage, MessageId } from "@deepseek-ai/dsh-llm";
import { foldConsumedWork } from "@deepseek-ai/dsh-agent";
import { buildForkSeed, SessionSeq } from "@deepseek-ai/dsh-session";
import * as Jsonl from "@deepseek-ai/dsh-session-persistence-jsonl";
import { questionWait, questionTimeoutNotice } from "./task-questions.mjs";

export async function readRawSession(
  persistence,
  sessionId,
  offset = 0,
  length,
) {
  const handle = await persistence.open(sessionId, "read");
  try {
    return (await handle.read(offset, length)).events;
  } finally {
    await handle.close();
  }
}

export async function readSessionInfo(
  persistence,
  sessionId,
  { offset, length } = {},
) {
  if (!(await persistence.stat(sessionId)))
    return offset === undefined
      ? { available: false, count: 0, inheritedEventCount: 0 }
      : { available: false, events: [], inheritedEventCount: 0 };
  const handle = await persistence.open(sessionId, "read");
  try {
    const events = (await handle.read(offset ?? 0, length)).events;
    const metadata = {
      available: true,
      inheritedEventCount: handle.inheritedEventCount,
    };
    return offset === undefined
      ? { ...metadata, count: (events.at(-1)?.seq ?? -1) + 1 }
      : { ...metadata, events };
  } finally {
    await handle.close();
  }
}

async function forkSeed(fork) {
  if (!Number.isSafeInteger(fork.boundary) || fork.boundary < -1)
    throw new Error("Invalid native Session fork boundary");
  const reader = new Context();
  try {
    await reader
      .plugin(Jsonl, { root: fork.root, compression: "none" })
      .await();
    const events = await readRawSession(
      reader.sessionPersistence,
      fork.sessionId,
      0,
      fork.boundary + 1,
    );
    if (events.length !== fork.boundary + 1)
      throw new Error("Native Session fork boundary is unavailable");
    return fork.boundary < 0
      ? []
      : buildForkSeed(events, SessionSeq(fork.boundary));
  } finally {
    await reader.fiber.dispose();
  }
}

export async function openTaskAgent(ctx, config, { agentOptions, setup } = {}) {
  const sessionId = config.sessionId ?? config.task;
  let handle;
  if (await ctx.sessionPersistence.stat(sessionId)) {
    handle = await ctx.agents.resume({
      resumeSessionId: sessionId,
      agentOptions,
      setup,
    });
  } else {
    const fork = config.fork?.root ? config.fork : undefined;
    const inherited = fork && fork.boundary >= 0;
    handle = await ctx.agents.create({
      sessionId,
      agentOptions,
      setup,
      meta: {
        cwd: "/workspace",
        ...(config.version ? { agentPreset: config.version } : {}),
        ...(fork ? { parentSession: fork.sessionId } : {}),
        ...(inherited ? { isSeeded: true } : {}),
      },
      ...(fork ? { seed: await forkSeed(fork) } : {}),
      ...(inherited ? { inheritedEventCount: fork.boundary + 1 } : {}),
    });
  }
  // A new Task must not run a stopped predecessor's or fork parent's inbox.
  // A retry already has its persisted range and keeps its own pending work.
  if (config.startSeq == null) handle.agent.inbox.clear();
  if (!(await ctx.sessions.flush(handle.agent.session)))
    throw new Error("Missing durable Session writer");
  return handle;
}

function identifiedMessage(id, text, kind) {
  return freezeMessage({
    id: MessageId(id),
    role: "user",
    content: [{ type: "text", text }],
    source: { kind },
  });
}

function questionsOf(ctx, agent, events) {
  const calls = new Set();
  for (const event of events) {
    if (event.type === "tool/call" && event.data.name === "ask_user_question")
      calls.add(event.data.callId);
    if (
      event.type === "tool/ptc-dispatch" &&
      event.data.name === "ask_user_question"
    )
      calls.add(event.data.subCallId);
  }
  // Questions are a Session projection. An unanswered question from an older
  // stopped Task remains history and cannot become the current Task's wait.
  return (
    ctx.sessionProjections.stateOf(agent.session, "userQuestions")?.questions
      .active ?? []
  ).filter((question) => calls.has(question.callId));
}

function admitted(events, id) {
  return events.some(
    (event) => event.type === "user/message" && event.data.id === id,
  );
}

function queuedMessage(agent, events, inputId) {
  const ownIds = new Set([inputId]);
  for (const event of events)
    if (event.type === "agent/inbox/spliced")
      for (const message of event.data.inserted) ownIds.add(message.id);
  for (const [target, messages] of [
    ["next-turn", agent.inbox.nextTurn],
    ["next-step", agent.inbox.nextStep],
  ]) {
    const message = messages.find((item) => ownIds.has(item.id));
    if (message) return { target, message };
  }
}

function wakeQueued(agent, queued) {
  // DSH has no public wake-only method. Re-deliver the same identified value.
  // If this process exits between removal and send, the Task's durable input
  // and absence of user/message allow the next owner to reconcile it again.
  agent.inbox.remove(queued.message.id);
  agent.send(queued.message, queued.target, true);
}

function dependencyKey(tasks) {
  const ids = tasks.map((task) => task.id ?? task.task_id).sort();
  return createHash("sha256").update(JSON.stringify(ids)).digest("hex");
}

export function concludeExecutionRequest(exec, result) {
  if (result?.status !== "execution_requested") return;
  exec.concludeTurn();
}

function requestedExecution(content) {
  return content.some((part) => {
    if (part.type !== "text") return false;
    try {
      return JSON.parse(part.text)?.status === "execution_requested";
    } catch {
      return false;
    }
  });
}

function executionRequestedInTurn(events, turn) {
  const calls = new Map(
    events
      .filter((event) => event.type === "tool/call" && event.data.turn === turn)
      .map((event) => [event.data.callId, event.data.name]),
  );
  return events.some((event) => {
    if (event.type === "tool/result") {
      const { message } = event.data;
      return (
        event.data.turn === turn &&
        calls.get(message.toolCallId) === "request_execution" &&
        message.isError === false &&
        requestedExecution(message.content)
      );
    }
    // Native programmatic subcalls identify their Turn through the root call.
    return (
      event.type === "tool/ptc-dispatch" &&
      calls.has(event.data.rootCallId) &&
      event.data.name === "request_execution" &&
      event.data.isError === false &&
      requestedExecution(event.data.content)
    );
  });
}

export async function driveTaskSession(ctx, agent, config, startSeq) {
  if (
    !Number.isSafeInteger(startSeq) ||
    startSeq < 0 ||
    startSeq > agent.session.seq
  )
    throw new Error("Invalid Task Session range");
  const sessionId = agent.session.id;
  const events = await readRawSession(
    ctx.sessionPersistence,
    sessionId,
    startSeq,
  );
  const work = foldConsumedWork(events);
  const end = work.end;
  const inputId = `orchmesh:task:${config.task}:input`;
  // Pre-migration Tasks have random native input IDs and an entire owned log.
  const legacyInput =
    sessionId === config.task &&
    startSeq === 0 &&
    events.some(
      (event) =>
        event.type === "user/message" && event.data.source.kind === "user",
    );
  const inputAdmitted = admitted(events, inputId) || legacyInput;
  const queued = queuedMessage(agent, events, inputId);
  const questions = questionsOf(ctx, agent, events);
  const continued = questions.filter(
    (question) => question.state === "continued",
  );
  const wait = questionWait(events, continued, config.questionTimeoutSeconds);
  if (wait.expired || config.answer?.timeout) config.onQuestionTimeout?.();
  const executionBoundary =
    end && executionRequestedInTurn(events, end.data.turn);
  let phase = "completed";
  let drive = false;
  const followup = (id, reason) => {
    const instructions =
      config.continuationPrompt ??
      "Continue the current task using the native Session history.";
    // Capability activation is an expected continuation, not fault recovery.
    // Retain the Task's frozen administrator instructions after that fact.
    const text =
      reason === "execution"
        ? `执行工具已就绪。这是 request_execution 后的正常继续，按刚才的计划执行即可。无需仅因启用执行而重新盘点工作区、查询协作任务或再次申请执行；存在真实的未完成依赖或结果不明的操作时，再按需核对。\n\n${instructions}`
        : instructions;
    agent.followup(identifiedMessage(id, text, "orchmesh-continuation"));
    drive = true;
  };

  if (queued) {
    wakeQueued(agent, queued);
    drive = true;
  } else if (continued.length && (!config.answer || config.answer.timeout)) {
    if (wait.expired || config.answer?.timeout) {
      const id = `orchmesh:task:${config.task}:question-timeout:${continued[0].callId}`;
      if (
        (wait.pending && end?.data.reason.kind === "completed") ||
        admitted(events, id)
      )
        phase = "waiting_message";
      else {
        agent.followup(
          identifiedMessage(
            id,
            questionTimeoutNotice(config.questionTimeoutSeconds),
            "orchmesh-question-timeout",
          ),
        );
        drive = true;
      }
    } else phase = "question";
  } else if (
    config.answer &&
    continued.some((question) => question.callId === config.answer.call_id)
  ) {
    drive = ctx.userQuestions.answer(
      agent,
      config.answer.call_id,
      config.answer.answer,
    );
  } else if (!inputAdmitted) {
    agent.followup(identifiedMessage(inputId, config.prompt, "user"));
    drive = true;
  } else if (end?.data.reason.kind === "completed" && !work.droppedUnrun) {
    if (executionBoundary) {
      if (config.continue)
        followup(
          `orchmesh:task:${config.task}:execution:${end.seq}`,
          "execution",
        );
      else phase = "execution";
    } else if (config.continue && config.recovered?.length) {
      const id = `orchmesh:task:${config.task}:dependencies:${dependencyKey(config.recovered)}`;
      if (!admitted(events, id)) followup(id);
    }
  } else if (
    ["error", "aborted", "max-tokens", "blocked"].includes(
      end?.data.reason.kind,
    )
  ) {
    // A durable failure is a settlement, not an instruction to retry the model.
    phase = "failed";
  } else {
    followup(`orchmesh:task:${config.task}:recovery:${end?.seq ?? startSeq}`);
  }
  if (drive) await agent.whenIdle();
  if (!(await ctx.sessions.flush(agent.session)))
    throw new Error("Missing durable Session writer");
  const endSeqExclusive = agent.session.seq;
  const ownEvents = await readRawSession(
    ctx.sessionPersistence,
    sessionId,
    startSeq,
    endSeqExclusive - startSeq,
  );
  const finalQuestions = questionsOf(ctx, agent, ownEvents);
  const finalWait = questionWait(
    ownEvents,
    finalQuestions,
    config.questionTimeoutSeconds,
  );
  const finalEnd = foldConsumedWork(ownEvents).end;
  const reason = finalEnd?.data.reason.kind;
  if (["error", "aborted", "max-tokens", "blocked"].includes(reason))
    phase = "failed";
  if (
    reason === "completed" &&
    executionRequestedInTurn(ownEvents, finalEnd.data.turn)
  )
    phase = "execution";
  if (finalQuestions.length && phase !== "failed") phase = "question";
  if (
    finalQuestions.length &&
    (finalWait.expired || config.answer?.timeout) &&
    phase !== "failed"
  )
    phase = "waiting_message";
  return {
    phase,
    reason,
    questions: phase === "waiting_message" ? [] : finalQuestions,
    ...(phase === "waiting_message"
      ? { expiredQuestions: finalQuestions }
      : {}),
    ...(finalWait.deadline ? { questionDeadline: finalWait.deadline } : {}),
    sessionId,
    startSeq,
    endSeqExclusive,
    events: ownEvents,
  };
}
