// Exercise the production composition's capability boundary without an SSH connection.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
const [runtime] = process.argv.slice(2);
const require = createRequire(`${runtime}/package.json`);
const load = (name) => import(pathToFileURL(require.resolve(name)));
const { mountRemote } = await import(
  pathToFileURL(`${runtime}/task-remote.mjs`)
);
const { SandboxPolicyService } = await load("@deepseek-ai/dsh-sandbox-policy");
const { SshConnection } = await load("@deepseek-ai/dsh-ssh");
const { SshFileSystem } = await load("@deepseek-ai/dsh-fs-ssh");
const { SshSubprocessRuntime } = await load("@deepseek-ai/dsh-subprocess-ssh");
const { SshSandboxProvider } = await load("@deepseek-ai/dsh-sandbox-ssh");
const { default: Bash } = await load("@deepseek-ai/dsh-bash-sandbox");
const ToolBash = await load("@deepseek-ai/dsh-tool-bash");
const ToolFs = await load("@deepseek-ai/dsh-tool-fs");
for (const execution of [undefined, false, true]) {
  const mounted = [];
  await mountRemote(
    {
      async plugin(plugin) {
        mounted.push(plugin);
      },
    },
    { helper: "/fixture/helper", hash: "fixture" },
    { execution },
  );
  for (const plugin of [SandboxPolicyService, SshConnection, SshFileSystem])
    assert(mounted.includes(plugin));
  for (const plugin of [
    SshSubprocessRuntime,
    SshSandboxProvider,
    Bash,
    ToolBash,
    ToolFs,
  ])
    assert.equal(mounted.includes(plugin), execution === true);
  if (!execution) assert.equal(mounted.length, 3);
}
process.stdout.write("remote capability boundary passed\n");
