// Deterministic integration with the installed official DSH loop and persistence.
// Each invocation owns a temporary store and never loads application credentials.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";

const [runtime, root, scenario, window, baseline] = process.argv.slice(2);
if (window === "--seed-from" || baseline !== undefined) {
  assert.equal(window, "--seed-from");
  assert.ok(baseline);
}
// Only the interrupted writer uses the old checkout. The reader always runs
// this checkout's worker functions and assertions.
const writer = baseline
  ? [
      `${baseline}/apps/server/tests/fixtures/native_session_probe.mjs`,
      `${baseline}/apps/runtime`,
    ]
  : [fileURLToPath(import.meta.url), runtime];
const require = createRequire(`${runtime}/package.json`);
const load = (name) => import(pathToFileURL(require.resolve(name)));
const { Context } = await load("@deepseek-ai/cordis");
const {
  default: Llm,
  LlmAdapter,
  MessageId,
  freezeMessage,
} = await load("@deepseek-ai/dsh-llm");
const { mountRuntimeCore } = await import(
  pathToFileURL(`${runtime}/runtime-core.mjs`)
);
const { defineTool } = await load("@deepseek-ai/dsh-tools");
const { default: Agents } = await load("@deepseek-ai/dsh-agent");
const Jsonl = await load("@deepseek-ai/dsh-session-persistence-jsonl");
const { default: Loop } = await load("@deepseek-ai/dsh-agent-loop");
const Checkpoint = await load("@deepseek-ai/dsh-session-checkpoint-policy");
const { UserQuestionService, UserQuestionError } = await load(
  "@deepseek-ai/dsh-user-questions",
);
const Ask = await load("@deepseek-ai/dsh-tool-ask-user");
let taskScopeStart;
let taskScopeAgent;
const {
  openTaskAgent,
  driveTaskSession,
  readRawSession,
  concludeExecutionRequest,
} = await import(pathToFileURL(`${runtime}/task-session.mjs`));
const { mountTaskQuestions, QUESTION_TIMEOUT_SECONDS } = await import(
  pathToFileURL(`${runtime}/task-questions.mjs`)
);
const { mountTaskOutput } = await import(
  pathToFileURL(`${runtime}/task-output.mjs`)
);

function deferred() {
  let resolve;
  const promise = new Promise((done) => (resolve = done));
  return { promise, resolve };
}

const inputId = (task) => `orchmesh:task:${task}:input`;
const configuration = (task, sessionId = "conversation-session") => ({
  task,
  sessionId,
  persistenceRoot: root,
  prompt: `USER_INPUT:${task}`,
  continuationPrompt:
    "Continue the persisted native work without repeating effects.",
  continue: false,
  answer: null,
});

function* text(value) {
  yield { type: "block-start", index: 0, blockType: "text" };
  yield { type: "text-delta", index: 0, text: value };
  yield { type: "block-end", index: 0, block: { type: "text", text: value } };
  yield { type: "finish", reason: { kind: "stop" } };
}

class Model extends LlmAdapter {
  constructor(mode = "complete") {
    super();
    this.mode = mode;
    this.requests = [];
    this.schemas = [];
    this.holding = deferred();
  }

  async resolveModel(provider, id) {
    return { provider, id, name: id };
  }

  async *stream(options) {
    this.requests.push(structuredClone(options.messages));
    this.schemas.push(structuredClone(options.tools ?? []));
    if (
      this.mode === "execution" &&
      !options.messages.some(
        (message) =>
          message.role === "tool" && message.source.callId === "execution-call",
      )
    ) {
      yield { type: "block-start", index: 0, blockType: "tool-call" };
      yield {
        type: "block-end",
        index: 0,
        block: {
          type: "tool-call",
          id: "execution-call",
          name: "request_execution",
          arguments: "{}",
        },
      };
      yield { type: "finish", reason: { kind: "tool-calls" } };
      return;
    }
    if (
      ["question", "question-policy"].includes(this.mode) &&
      !options.messages.some(
        (message) =>
          message.role === "tool" && message.source.callId === "question-call",
      )
    ) {
      yield { type: "block-start", index: 0, blockType: "tool-call" };
      yield {
        type: "block-end",
        index: 0,
        block: {
          type: "tool-call",
          id: "question-call",
          name: "ask_user_question",
          arguments: JSON.stringify({
            questions: [
              {
                id: "format",
                question: "Which format?",
                options: [{ label: "Markdown" }, { label: "HTML" }],
              },
            ],
            timeout: this.mode === "question-policy" ? -1 : 1,
          }),
        },
      };
      yield { type: "finish", reason: { kind: "tool-calls" } };
      return;
    }
    if (this.mode === "hold") {
      await this.beforeHold?.();
      this.holding.resolve();
      await new Promise((resolve) => {
        if (options.signal.aborted) resolve();
        else options.signal.addEventListener("abort", resolve, { once: true });
      });
      yield {
        type: "finish",
        reason: {
          kind: "aborted",
          failure: {
            code: "TEST_ABORT",
            message: "Deterministic cancellation",
          },
        },
      };
      return;
    }
    if (this.mode.startsWith("first")) {
      const toolResult = options.messages.some(
        (message) =>
          message.role === "tool" &&
          message.source.callId === "native-tool-call",
      );
      if (!toolResult) {
        yield { type: "block-start", index: 0, blockType: "tool-call" };
        yield {
          type: "block-end",
          index: 0,
          block: {
            type: "tool-call",
            id: "native-tool-call",
            name: "native_fact",
            arguments: "{}",
          },
        };
        yield { type: "finish", reason: { kind: "tool-calls" } };
        return;
      }
      if (this.mode === "first-stopped") {
        this.mode = "hold";
        yield* this.stream(options);
        return;
      }
      if (this.mode === "first-failed") {
        yield {
          type: "finish",
          reason: {
            kind: "error",
            failure: {
              code: "TEST_FAILURE",
              message: "Deterministic model failure",
            },
          },
        };
        return;
      }
    }
    yield* text("NATIVE_FINAL");
  }
}

async function composition(config, model) {
  const ctx = new Context();
  try {
    await ctx.plugin(Llm);
    await mountRuntimeCore(ctx);
    await ctx.plugin(Agents);
    await ctx.plugin(Jsonl, { root, compression: "none" });
    await ctx.plugin(Loop);
    await ctx.plugin(Checkpoint);
    let policy;
    if (config.questionPolicyTest) {
      await mountTaskOutput(ctx, `${root}/tool-output`);
      policy = await mountTaskQuestions(
        ctx,
        async (_name, _args, _id, signal) => {
          if (config.questionAnswer) return config.questionAnswer;
          if (scenario === "question-policy-seed") {
            await ctx.sessions.flush(taskScopeAgent.session);
            process.stdout.write(
              JSON.stringify({ start: taskScopeStart }) + "\n",
            );
          }
          return new Promise((_, reject) => {
            signal.addEventListener("abort", () => reject(signal.reason), {
              once: true,
            });
          });
        },
        { timeoutSeconds: config.questionTimeoutSeconds ?? 1 },
      );
    } else {
      await ctx.plugin(UserQuestionService);
      await ctx.plugin(Ask, { mode: "timed", timeout: 1 });
      ctx.on(
        "user-questions/request",
        async () => {
          throw new UserQuestionError(
            "Deterministic foreground timeout",
            "ASK_TIMED_OUT",
          );
        },
        { global: true },
      );
    }
    ctx.llm.registerAdapter(["deterministic"], model);
    ctx.tools.register(
      defineTool({
        name: "native_fact",
        description: "Return a deterministic native tool result",
        parameters: {},
        output: {
          schema: { type: "string" },
          render: (_args, result) => [{ type: "text", text: result }],
        },
        async execute() {
          return "PERSISTED_NATIVE_TOOL_RESULT";
        },
      }),
    );
    if (config.executionTest)
      ctx.tools.register(
        defineTool({
          name: "request_execution",
          description: "Prepare task execution tools",
          parameters: {},
          output: {
            schema: { type: "string" },
            render: (_args, result) => [{ type: "text", text: result }],
          },
          async execute(_args, exec) {
            if (config.executionOutcome === "error")
              throw new Error("Deterministic execution activation failure");
            const result = {
              status: config.executionOutcome ?? "execution_requested",
              workspace: "/workspace",
            };
            concludeExecutionRequest(exec, result);
            return JSON.stringify(result);
          },
        }),
      );
    const handle = await openTaskAgent(ctx, config, {
      agentOptions: { provider: "deterministic", model: "test-model" },
      setup: policy ? async (scope) => policy.install(scope) : undefined,
    });
    return { ctx, agent: handle.agent, policy };
  } catch (error) {
    await ctx.fiber.dispose();
    throw error;
  }
}

async function run(config, model) {
  const { ctx, agent, policy } = await composition(config, model);
  try {
    const startSeq = config.startSeq ?? agent.session.seq;
    taskScopeStart = startSeq;
    taskScopeAgent = agent;
    const running = driveTaskSession(
      ctx,
      agent,
      { ...config, onQuestionTimeout: () => policy?.expire(agent) },
      startSeq,
    );
    if (model.mode === "first-stopped") {
      await model.holding.promise;
      agent.cancel({ kind: "user" });
    }
    const result = await running;
    await ctx.sessions.flush(agent.session);
    return { result, messages: agent.session.deriveMessages() };
  } finally {
    await ctx.fiber.dispose();
  }
}

async function events(sessionId = "conversation-session") {
  const ctx = new Context();
  try {
    await ctx.plugin(Jsonl, { root, compression: "none" });
    return await readRawSession(ctx.sessionPersistence, sessionId);
  } finally {
    await ctx.fiber.dispose();
  }
}

function assertNativeHistory(messages) {
  assert.equal(
    messages.filter((message) => message.id === inputId("first")).length,
    1,
  );
  const call = messages.find(
    (message) =>
      message.role === "assistant" &&
      message.content.some(
        (block) =>
          block.type === "tool-call" && block.id === "native-tool-call",
      ),
  );
  const result = messages.find(
    (message) =>
      message.role === "tool" && message.source.callId === "native-tool-call",
  );
  assert.ok(
    call,
    "Native assistant tool-call must reach the next model request",
  );
  assert.ok(
    result,
    "Native tool result must retain its role and call correlation",
  );
  assert.match(JSON.stringify(result.content), /PERSISTED_NATIVE_TOOL_RESULT/);
  assert.ok(!JSON.stringify(messages).includes("conversation_history"));
}

async function nativeHistory() {
  const mode =
    scenario === "stopped-history"
      ? "first-stopped"
      : scenario === "failed-history"
        ? "first-failed"
        : "first-complete";
  const first = await run(configuration("first"), new Model(mode));
  assert.equal(
    first.result.reason,
    mode === "first-stopped"
      ? "aborted"
      : mode === "first-failed"
        ? "error"
        : "completed",
  );
  const next = new Model();
  const second = await run(configuration("second"), next);
  assert.equal(
    next.requests.length,
    1,
    "A previous completed turn cannot complete new work",
  );
  assertNativeHistory(next.requests[0]);
  assert.equal(second.result.reason, "completed");
  assert.equal(
    second.messages.filter((message) => message.id === inputId("second"))
      .length,
    1,
  );
  assert.ok(second.result.startSeq >= first.result.endSeqExclusive);
}

async function seedWindow() {
  process.once("disconnect", () => process.exit(0));
  const config = configuration("crash-task", "crash-session");
  const model = new Model(window === "consumed-gap" ? "hold" : "complete");
  const { ctx, agent } = await composition(config, model);
  const startSeq = agent.session.seq;
  const ready = async () => {
    await ctx.sessions.flush(agent.session);
    const raw = await readRawSession(ctx.sessionPersistence, config.sessionId);
    process.send({
      startSeq,
      admitted: raw.some(
        (event) =>
          event.type === "user/message" &&
          event.data.id === inputId(config.task),
      ),
      pending: agent.inbox.nextTurn.length + agent.inbox.nextStep.length,
    });
  };
  if (window === "queued-gap") {
    agent.send(
      freezeMessage({
        id: MessageId(inputId(config.task)),
        role: "user",
        source: { kind: "user" },
        content: [{ type: "text", text: config.prompt }],
      }),
      "next-turn",
      false,
    );
    await ready();
  } else if (window === "consumed-gap") {
    model.beforeHold = ready;
    void driveTaskSession(ctx, agent, config, startSeq);
  } else if (window === "claimed-gap") {
    ctx.on(
      "agent/pre-step",
      async () => {
        await ready();
        await new Promise(() => {});
      },
      { global: true },
    );
    void driveTaskSession(ctx, agent, config, startSeq);
  } else if (window === "completed-gap") {
    await driveTaskSession(ctx, agent, config, startSeq);
    await ready();
  } else {
    await ready();
  }
  // Stay alive until the parent SIGKILLs us; graceful disposal changes inbox state.
  setInterval(() => {}, 1000);
}

async function crashWindow() {
  const child = spawn(
    process.execPath,
    [
      ...writer,
      root,
      "seed-window",
      scenario === "predecessor-inbox" ? "queued-gap" : scenario,
    ],
    { stdio: ["ignore", "ignore", "pipe", "ipc"] },
  );
  let diagnostics = "";
  child.stderr.on("data", (value) => (diagnostics += value));
  const exited = new Promise((resolve) => child.once("exit", resolve));
  let timer;
  try {
    const checkpoint = await new Promise((resolve, reject) => {
      timer = setTimeout(
        () => reject(new Error("Checkpoint timed out: " + diagnostics)),
        10000,
      );
      child.once("message", resolve);
      child.once("exit", (code) =>
        reject(new Error(`Seed exited ${code}: ${diagnostics}`)),
      );
    });
    child.kill("SIGKILL");
    await exited;
    if (scenario === "claimed-gap") {
      assert.equal(
        checkpoint.pending,
        0,
        "The failure must follow inbox claim",
      );
      assert.equal(
        checkpoint.admitted,
        false,
        "The failure must precede native user admission",
      );
    }
    const model = new Model();
    const config =
      scenario === "predecessor-inbox"
        ? configuration("replacement", "crash-session")
        : {
            ...configuration("crash-task", "crash-session"),
            startSeq: checkpoint.startSeq,
          };
    const recovered = await run(config, model);
    const raw = await events("crash-session");
    const admitted = raw.filter(
      (event) =>
        event.type === "user/message" &&
        (event.data.id ?? event.data.message?.id) === inputId(config.task),
    );
    assert.equal(
      admitted.length,
      1,
      "Recovery must not admit the original instruction twice",
    );
    assert.equal(model.requests.length, scenario === "completed-gap" ? 0 : 1);
    assert.equal(recovered.result.reason, "completed");
    if (model.requests.length)
      assert.equal(
        model.requests[0].filter(
          (message) => message.id === inputId(config.task),
        ).length,
        1,
      );
    if (scenario === "predecessor-inbox") {
      assert.equal(checkpoint.pending, 1);
      assert.ok(
        !JSON.stringify(model.requests[0]).includes("USER_INPUT:crash-task"),
      );
      assert.ok(
        !raw.some(
          (event) =>
            event.type === "user/message" &&
            event.data.id === inputId("crash-task"),
        ),
      );
      assert.ok(
        raw.some(
          (event) =>
            event.type === "agent/inbox/spliced" &&
            event.data.outcome === "canceled",
        ),
      );
    }
  } finally {
    clearTimeout(timer);
    if (child.exitCode === null && child.signalCode === null)
      child.kill("SIGKILL");
    await exited;
  }
}

async function dependencyContinuation() {
  const config = configuration("dependency-owner");
  const first = await run(config, new Model());
  const continued = {
    ...config,
    startSeq: first.result.startSeq,
    continue: true,
    recovered: [{ task_id: "completed-child" }],
  };
  const model = new Model();
  await run(continued, model);
  assert.equal(model.requests.length, 1);
  const repeated = new Model();
  await run(continued, repeated);
  assert.equal(
    repeated.requests.length,
    0,
    "One recovered dependency batch must not drive two continuations",
  );
  const raw = await events();
  const notice = raw.find(
    (event) =>
      event.type === "user/message" &&
      event.data.id.startsWith(`orchmesh:task:${config.task}:dependencies:`),
  );
  assert.equal(notice.data.content[0].text, config.continuationPrompt);
  assert.equal(
    raw.filter(
      (event) =>
        event.type === "user/message" && event.data.id === inputId(config.task),
    ).length,
    1,
  );
  assert.equal(
    raw.filter(
      (event) =>
        event.type === "user/message" &&
        event.data.source.kind === "orchmesh-continuation",
    ).length,
    1,
  );
}

async function executionContinuation() {
  const config = {
    ...configuration("execution-owner"),
    executionTest: true,
  };
  const requesting = new Model("execution");
  const first = await run(config, requesting);
  assert.equal(first.result.phase, "execution");
  assert.equal(requesting.requests.length, 1);
  const activation = first.result.events.find(
    (event) =>
      event.type === "tool/result" &&
      event.data.message.toolCallId === "execution-call",
  ).data.message;
  assert.equal(activation.isError, false);
  assert.equal(
    JSON.parse(activation.content[0].text).status,
    "execution_requested",
  );
  const continued = {
    ...config,
    startSeq: first.result.startSeq,
    continue: true,
    execution: true,
  };
  const model = new Model();
  const second = await run(continued, model);
  assert.equal(second.result.phase, "completed");
  assert.equal(model.requests.length, 1);
  const notice = model.requests[0].find((message) =>
    message.id.startsWith(`orchmesh:task:${config.task}:execution:`),
  );
  assert.ok(
    notice,
    "Execution readiness must reach the next native model request",
  );
  assert.match(notice.content[0].text, /执行工具已就绪/);
  assert.ok(
    notice.content[0].text.endsWith(config.continuationPrompt),
    "The frozen administrator continuation instructions must be retained",
  );
  const repeated = new Model();
  await run(continued, repeated);
  assert.equal(repeated.requests.length, 0);
  const raw = await events();
  assert.equal(
    raw.filter(
      (event) =>
        event.type === "user/message" && event.data.id === inputId(config.task),
    ).length,
    1,
  );
  assert.equal(
    raw.filter(
      (event) =>
        event.type === "user/message" &&
        event.data.id.startsWith(`orchmesh:task:${config.task}:execution:`),
    ).length,
    1,
    "Replaying a completed activation must not repeat its continuation",
  );
}

async function executionWithoutTransition() {
  const outcome = scenario.replace("execution-", "");
  const config = {
    ...configuration(`execution-${outcome}`),
    executionTest: outcome !== "unknown",
    executionOutcome: outcome === "ready" ? "execution_ready" : outcome,
    execution: outcome === "ready",
  };
  const model = new Model("execution");
  const first = await run(config, model);
  const result = first.result.events.find(
    (event) =>
      event.type === "tool/result" &&
      event.data.message.toolCallId === "execution-call",
  ).data.message;
  assert.equal(result.isError, outcome !== "ready");
  if (outcome === "ready")
    assert.equal(JSON.parse(result.content[0].text).status, "execution_ready");
  assert.equal(first.result.phase, "completed");
  assert.equal(
    model.requests.length,
    2,
    "The model continues after the tool in the same Turn",
  );
  assert.equal(
    first.result.events.filter((event) => event.type === "turn/start").length,
    1,
  );
  const recovered = new Model();
  await run(
    { ...config, startSeq: first.result.startSeq, continue: true },
    recovered,
  );
  assert.equal(
    recovered.requests.length,
    0,
    "A ready or failed request must not trigger a new Turn on replay",
  );
  assert.equal(
    (await events()).filter((event) => event.type === "turn/start").length,
    1,
  );
}

async function questionContract() {
  const config = {
    ...configuration("question-owner"),
    ...(scenario === "question-timeout" ? { questionTimeoutSeconds: 1 } : {}),
  };
  const first = await run(config, new Model("question"));
  if (scenario === "question-timeout") {
    assert.equal(first.result.phase, "waiting_message");
    assert.deepEqual(first.result.questions, []);
    const model = new Model();
    const next = await run(configuration("normal-reply"), model);
    assert.equal(next.result.phase, "completed");
    assert.equal(model.requests.length, 1);
    assert.ok(
      JSON.stringify(model.requests[0]).includes("USER_INPUT:normal-reply"),
    );
    return;
  }
  assert.equal(first.result.phase, "question");
  assert.equal(first.result.questions.length, 1);
  const answer = {
    call_id: "question-call",
    answer: { answers: [{ id: "format", selected: ["Markdown"] }] },
  };
  if (scenario === "question-isolation") {
    const model = new Model();
    const next = await run(
      { ...configuration("after-question"), answer },
      model,
    );
    assert.equal(model.requests.length, 1);
    assert.equal(next.result.phase, "completed");
    assert.deepEqual(next.result.questions, []);
    assert.equal(
      next.messages.filter(
        (message) => message.source.kind === "user-question-reply",
      ).length,
      0,
    );
    assert.equal(
      next.messages.filter(
        (message) => message.id === inputId("after-question"),
      ).length,
      1,
    );
  } else {
    const model = new Model();
    const continued = { ...config, startSeq: first.result.startSeq, answer };
    const answered = await run(continued, model);
    assert.equal(model.requests.length, 1);
    assert.deepEqual(answered.result.questions, []);
    assert.equal(
      answered.messages.filter(
        (message) => message.source.kind === "user-question-reply",
      ).length,
      1,
    );
    const duplicate = new Model();
    await run(continued, duplicate);
    assert.equal(duplicate.requests.length, 0);
  }
}

async function questionPolicy() {
  assert.equal(QUESTION_TIMEOUT_SECONDS, 300);
  const config = {
    ...configuration("bounded-question"),
    questionPolicyTest: true,
    questionTimeoutSeconds: 1,
  };
  const model = new Model("question-policy");
  const started = Date.now();
  const first = await run(config, model);
  assert.ok(
    Date.now() - started >= 900,
    "model timeout:-1 must still wait for the platform deadline",
  );
  const timeoutResult = model.requests[1].find(
    (message) =>
      message.role === "tool" && message.source.callId === "question-call",
  );
  assert.ok(timeoutResult, "model must receive the question timeout result");
  assert.equal(
    timeoutResult.isError,
    false,
    `question timeout must not become a tool error: ${JSON.stringify(timeoutResult.content)}`,
  );
  assert.equal(JSON.parse(timeoutResult.content[0].text).pending, true);
  assert.equal(first.result.phase, "waiting_message");
  assert.deepEqual(first.result.questions, []);
  assert.equal(model.requests.length, 2);
  assert.ok(model.schemas[0].some((tool) => tool.name === "ask_user_question"));
  assert.ok(
    !model.schemas[1].some((tool) => tool.name === "ask_user_question"),
    "expired tool must be removed from the next model request",
  );
  assert.ok(
    JSON.stringify(model.requests[1]).includes(
      "Do not call ask_user_question again",
    ),
  );
  const recovered = new Model();
  const restored = await run(
    { ...config, startSeq: first.result.startSeq },
    recovered,
  );
  assert.equal(restored.result.phase, "waiting_message");
  assert.equal(
    recovered.requests.length,
    0,
    "reopening the paused Task must not spend another model call",
  );
  const next = new Model();
  assert.equal(
    (
      await run(
        {
          ...configuration("normal-next-message"),
          questionPolicyTest: true,
          questionTimeoutSeconds: 1,
        },
        next,
      )
    ).result.phase,
    "completed",
  );
  assert.ok(
    JSON.stringify(next.requests[0]).includes("USER_INPUT:normal-next-message"),
  );
  assert.ok(
    next.schemas[0].some((tool) => tool.name === "ask_user_question"),
    "a fresh user request gets its own question capability",
  );
  const answer = { answers: [{ id: "format", selected: ["Markdown"] }] };
  const answered = new Model("question-policy");
  const submitted = await run(
    {
      ...configuration("answered-question", "answered-session"),
      questionPolicyTest: true,
      questionTimeoutSeconds: 1,
      questionAnswer: answer,
    },
    answered,
  );
  assert.equal(submitted.result.phase, "completed");
  assert.deepEqual(submitted.result.questions, []);
  const answerResult = answered.requests[1].find(
    (message) =>
      message.role === "tool" && message.source.callId === "question-call",
  );
  assert.equal(answerResult.isError, false);
  assert.deepEqual(JSON.parse(answerResult.content[0].text), answer);
  assert.ok(
    answered.schemas[1].some((tool) => tool.name === "ask_user_question"),
    "an answered question must not expire the task's question capability",
  );
}

async function questionPolicyRecovery() {
  const child = spawn(
    process.execPath,
    [...writer, root, "question-policy-seed"],
    { stdio: ["ignore", "pipe", "pipe"] },
  );
  const output = await new Promise((resolve, reject) => {
    child.stdout.once("data", (value) => resolve(JSON.parse(value.toString())));
    child.once("error", reject);
    child.once("exit", (code) =>
      reject(new Error(`Question seed exited ${code} before flush`)),
    );
  });
  child.kill("SIGKILL");
  assert.ok(Number.isInteger(output.start));
  await new Promise((resolve) => child.once("exit", resolve));
  const config = {
    ...configuration("bounded-question"),
    questionPolicyTest: true,
    questionTimeoutSeconds: 3,
    startSeq: output.start,
  };
  const before = new Model();
  const first = await run(config, before);
  assert.equal(first.result.phase, "question");
  assert.equal(before.requests.length, 0);
  assert.ok(first.result.questionDeadline);
  await new Promise((resolve) =>
    setTimeout(
      resolve,
      Math.max(0, first.result.questionDeadline - Date.now() + 20),
    ),
  );
  const after = new Model();
  const expired = await run({ ...config, answer: { timeout: true } }, after);
  assert.equal(expired.result.phase, "waiting_message");
  assert.equal(after.requests.length, 1);
  assert.ok(
    !after.schemas[0].some((tool) => tool.name === "ask_user_question"),
  );
  assert.ok(
    JSON.stringify(after.requests[0]).includes(
      "Do not call ask_user_question again",
    ),
  );
}

async function childIsolation() {
  await run(configuration("first"), new Model("first-complete"));
  const model = new Model();
  await run(configuration("child", "isolated-child-session"), model);
  assert.equal(model.requests.length, 1);
  assert.ok(!JSON.stringify(model.requests[0]).includes("USER_INPUT:first"));
  assert.ok(
    !JSON.stringify(model.requests[0]).includes("PERSISTED_NATIVE_TOOL_RESULT"),
  );
  assert.equal(
    model.requests[0].filter((message) => message.id === inputId("child"))
      .length,
    1,
  );
}

async function nativeFork() {
  await run(configuration("first"), new Model("first-complete"));
  const before = await events();
  const forkModel = new Model();
  await run(
    {
      ...configuration("fork", "fork-session"),
      fork: {
        root,
        sessionId: "conversation-session",
        boundary: before.at(-1).seq,
      },
    },
    forkModel,
  );
  assertNativeHistory(forkModel.requests[0]);
  assert.deepEqual(
    await events(),
    before,
    "Forking must not acquire or mutate the source writer",
  );
  const sourceModel = new Model();
  await run(configuration("source-followup"), sourceModel);
  assert.ok(
    !JSON.stringify(sourceModel.requests[0]).includes("USER_INPUT:fork"),
  );
  const forkLog = await events("fork-session");
  assert.ok(!JSON.stringify(forkLog).includes("USER_INPUT:source-followup"));
}

async function upgradedHistory() {
  const old = await events();
  const model = new Model();
  const next = await run(configuration("after-upgrade"), model);
  assert.equal(next.result.reason, "completed");
  assert.equal(model.requests.length, 1);
  assertNativeHistory(model.requests[0]);
  assert.equal(
    model.requests[0].filter((m) => m.id === inputId("second")).length,
    1,
  );
  assert.ok(next.result.startSeq >= old.length);
  assert.deepEqual((await events()).slice(0, old.length), old);
}

if (scenario === "seed-window") await seedWindow();
else {
  let metadata = {};
  if (scenario.endsWith("-gap") || scenario === "predecessor-inbox")
    await crashWindow();
  else if (scenario === "upgraded-history") await upgradedHistory();
  else if (scenario === "child-isolation") await childIsolation();
  else if (scenario === "native-fork") await nativeFork();
  else if (scenario === "dependency-continuation")
    await dependencyContinuation();
  else if (scenario === "execution-continuation") await executionContinuation();
  else if (
    ["execution-ready", "execution-error", "execution-unknown"].includes(
      scenario,
    )
  )
    await executionWithoutTransition();
  else if (scenario === "question-policy-seed")
    await run(
      {
        ...configuration("bounded-question"),
        questionPolicyTest: true,
        questionTimeoutSeconds: 3,
      },
      new Model("question-policy"),
    );
  else if (scenario === "question-policy-recovery")
    await questionPolicyRecovery();
  else if (scenario === "question-policy") await questionPolicy();
  else if (scenario.startsWith("question-")) await questionContract();
  else if (scenario === "seed-api") {
    const first = await run(
      configuration("first"),
      new Model("first-complete"),
    );
    const second = await run(configuration("second"), new Model());
    metadata = {
      sessionId: "conversation-session",
      first: {
        start: first.result.startSeq,
        end: first.result.endSeqExclusive,
      },
      second: {
        start: second.result.startSeq,
        end: second.result.endSeqExclusive,
      },
    };
  } else if (scenario === "seed-legacy") {
    await run(
      configuration("first", "old-native-last"),
      new Model("first-complete"),
    );
  } else await nativeHistory();
  process.stdout.write(JSON.stringify({ scenario, passed: true, ...metadata }));
}
