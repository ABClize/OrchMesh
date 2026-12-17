import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import { writeFile, readFile } from "node:fs/promises";
const [runtime, root, scenario] = process.argv.slice(2);
const require = createRequire(`${runtime}/package.json`);
const load = (name) =>
  import(pathToFileURL(require.resolve(`@deepseek-ai/${name}`)));
const { Context } = await load("cordis");
const { mountRuntimeCore } = await import(
  pathToFileURL(`${runtime}/runtime-core.mjs`)
);
const { LlmAdapter, createUserMessage } = await load("dsh-llm");
const { mountTaskPolicies, installTaskToolBudgets } = await import(
  pathToFileURL(`${runtime}/task-policies.mjs`)
);
const { mountTaskOutput } = await import(
  pathToFileURL(`${runtime}/task-output.mjs`)
);
const { openTaskAgent, readRawSession } = await import(
  pathToFileURL(`${runtime}/task-session.mjs`)
);

class Model extends LlmAdapter {
  fail = false;
  count = 0;
  callsRemaining = 0;
  async resolveModel(provider, id) {
    return {
      provider,
      id,
      name: id,
      context: { contextWindow: 4096 },
      defaultMaxTokens: 256,
    };
  }
  async *stream() {
    this.count++;
    if (this.fail) {
      this.fail = false;
      yield {
        type: "finish",
        reason: {
          kind: "error",
          failure: {
            code: "CONTEXT_WINDOW_EXCEEDED",
            message: "Injected provider overflow",
          },
        },
      };
      return;
    }
    if (this.callsRemaining > 0) {
      this.callsRemaining--;
      yield { type: "block-start", index: 0, blockType: "tool-call" };
      yield {
        type: "block-end",
        index: 0,
        block: {
          type: "tool-call",
          id: `policy-call-${this.count}`,
          name: "native_repeat",
          arguments: "{}",
        },
      };
      yield { type: "finish", reason: { kind: "tool-calls" } };
      return;
    }
    yield { type: "block-start", index: 0, blockType: "text" };
    yield { type: "text-delta", index: 0, text: "COMPACTED_HISTORY" };
    yield {
      type: "block-end",
      index: 0,
      block: { type: "text", text: "COMPACTED_HISTORY" },
    };
    yield { type: "finish", reason: { kind: "stop" } };
  }
}

async function composition(sessionId = "policy-session", fork) {
  const ctx = new Context();
  ctx.logger.exporter({
    levels: { default: 2 },
    export(message) {
      process.stderr.write(JSON.stringify(message.args) + "\n");
    },
  });
  await ctx.plugin((await load("dsh-llm")).default);
  await mountRuntimeCore(ctx);
  await ctx.plugin((await load("dsh-agent")).default);
  await ctx.plugin(await load("dsh-session-persistence-jsonl"), {
    root: root + "/sessions",
    compression: "none",
  });
  await ctx.plugin((await load("dsh-agent-loop")).default);
  await ctx.plugin(await load("dsh-session-checkpoint-policy"));
  const model = new Model();
  ctx.llm.registerAdapter(["probe"], model);
  await mountTaskPolicies(ctx, { provider: "probe", id: "small" });
  const output = await mountTaskOutput(ctx, root + "/outputs");
  if (scenario === "files") {
    await ctx.plugin((await load("dsh-fs-local")).default, { cwd: root });
    await ctx.plugin((await load("dsh-working-directory")).default, {
      defaultDirectory: root,
    });
    await ctx.plugin(await load("dsh-fs-observation-policy"));
    await ctx.plugin(await load("dsh-tool-fs"));
  }
  const { agent } = await openTaskAgent(
    ctx,
    { sessionId, task: sessionId, fork },
    {
      agentOptions: { provider: "probe", model: "small" },
      setup: async (scope) => installTaskToolBudgets(scope),
    },
  );
  if (scenario === "files") await ctx.workingDirectory.set(agent, root);
  output.attach(
    agent.session,
    await readRawSession(ctx.sessionPersistence, sessionId),
  );
  return { ctx, agent, model, output };
}

const first = await composition();
const { ctx, agent, model, output } = first;
const invoke = async (name, args) => {
  const batch = await ctx.tools.execute({
    calls: [
      {
        type: "tool-call",
        id: `probe-${Math.random()}`,
        name,
        arguments: JSON.stringify(args),
      },
    ],
    agent,
    signal: new AbortController().signal,
  });
  return batch.results[0].result;
};
const send = async (text) => {
  agent.followup(
    createUserMessage({
      content: [{ type: "text", text }],
      source: { kind: "policy-probe" },
    }),
  );
  await agent.whenIdle();
};
const log = async () => {
  await ctx.sessions.flush(agent.session);
  return readRawSession(ctx.sessionPersistence, agent.session.id);
};
try {
  if (scenario === "pressure" || scenario === "overflow") {
    for (let i = 0; i < (scenario === "pressure" ? 24 : 6); i++)
      await send(
        `fact-${i}:` +
          " context token".repeat(scenario === "pressure" ? 60 : 5),
      );
    if (scenario === "overflow") {
      model.fail = true;
      await send("Continue after provider overflow");
    }
    const events = await log();
    assert(
      events.some((e) => e.type === "compaction/summary"),
      "official compaction must run",
    );
    assert(
      events.some(
        (e) =>
          e.type === "user/message" && JSON.stringify(e).includes("fact-0:"),
      ),
      "raw original history retained",
    );
    assert(
      agent.session
        .deriveMessages()
        .some((m) => JSON.stringify(m).includes("COMPACTED_HISTORY")),
    );
    assert(!model.fail, "provider overflow consumed");
  } else if (scenario === "repeat" || scenario === "pruner") {
    const { defineTool } = await load("dsh-tools");
    ctx.tools.register(
      defineTool({
        name: "native_repeat",
        description: "A repeated operation",
        parameters: {},
        output: {
          schema: { type: "string" },
          render: (_a, text) => [{ type: "text", text }],
        },
        async execute() {
          return scenario === "pruner"
            ? "PRUNABLE_HEAD" + " result".repeat(5000) + "PRUNABLE_TAIL"
            : "UNCHANGED";
        },
      }),
    );
    model.callsRemaining = scenario === "repeat" ? 4 : 1;
    await send("Run the policy probe");
    const events = await log();
    if (scenario === "repeat") {
      assert(
        events.some(
          (e) =>
            e.type === "user/message" &&
            e.data.source?.kind === "repeat-tool-reminder",
        ),
      );
      assert.equal(
        events.filter((e) => e.type === "tool/call").length,
        4,
        "reminder is advisory",
      );
    } else {
      assert(
        events.some((e) => e.type === "compaction/prune"),
        "pressure must invoke the official result pruner",
      );
      assert(
        events.some(
          (e) => e.type === "tool/result" && JSON.stringify(e).length > 30000,
        ),
        "raw original result retained",
      );
    }
  } else if (scenario === "files") {
    assert.equal(ctx.tools.get("write", agent).timeoutMs, 60000);
    const path = root + "/existing.txt";
    await writeFile(path, "original");
    assert(
      (await invoke("write", { file_path: path, content: "unread overwrite" }))
        .isError,
    );
    assert(
      (
        await invoke("edit", {
          file_path: path,
          old_string: "original",
          new_string: "bad",
        })
      ).isError,
    );
    const read = await invoke("read", { file_path: path });
    assert(!read.isError, JSON.stringify(read));
    await writeFile(path, "concurrent change");
    const stale = await invoke("write", {
      file_path: path,
      content: "stale overwrite",
    });
    assert(stale.isError && JSON.stringify(stale).includes("FS_STALE_VERSION"));
    assert.equal(await readFile(path, "utf8"), "concurrent change");
    await invoke("read", { file_path: path });
    assert(
      !(await invoke("write", { file_path: path, content: "fresh" })).isError,
    );
    assert(
      !(await invoke("write", { file_path: root + "/new.txt", content: "new" }))
        .isError,
    );
  } else if (scenario === "output") {
    const { defineTool } = await load("dsh-tools");
    ctx.tools.register(
      defineTool({
        name: "large",
        description: "Large result",
        parameters: {},
        output: {
          schema: { type: "string" },
          render: (_a, text) => [{ type: "text", text }],
        },
        async execute() {
          return "tool output ".repeat(30000);
        },
      }),
    );
    const bounded = await invoke("large", {});
    assert(
      JSON.stringify(bounded.content).includes("tool-output:"),
      JSON.stringify({ contentLength: JSON.stringify(bounded.content).length }),
    );
    const answer = JSON.stringify({
      answers: [{ id: "q", text: "long answer ".repeat(20000) }],
    });
    ctx.tools.register(
      defineTool({
        name: "ask_user_question",
        description: "Question protocol result",
        parameters: {},
        output: {
          schema: { type: "string" },
          render: (_args, text) => [{ type: "text", text }],
        },
        async execute() {
          return answer;
        },
      }),
    );
    const question = await invoke("ask_user_question", {});
    assert.equal(
      question.content[0].text,
      answer,
      "question JSON must remain recoverable",
    );
    const content = "保存输出🌍\n".repeat(10000);
    const save = () =>
      output.saveText({
        owner: { sessionId: agent.session.id },
        source: {
          kind: "tool",
          toolName: "probe",
          callId: "call",
          label: "result",
        },
        suggestedName: "probe.txt",
        content,
      });
    const saved = await save();
    assert(!saved.locator.includes(root));
    const boundary = agent.session.seq - 1;
    const late = await save();
    const other = await composition("unrelated");
    await assert.rejects(
      other.output.read(saved.locator, 0, 8192),
      /unavailable/,
    );
    await other.ctx.fiber.dispose();
    await ctx.fiber.dispose();
    const resumed = await composition();
    let restored = "",
      offset = 0;
    for (;;) {
      const page = await resumed.output.read(saved.locator, offset, 8192);
      restored += page.content;
      offset = page.next_offset_bytes;
      if (page.complete) break;
    }
    assert.equal(restored, content);
    const forked = await composition("frozen-fork", {
      root: root + "/sessions",
      sessionId: "policy-session",
      boundary,
    });
    assert(
      (await forked.output.read(saved.locator, 0, 8192)).content.length > 0,
    );
    await assert.rejects(
      forked.output.read(late.locator, 0, 8192),
      /unavailable/,
    );
    await assert.rejects(
      forked.output.read("/etc/passwd", 0, 8192),
      /unavailable/,
    );
    await assert.rejects(
      forked.output.read(saved.locator, -1, 8192),
      /Invalid/,
    );
    await assert.rejects(
      forked.output.read(saved.locator, 0, 1000000),
      /Invalid/,
    );
    await forked.ctx.fiber.dispose();
    await resumed.ctx.fiber.dispose();
  }
  process.stdout.write(
    JSON.stringify({ scenario, ok: true, modelCalls: model.count }),
  );
} finally {
  await ctx.fiber.dispose();
}
