import { mountRuntimeCore } from "./runtime-core.mjs";
import { readFileSync } from "node:fs";
import { Context } from "@deepseek-ai/cordis";
import { mountMcp } from "./task-mcp.mjs";

const ctx = new Context();
try {
  await mountRuntimeCore(ctx);
  // Discovery lists every remote tool even when workers start with only the loader.
  const server = JSON.parse(readFileSync(0, "utf8"));
  await mountMcp(ctx, [{ ...server, toolLoading: "eager" }], { strict: true });
  const tools = ctx.tools
    .getAll()
    .map((tool) => ({ name: tool.name, description: tool.description ?? "" }));
  process.stdout.write(JSON.stringify({ tools }));
} catch {
  process.stderr.write("MCP connection or tool discovery failed");
  process.exitCode = 1;
} finally {
  await ctx.fiber.dispose();
}
