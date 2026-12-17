import Sessions from "@deepseek-ai/dsh-session-store";
import SessionData from "@deepseek-ai/dsh-session-data-persisted";
import Projection from "@deepseek-ai/dsh-session-projection";
import Prompt from "./task-prompt.mjs";
import Tools from "@deepseek-ai/dsh-tools";
import * as NativeRegistry from "@deepseek-ai/dsh-tool-registry-native";

export async function mountRuntimeCore(ctx) {
  for (const plugin of [SessionData, Sessions, Projection])
    await ctx.plugin(plugin).await();
  await ctx.plugin(Prompt, { includeHarnessIdentity: false }).await();
  await ctx.plugin(Tools).await();
  await ctx.plugin(NativeRegistry).await();
}
