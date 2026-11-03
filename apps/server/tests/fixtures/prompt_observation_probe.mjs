// Exercise the public DSH llm/stream boundary with an official fake adapter.
// This is not a provider HTTP-body capture and never loads application credentials.
import assert from "node:assert/strict";
import {
  existsSync,
  mkdirSync,
  readFileSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const [runtime, root, scenario] = process.argv.slice(2);
const require = createRequire(`${runtime}/package.json`);
const load = (name) => import(pathToFileURL(require.resolve(name)));
const { Context } = await load("@deepseek-ai/cordis");
const { default: Llm, LlmAdapter } = await load("@deepseek-ai/dsh-llm");
const { installPromptObservation } = await import(
  pathToFileURL(`${runtime}/prompt-observation.mjs`)
);
const chunks = freeze([
  { type: "block-start", index: 0, blockType: "text" },
  { type: "text-delta", index: 0, text: "UNCHANGED_STREAM" },
  {
    type: "block-end",
    index: 0,
    block: { type: "text", text: "UNCHANGED_STREAM" },
  },
  { type: "finish", reason: { kind: "stop" } },
]);

function freeze(value) {
  if (value && typeof value === "object" && !Object.isFrozen(value)) {
    Object.values(value).forEach(freeze);
    Object.freeze(value);
  }
  return value;
}
const inputOf = (options) => ({
  system: options.system ?? null,
  messages: options.messages,
  tools: options.tools ?? [],
});

function options(overrides = {}) {
  const repeated = {
    id: "repeated-user",
    role: "user",
    source: { kind: "user" },
    content: [{ type: "text", text: "  REPEATED\n\nTEXT  " }],
  };
  return freeze({
    provider: "prompt-observation-test",
    model: "deterministic-model",
    sessionId: "native-main-session",
    system: "  INDEPENDENT_SYSTEM\n<literal>  ",
    messages: [
      {
        id: "z-system",
        role: "system",
        source: { kind: "system-prompt" },
        content: [
          { type: "text", text: "SYSTEM_BLOCK_2" },
          { type: "text", text: "SYSTEM_BLOCK_1" },
        ],
      },
      {
        id: "runtime-context",
        role: "user",
        source: { kind: "runtime-context" },
        content: [{ type: "text", text: "RUNTIME_CONTEXT" }],
      },
      {
        id: "m-assistant",
        role: "assistant",
        source: {
          kind: "model",
          provider: "prompt-observation-test",
          model: "deterministic-model",
        },
        content: [
          { type: "text", text: "BEFORE_TOOL" },
          {
            type: "tool-call",
            id: "call-z",
            name: "z_tool",
            arguments: '{"second":2,"first":1}',
          },
          { type: "text", text: "AFTER_TOOL" },
        ],
      },
      {
        id: "a-tool",
        role: "tool",
        source: { kind: "tool", callId: "call-z" },
        toolCallId: "call-z",
        content: [{ type: "text", text: "TOOL_RESULT" }],
      },
      repeated,
      {
        id: "continuation",
        role: "user",
        source: { kind: "orchmesh-continuation" },
        content: [{ type: "text", text: "CONTINUATION" }],
      },
      {
        id: "late-system",
        role: "system",
        source: { kind: "system-prompt" },
        content: [{ type: "text", text: "LATE_SYSTEM" }],
      },
      repeated,
    ],
    tools: [
      {
        name: "z_tool",
        description: "Z first",
        parameters: {
          type: "object",
          properties: { second: { type: "number" }, first: { type: "number" } },
        },
      },
      {
        name: "a_tool",
        description: "A second",
        parameters: { type: "object", properties: {} },
      },
    ],
    ...overrides,
  });
}

class Model extends LlmAdapter {
  requests = [];
  async resolveModel(provider, id) {
    return { provider, id, name: id };
  }
  async *stream(options) {
    this.beforeStream?.(options);
    this.requests.push(structuredClone(inputOf(options)));
    yield* chunks;
  }
}

async function invoke(ctx, model, request) {
  const before = JSON.stringify(request);
  const result = await Array.fromAsync(ctx.llm.stream(request));
  assert.deepEqual(result, chunks);
  result.forEach((chunk, index) => assert.equal(chunk, chunks[index]));
  assert.equal(
    JSON.stringify(request),
    before,
    "Observation must not mutate caller input",
  );
  assert.deepEqual(
    model.requests.at(-1),
    inputOf(request),
    "Adapter input must retain the same order and content",
  );
}

mkdirSync(root, { recursive: true });
const taskRoot = `${root}/task`;
if (scenario === "write-failure") writeFileSync(taskRoot, "BLOCKED_DIRECTORY");
else mkdirSync(taskRoot);
const config = {
  task: "durable-task",
  sessionId: "native-main-session",
  root: taskRoot,
  key: "CREDENTIAL_MUST_NOT_BE_CAPTURED",
  providerConfig: { private: "CONFIG_MUST_NOT_BE_CAPTURED" },
};
const path = `${taskRoot}/effective-prompt.json`;
const ctx = new Context();
const model = new Model();
try {
  await ctx.plugin(Llm);
  ctx.llm.registerAdapter(["prompt-observation-test"], model);
  installPromptObservation(ctx, config);
  if (scenario === "ordered-input") {
    const request = options();
    model.beforeStream = () =>
      assert.deepEqual(
        JSON.parse(readFileSync(path, "utf8")).input,
        inputOf(request),
        "Capture must precede adapter dispatch",
      );
    await invoke(ctx, model, request);
    const captured = JSON.parse(readFileSync(path, "utf8"));
    assert.deepEqual(
      Object.keys(captured).sort(),
      [
        "captured_at",
        "task_id",
        "session_id",
        "model",
        "boundary",
        "input",
      ].sort(),
    );
    assert.equal(captured.task_id, config.task);
    assert.equal(captured.session_id, config.sessionId);
    assert.equal(captured.model, request.model);
    assert.equal(captured.boundary, "dsh-llm-stream");
    assert.ok(Number.isFinite(Date.parse(captured.captured_at)));
    assert.deepEqual(captured.input, inputOf(request));
    assert.equal(captured.input.messages.length, 8);
    assert.deepEqual(captured.input.messages[4], captured.input.messages[7]);
    assert.deepEqual(
      captured.input.tools.map((tool) => tool.name),
      ["z_tool", "a_tool"],
    );
    assert.equal(statSync(path).mode & 0o777, 0o600);
    assert.ok(!existsSync(`${path}.tmp`));
    assert.ok(!readFileSync(path, "utf8").includes(config.key));
    assert.ok(
      !readFileSync(path, "utf8").includes(config.providerConfig.private),
    );
  } else if (scenario === "filtering") {
    await invoke(ctx, model, options());
    const original = readFileSync(path);
    for (const override of [
      { sessionId: "different-session" },
      { sessionId: config.task },
      { sessionId: undefined },
      { purpose: "compaction" },
      { purpose: "session-title" },
    ]) {
      await invoke(ctx, model, options(override));
      assert.deepEqual(
        readFileSync(path),
        original,
        "Auxiliary/foreign requests must not replace the main snapshot",
      );
    }
    assert.equal(model.requests.length, 6);
  } else if (scenario === "latest") {
    await invoke(ctx, model, options());
    const latest = options({
      model: "next-model",
      system: undefined,
      messages: [
        { role: "user", content: [{ type: "text", text: "LATEST_ONLY" }] },
      ],
      tools: undefined,
    });
    await invoke(ctx, model, latest);
    const captured = JSON.parse(readFileSync(path, "utf8"));
    assert.equal(captured.model, "next-model");
    assert.deepEqual(captured.input, {
      system: null,
      messages: latest.messages,
      tools: [],
    });
    assert.ok(!readFileSync(path, "utf8").includes("RUNTIME_CONTEXT"));
    assert.equal(model.requests.length, 2);
  } else if (scenario === "write-failure") {
    await invoke(ctx, model, options());
    assert.equal(model.requests.length, 1);
    assert.equal(readFileSync(taskRoot, "utf8"), "BLOCKED_DIRECTORY");
    assert.ok(!existsSync(path));
  } else throw new Error(`Unknown scenario: ${scenario}`);
} finally {
  await ctx.fiber.dispose();
}
process.stdout.write(
  JSON.stringify({ scenario, passed: true, boundary: "dsh-llm-stream" }),
);
