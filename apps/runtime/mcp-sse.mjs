// Legacy HTTP+SSE uses the official v1 SDK transport. DSH's public tool factory
// keeps result validation, rich content and execution policy in the DSH runtime.
import { createHash } from "node:crypto";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { SSEClientTransport } from "@modelcontextprotocol/sdk/client/sse.js";
import { ToolListChangedNotificationSchema } from "@modelcontextprotocol/sdk/types.js";
import { createMcpToolDefinition } from "@deepseek-ai/dsh-mcp-client";

export const name = "mcp-sse";
export const inject = ["tools", "systemPrompt"];

// Match the pinned DSH public-name contract, including lossy-name hashing.
function publicName(server, raw) {
  const joined = `mcp__${server}__${raw}`;
  const normalized = joined.replace(/[^A-Za-z0-9_-]/g, "_");
  if (normalized === joined && normalized.length <= 64) return normalized;
  const hash = createHash("sha256").update(`${server}\0${raw}`).digest("hex").slice(0, 12);
  return `${normalized.slice(0, 51)}_${hash}`;
}

export async function apply(ctx, config) {
  const client = new Client({ name: "orchmesh-sse", version: "1.0.0" });
  const transport = new SSEClientTransport(new URL(config.url), {
    requestInit: { headers: config.headers },
  });
  const timeout = config.toolCallTimeoutMs ?? 60000;
  let disposed = false;
  let registrations = [];
  let instructions = "";
  let sync = Promise.resolve();
  function clear() {
    for (const dispose of registrations) dispose();
    registrations = [];
    instructions = "";
  }
  ctx.effect(() => async () => {
    disposed = true;
    clear();
    await client.close();
    await sync.catch(() => {});
  });
  client.onclose = clear;
  // Never log SDK errors, which can contain endpoint credentials.
  client.onerror = () => ctx.logger.warn(`MCP ${config.serverName}: SSE connection error`);
  ctx.systemPrompt.section({
    name: `mcp:${config.serverName}`,
    order: ctx.systemPrompt.getSectionOrder("MCP_SERVERS"),
    interpolate: false,
    text: () => instructions,
  });
  async function synchronize() {
    const tools = [];
    let cursor;
    const cursors = new Set();
    if (client.getServerCapabilities()?.tools) {
      do {
        const page = await client.listTools(cursor ? { cursor } : undefined, { timeout });
        tools.push(...page.tools);
        cursor = page.nextCursor;
        if (cursor && (cursors.has(cursor) || cursors.size >= 100))
          throw new Error("Invalid MCP tool pagination");
        cursors.add(cursor);
      } while (cursor);
    }
    client.cacheToolMetadata(tools);
    const definitions = new Map();
    for (const tool of tools) {
      const name = publicName(config.serverName, tool.name);
      if (definitions.has(name)) throw new Error("Duplicate MCP tool name");
      definitions.set(name, createMcpToolDefinition(ctx, {
        name, rawName: tool.name, description: tool.description ?? "",
        inputSchema: tool.inputSchema, outputSchema: tool.outputSchema,
        taskRequired: tool.execution?.taskSupport === "required",
        // One tools/call; cancellation and timeout belong to the SDK. No replay.
        call: (args, execution) => client.callTool(
          { name: tool.name, arguments: args }, undefined,
          { signal: execution.signal, timeout },
        ),
      }));
    }
    if (disposed) return;
    clear();
    try {
      for (const definition of definitions.values())
        registrations.push(ctx.tools.register(definition));
    } catch (error) {
      clear();
      throw error;
    }
    const text = client.getInstructions()?.trimEnd();
    if (text && Buffer.byteLength(text) <= 32768)
      instructions = `### MCP server: ${config.serverName}\n\n${text}`;
  }
  client.setNotificationHandler(ToolListChangedNotificationSchema, () => {
    sync = sync.then(synchronize).catch(() => {
      ctx.logger.warn(`MCP ${config.serverName}: SSE tool refresh failed`);
    });
  });
  let timer;
  try {
    await Promise.race([
      (async () => {
        await client.connect(transport, { timeout: 15000 });
        sync = sync.then(synchronize);
        await sync;
      })(),
      new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error("MCP SSE startup timed out")), 15000);
      }),
    ]);
  } catch {
    disposed = true;
    clear();
    await client.close();
    if (config.failOnStartupError) throw new Error("MCP SSE connection or discovery failed");
    ctx.logger.warn(`MCP ${config.serverName}: SSE unavailable`);
  } finally {
    clearTimeout(timer);
  }
}
