// Official spill policy/storage, with task-authorized opaque retrieval handles.
import { randomUUID } from "node:crypto";
import { constants } from "node:fs";
import { open } from "node:fs/promises";
import { relative, join } from "node:path";
import LocalSpillStore from "@deepseek-ai/dsh-spill-local";
import { SpillLocator } from "@deepseek-ai/dsh-spill";
import * as SpillPolicy from "@deepseek-ai/dsh-spill-policy";
import { appendPluginRecord } from "@deepseek-ai/dsh-session-store";
import { defineTool } from "@deepseek-ai/dsh-tools";

const RECORD = "plugin:orchmesh/tool-output";
const HANDLE = /^tool-output:[0-9a-f-]{36}$/;
const FILE = /^session-[0-9a-f]{12}\/[0-9a-f]{12}-[A-Za-z0-9._~-]+$/;

class TaskOutputStore extends LocalSpillStore {
  static inject = ["sessions"];
  grants = new Map();
  session;

  attach(session, events) {
    this.session = session;
    // Only trusted plugin records grant access. User/MCP text containing a
    // locator cannot grant access. Official frozen forks carry these records.
    for (const event of events) {
      const data = event.data;
      if (
        event.type === RECORD &&
        HANDLE.test(data?.locator) &&
        FILE.test(data?.file)
      )
        this.grants.set(data.locator, data);
    }
  }

  async saveText(input) {
    if (!this.session || input.owner.sessionId !== this.session.id)
      throw new Error("Tool output has no authorized Session");
    const saved = await super.saveText(input);
    const grant = {
      locator: `tool-output:${randomUUID()}`,
      file: relative(this.root, saved.locator),
      bytes: saved.bytes,
    };
    if (!FILE.test(grant.file))
      throw new Error("Invalid spill storage identity");
    appendPluginRecord(this.session, RECORD, grant);
    if (!(await this.ctx.sessions.flush(this.session)))
      throw new Error("Tool output grant was not persisted");
    this.grants.set(grant.locator, grant);
    return {
      locator: SpillLocator(grant.locator),
      bytes: grant.bytes,
      retrievalHint:
        "Use read_tool_output with this locator and offset_bytes/limit_bytes; continue at next_offset_bytes.",
    };
  }

  async read(locator, offset, limit, signal) {
    if (
      !Number.isSafeInteger(offset) ||
      offset < 0 ||
      !Number.isSafeInteger(limit) ||
      limit < 16 ||
      limit > 16384
    )
      throw new Error(
        "Invalid output page: offset >= 0, limit 16..16384 bytes",
      );
    const grant = this.grants.get(locator);
    if (!grant) throw new Error("Tool output is unavailable in this Session");
    signal?.throwIfAborted();
    const file = await open(
      join(this.root, grant.file),
      constants.O_RDONLY | constants.O_NOFOLLOW,
    );
    try {
      const stat = await file.stat();
      if (!stat.isFile() || stat.size !== grant.bytes)
        throw new Error("Tool output identity changed");
      const buffer = Buffer.alloc(
        Math.min(limit, Math.max(0, stat.size - offset)),
      );
      const { bytesRead } = await file.read(buffer, 0, buffer.length, offset);
      signal?.throwIfAborted();
      let end = bytesRead;
      // Natural pagination boundaries never split an encoded code point.
      for (let trim = 0; trim < 4 && end > 0; trim++, end--) {
        try {
          new TextDecoder("utf-8", { fatal: true }).decode(
            buffer.subarray(0, end),
          );
          break;
        } catch {
          /* retain the incomplete suffix for the next page */
        }
      }
      return {
        content: buffer.toString("utf8", 0, end),
        bytes: stat.size,
        next_offset_bytes: offset + end,
        complete: offset + end >= stat.size,
      };
    } finally {
      await file.close();
    }
  }
}

export async function mountTaskOutput(ctx, root) {
  const fork = await ctx.plugin(TaskOutputStore, {
    root,
    cleanupPeriodDays: 0,
  });
  await fork.await();
  await ctx.plugin(SpillPolicy, { maxInlineTokens: 12500 });
  // The official question projection parses this JSON from the persisted tool
  // message. Its accepted structured value must remain whole, including a long
  // free-text answer. A downstream veto/content policy still takes precedence.
  ctx.on("tools/post-execute", async (exec, result, next) => {
    const decision = await next();
    if (
      exec.name === "ask_user_question" &&
      !result.isError &&
      decision.kind === "accept" &&
      !Object.hasOwn(decision, "content") &&
      !Object.hasOwn(decision, "value")
    )
      return { ...decision, value: result.value };
    return decision;
  });
  ctx.tools.register(
    defineTool({
      name: "read_tool_output",
      description:
        "Read a page of a saved tool result authorized in this Session. Copy its opaque locator, never a filesystem path. Continue at next_offset_bytes until complete is true.",
      parameters: {
        locator: { type: "string", required: true },
        offset_bytes: {
          type: "integer",
          description:
            "Byte offset, at least zero; defaults to 0. Copy next_offset_bytes from the previous page.",
        },
        limit_bytes: {
          type: "integer",
          description: "Page size, 16..16384 bytes; defaults to 8192.",
        },
      },
      timeoutMs: 10000,
      output: {
        schema: { type: "string" },
        render: (_args, value) => [{ type: "text", text: value }],
      },
      async execute(args, exec) {
        return JSON.stringify(
          await ctx.spillStore.read(
            args.locator,
            args.offset_bytes ?? 0,
            args.limit_bytes ?? 8192,
            exec.signal,
          ),
        );
      },
    }),
  );
  return ctx.spillStore;
}
