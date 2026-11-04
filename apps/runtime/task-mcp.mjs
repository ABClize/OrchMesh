// Official bridge owns MCP protocol, tool schemas, calls and connection lifecycle.
import * as Mcp from "@deepseek-ai/dsh-mcp-client";
import * as Sse from "./mcp-sse.mjs";

export async function mountMcp(ctx, servers, { strict = false } = {}) {
  await Promise.all((servers ?? []).map(async server => {
    if (!["streamable-http", "sse"].includes(server.transport))
      throw new Error("Unsupported remote MCP transport");
    await ctx.plugin(server.transport === "sse" ? Sse : Mcp, {
      ...server, failOnStartupError: strict,
      ...(strict ? { reconnect: { enabled: false } } : {}),
    }).await();
  }));
}
