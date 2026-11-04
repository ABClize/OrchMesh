import { mountMcp } from "./task-mcp.mjs";
import WorkingDirectory from "@deepseek-ai/dsh-working-directory";
import Skills from "@deepseek-ai/dsh-skill";
import * as ToolSkill from "@deepseek-ai/dsh-tool-skill";
import { installPromptObservation } from "./prompt-observation.mjs";
// Platform composition: the official DSH loop and persistence remain authoritative.
import { installProxyFromEnvironment } from "@deepseek-ai/dsh-http-proxy";
import { Context } from "@deepseek-ai/cordis";
import Llm from "@deepseek-ai/dsh-llm";
import * as PiAI from "@deepseek-ai/dsh-llm-pi-ai";
import Sessions from "@deepseek-ai/dsh-session";
import Projection from "@deepseek-ai/dsh-session-projection";
import Prompt from "@deepseek-ai/dsh-system-prompt";
import Tools, { defineTool } from "@deepseek-ai/dsh-tools";
import Agents, { installModelSelection } from "@deepseek-ai/dsh-agent";
import * as Jsonl from "@deepseek-ai/dsh-session-persistence-jsonl";
import Loop from "@deepseek-ai/dsh-agent-loop";
import * as Retry from "@deepseek-ai/dsh-llm-retry";
import * as Checkpoint from "@deepseek-ai/dsh-session-checkpoint-policy";
import Loader from "@deepseek-ai/cordis-plugin-loader";
import Group from "@deepseek-ai/cordis-plugin-group";
import Presets from "@deepseek-ai/dsh-agent-preset-registry";
import {
  mountTaskQuestions,
  QUESTION_TIMEOUT_SECONDS,
} from "./task-questions.mjs";
import { createInterface } from "node:readline";
import Web from "@deepseek-ai/dsh-web";
import * as ToolWeb from "@deepseek-ai/dsh-tool-web";
import * as FetchHttp from "@deepseek-ai/dsh-web-fetch-http";
import * as SearchDeepSeek from "@deepseek-ai/dsh-web-search-deepseek";
import { modelRoute } from "./model-route.mjs";
import { mountRemote } from "./task-remote.mjs";
import {
  openTaskAgent,
  driveTaskSession,
  readRawSession,
} from "./task-session.mjs";
import { mountTaskPolicies, installTaskToolBudgets } from "./task-policies.mjs";
import { mountTaskOutput } from "./task-output.mjs";
const lines = createInterface({ input: process.stdin });
const pending = new Map();
let configure;
const configPromise = new Promise((resolve) => {
  configure = resolve;
});
lines.on("line", (line) => {
  const value = JSON.parse(line);
  if (value.config) configure(value.config);
  else {
    const entry = pending.get(value.id);
    if (entry) {
      pending.delete(value.id);
      value.error
        ? entry.reject(new Error(value.error))
        : entry.resolve(value.result);
    }
  }
});
const emit = (value) => process.stdout.write(JSON.stringify(value) + "\n");
const config = await configPromise;
const disposeProxy = await installProxyFromEnvironment(
  {
    get(name) {
      const value = process.env[name];
      return value === undefined ? undefined : { value };
    },
  },
  () => console.error("Invalid HTTP proxy configuration"),
);
const ctx = new Context();
let agent;
let phase = "completed";
const heartbeat = setInterval(() => {}, 1000);
function request(name, args, callId, signal) {
  return new Promise((resolve, reject) => {
    const abort = () => {
      pending.delete(callId);
      emit({ type: "tool_cancel", id: callId });
      reject(signal.reason);
    };
    if (signal?.aborted) return abort();
    signal?.addEventListener("abort", abort, { once: true });
    const settle = (action) => (value) => {
      signal?.removeEventListener("abort", abort);
      action(value);
    };
    pending.set(callId, { resolve: settle(resolve), reject: settle(reject) });
    emit({ type: "tool", name, args, id: callId });
  });
}
try {
  await ctx.plugin(Loader);
  ctx.loader.builtins.group = Group;
  ctx.loader.builtins.platformPrompt = {
    name: "platform-prompt",
    inject: ["systemPrompt"],
    apply(c, options) {
      for (const [index, part] of options.parts.entries())
        c.effect(() =>
          c.systemPrompt.section({
            name: part.name,
            order: 10 + index,
            text: part.text,
            interpolate: false,
          }),
        );
    },
  };
  for (const p of [Llm, Sessions, Projection]) await ctx.plugin(p);
  await ctx.plugin(Prompt, { includeHarnessIdentity: false });
  for (const p of [Tools, Agents]) await ctx.plugin(p);
  await ctx.plugin(Jsonl, {
    root: config.persistenceRoot ?? config.root + "/sessions",
    compression: "none",
  });
  await ctx.plugin(Loop, { agents: [] });
  await ctx.plugin(Checkpoint);
  await ctx.plugin(Skills);
  for (const skill of config.skills ?? []) {
    const { warnings, revision, metadata, ...definition } = skill;
    ctx.skills.register({ ...definition, source: "orchmesh-bound" });
  }
  await ctx.plugin(WorkingDirectory, { defaultDirectory: "/workspace" });
  await ctx.plugin(ToolSkill);
  await mountMcp(ctx, config.mcps);
  await ctx.plugin(Retry);
  const questionPolicy = await mountTaskQuestions(ctx, request);
  process.env.ORCHMESH_TASK_MODEL_KEY = config.key;
  await ctx.plugin(PiAI, { providers: modelRoute(config.model) });
  await mountTaskPolicies(ctx, config.model);
  const outputStore = await mountTaskOutput(
    ctx,
    config.outputRoot ?? config.root + "/tool-outputs",
  );
  if (config.web) {
    await ctx.plugin(Web);
    await ctx.plugin(FetchHttp);
    if (config.search?.key) {
      process.env.ORCHMESH_TASK_SEARCH_KEY = config.search.key;
      await ctx.plugin(SearchDeepSeek, {
        apiKeyEnv: "ORCHMESH_TASK_SEARCH_KEY",
        baseURL: config.search.baseURL,
        model: config.search.model,
      });
    }
    await ctx.plugin(ToolWeb, { search: !!config.search?.key, fetch: true });
  }
  await ctx.plugin(Presets, { default: config.version });
  await ctx.agentPresets.register({
    id: config.version,
    plugins: [
      { name: "cordis:platformPrompt", config: { parts: config.promptParts } },
    ],
  });
  if (config.remote)
    await mountRemote(ctx, config.remote, { execution: config.execution });
  for (const spec of config.tools) {
    ctx.tools.register(
      defineTool({
        ...spec,
        // Durable task waiting has its own DBOS lifecycle; ordinary platform
        // operations need an enforced deadline and cooperative cancellation.
        ...(spec.name === "wait_for_tasks"
          ? {}
          : { timeoutMs: spec.timeoutMs ?? 60000 }),
        output: {
          schema: { type: "string" },
          render: (_a, v) => [{ type: "text", text: v }],
        },
        async execute(args, exec) {
          const result = await request(
            spec.name,
            args,
            exec.callId,
            exec.signal,
          );
          if (spec.name === "request_execution") {
            phase = "execution";
            exec.concludeTurn();
          }
          return JSON.stringify(result);
        },
      }),
    );
  }
  ctx.on(
    "agent/assistant-stream",
    ({ agent: source, frame }) => {
      if (source.session.id === (config.sessionId ?? config.task))
        emit({ type: "stream", frame });
    },
    { global: true },
  );
  ctx.on(
    "session/event",
    (session, event) => {
      if (session.id === (config.sessionId ?? config.task))
        emit({ type: "event", event });
    },
    { global: true },
  );
  installPromptObservation(ctx, config);
  const options = {
    provider: config.model.provider ?? "project",
    model: config.model.id,
    ...(config.reasoning !== "default"
      ? { reasoningEffort: config.reasoning }
      : {}),
  };
  const setup = async (c) => {
    await ctx.agentPresets.mount(c, config.version);
    installModelSelection(c, { current: options, assembled: undefined });
    installTaskToolBudgets(c);
    questionPolicy.install(c);
  };
  agent = (await openTaskAgent(ctx, config, { agentOptions: options, setup }))
    .agent;
  outputStore.attach(
    agent.session,
    await readRawSession(ctx.sessionPersistence, agent.session.id),
  );
  const startSeq = config.startSeq ?? agent.session.seq;
  await new Promise((resolve, reject) => {
    const id = "scope:" + config.task;
    pending.set(id, { resolve, reject });
    emit({ type: "scope", id, sessionId: agent.session.id, startSeq });
  });
  const result = await driveTaskSession(
    ctx,
    agent,
    {
      ...config,
      questionTimeoutSeconds: QUESTION_TIMEOUT_SECONDS,
      onQuestionTimeout: () => questionPolicy.expire(agent),
    },
    startSeq,
  );
  if (phase === "execution" && result.phase === "completed")
    result.phase = phase;
  emit({
    type: "result",
    ...result,
  });
} catch (error) {
  emit({ type: "failure", message: error.message });
  process.exitCode = 1;
} finally {
  clearInterval(heartbeat);
  lines.close();
  await ctx.fiber.dispose();
  await disposeProxy();
}
