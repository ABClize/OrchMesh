// Read only the official persistence seam; never resume or repair its writer.
import { Context } from "@deepseek-ai/cordis";
import * as Jsonl from "@deepseek-ai/dsh-session-persistence-jsonl";
import { readSessionInfo } from "./task-session.mjs";

const ctx = new Context();
try {
  const [, , root, id, offsetValue, lengthValue] = process.argv;
  if (!root || !id) throw new Error("Missing Session identity");
  const offset = offsetValue === undefined ? undefined : Number(offsetValue);
  const length = lengthValue === undefined ? undefined : Number(lengthValue);
  for (const value of [offset, length])
    if (value !== undefined && (!Number.isSafeInteger(value) || value < 0))
      throw new Error("Invalid Session range");
  await ctx.plugin(Jsonl, { root, compression: "none" }).await();
  process.stdout.write(
    JSON.stringify(
      await readSessionInfo(ctx.sessionPersistence, id, { offset, length }),
    ),
  );
} catch {
  // SDK diagnostics can contain private messages and host paths.
  process.stderr.write("Native Session read failed\n");
  process.exitCode = 1;
} finally {
  await ctx.fiber.dispose();
}
