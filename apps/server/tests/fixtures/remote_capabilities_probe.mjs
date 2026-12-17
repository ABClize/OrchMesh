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
const FileObservation = await load("@deepseek-ai/dsh-fs-observation-policy");
for (const execution of [undefined, false, true]) {
  const mounted = [];
  const options = new Map();
  await mountRemote(
    {
      async plugin(plugin, config) {
        mounted.push(plugin);
        options.set(plugin, config);
      },
    },
    { helper: "/fixture/helper", hash: "fixture" },
    { execution },
  );
  for (const plugin of [
    SandboxPolicyService,
    SshConnection,
    SshFileSystem,
    FileObservation,
    ToolFs,
  ])
    assert(mounted.includes(plugin));
  for (const plugin of [
    SshSubprocessRuntime,
    SshSandboxProvider,
    Bash,
    ToolBash,
  ])
    assert.equal(mounted.includes(plugin), execution === true);
  assert.deepEqual(options.get(ToolFs), {
    write: execution === true,
    edit: execution === true,
    applyPatch: false,
  });
  if (!execution)
    assert.deepEqual(
      new Set(mounted),
      new Set([
        SandboxPolicyService,
        SshConnection,
        SshFileSystem,
        FileObservation,
        ToolFs,
      ]),
    );
  else
    assert.deepEqual(options.get(ToolBash), {
      enableRunInBackground: false,
      promoteOnTimeout: false,
    });
}
process.stdout.write("remote capability boundary passed\n");
