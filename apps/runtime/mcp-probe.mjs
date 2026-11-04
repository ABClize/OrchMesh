import { readFileSync } from "node:fs";
import { Context } from "@deepseek-ai/cordis";
import Prompt from "@deepseek-ai/dsh-system-prompt";
import Tools from "@deepseek-ai/dsh-tools";
import { mountMcp } from "./task-mcp.mjs";

const ctx = new Context();
try {
  await ctx.plugin(Prompt).await();
  await ctx.plugin(Tools).await();
  await mountMcp(ctx, [JSON.parse(readFileSync(0, "utf8"))], { strict: true });
  const tools = ctx.tools.schemas().map(tool => ({ name: tool.name, description: tool.description ?? "" }));
  process.stdout.write(JSON.stringify({ tools }));
} catch {
  process.stderr.write("MCP connection or tool discovery failed");
  process.exitCode = 1;
} finally {
  await ctx.fiber.dispose();
}
