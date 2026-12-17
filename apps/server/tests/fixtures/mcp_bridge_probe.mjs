import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
const [runtime, url, transport = "streamable-http"] = process.argv.slice(2);
const require = createRequire(`${runtime}/package.json`);
const load = (name) => import(pathToFileURL(require.resolve(name)));
const { Context } = await load("@deepseek-ai/cordis");
const { mountRuntimeCore } = await import(
  pathToFileURL(`${runtime}/runtime-core.mjs`)
);
const { mountMcp } = await import(pathToFileURL(`${runtime}/task-mcp.mjs`));
const ctx = new Context();
try {
  await mountRuntimeCore(ctx);
  await mountMcp(ctx, [{ serverName: "acceptance", transport, url }], {
    strict: true,
  });
  const schemas = ctx.tools.getAll();
  const batch = await ctx.tools.execute({
    calls: [
      {
        type: "tool-call",
        id: "acceptance-call",
        name: "mcp__acceptance__get_marker",
        arguments: "{}",
      },
    ],
    signal: new AbortController().signal,
  });
  const result = batch.results[0].result;
  process.stdout.write(JSON.stringify({ schemas, result }));
} finally {
  await ctx.fiber.dispose();
}
