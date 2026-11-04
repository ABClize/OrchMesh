// Keep the production composition and its fault probes on the same official policies.
import * as Timeout from "@deepseek-ai/dsh-tool-call-timeout-policy";
import TokenMeter from "@deepseek-ai/dsh-token-meter";
import Compaction from "@deepseek-ai/dsh-compaction-basic";
import Pruner from "@deepseek-ai/dsh-compaction-tool-result-pruner";
import * as Images from "@deepseek-ai/dsh-compaction-image-offload";
import * as Repeats from "@deepseek-ai/dsh-repeat-tool-reminder";

export function installTaskToolBudgets(scope) {
  // These official filesystem consumers forward exec.signal, but do not
  // declare their own deadlines. Scope copies preserve their native behavior.
  // Bash keeps its executor's deadline; questions and durable waits keep their
  // distinct lifecycle rather than acquiring a conflicting generic timer.
  for (const name of [
    "read",
    "write",
    "edit",
    "glob",
    "grep",
    "present",
    "skill",
  ]) {
    const tool = scope.tools.get(name);
    if (tool && tool.timeoutMs === undefined)
      scope.tools.register({ ...tool, timeoutMs: 60000 });
  }
}

export async function mountTaskPolicies(ctx, route) {
  await ctx.plugin(Timeout);
  await ctx.plugin(TokenMeter);
  await ctx.plugin(Pruner, {
    thresholdChars: 8192,
    headChars: 4096,
    tailChars: 1024,
  });
  const model = await ctx.llm.resolveModelInfo(
    route.provider ?? "project",
    route.id,
  );
  // The upstream 65K headroom is unsuitable for smaller routes. Size it from
  // the actual adapter declaration, including its reserved completion budget.
  const available =
    (model.context?.contextWindow ?? 262144) - (model.defaultMaxTokens ?? 0);
  const headroomTokens = Math.max(
    0,
    Math.min(8192, Math.floor(available / 16)),
  );
  await ctx.plugin(Compaction, {
    headroomTokens,
    maxTokens: Math.max(
      1,
      Math.min(4096, headroomTokens || Math.floor(available / 8)),
    ),
  });
  await ctx.plugin(Images);
  await ctx.plugin(Repeats, {
    thresholds: [3, 5, 8],
    argumentsPreviewChars: 500,
  });
}
