import { SandboxPolicyService } from "@deepseek-ai/dsh-sandbox-policy";
import { SshConnection } from "@deepseek-ai/dsh-ssh";
import { SshFileSystem } from "@deepseek-ai/dsh-fs-ssh";
import { SshSubprocessRuntime } from "@deepseek-ai/dsh-subprocess-ssh";
import { SshSandboxProvider } from "@deepseek-ai/dsh-sandbox-ssh";
import Bash from "@deepseek-ai/dsh-bash-sandbox";
import { ShellEnvRegistry } from "@deepseek-ai/dsh-shell-env";
import * as ToolBash from "@deepseek-ai/dsh-tool-bash";
import * as ToolFs from "@deepseek-ai/dsh-tool-fs";
import * as Search from "@deepseek-ai/dsh-tool-fs-search";
import * as Present from "@deepseek-ai/dsh-tool-present";
import * as FileObservation from "@deepseek-ai/dsh-fs-observation-policy";
export async function mountRemote(ctx, remote, { execution = false } = {}) {
  await ctx.plugin(SandboxPolicyService, {
    mode: "workspace-write",
    workspaceRoot: "/workspace",
  });
  await ctx.plugin(SshConnection, {
    host: "task",
    launch: { kind: "node-script", node: "/usr/local/bin/node" },
    helper: remote.helper,
    helperHash: remote.hash,
    workspace: "/workspace",
    leaseMs: 5000,
  });
  await ctx.plugin(SshFileSystem);
  await ctx.plugin(FileObservation);
  // Bound Skills include reference files and scripts that can be inspected
  // before execution is enabled. Keep mutations behind the execution boundary.
  await ctx.plugin(ToolFs, {
    write: execution,
    edit: execution,
    applyPatch: false,
  });
  if (!execution) return;
  for (const plugin of [SshSubprocessRuntime, SshSandboxProvider])
    await ctx.plugin(plugin);
  await ctx.plugin(Bash, { cwd: "/workspace" });
  await ctx.plugin(ShellEnvRegistry);
  // Task workers are disposable; uncollected in-process jobs cannot outlive
  // them. Keep background promotion off until Task-owned job collection exists.
  await ctx.plugin(ToolBash, {
    enableRunInBackground: false,
    promoteOnTimeout: false,
  });
  await ctx.plugin(Present);
  await ctx.plugin(Search, { sampleOverCapGlobResults: false });
}
