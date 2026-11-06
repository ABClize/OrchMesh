import { readFile } from "node:fs/promises";
// Parse skill metadata and bodies using the pinned official DSH provider.
import { Context } from '@deepseek-ai/cordis';
import Skills from '@deepseek-ai/dsh-skill';
import * as Filesystem from '@deepseek-ai/dsh-skill-filesystem';
import { dirname, join, resolve } from 'node:path';
const ctx = new Context();
const directory = resolve(process.argv[2]);
const diagnostics = [];
// rc.3 reports rejected frontmatter through the public logger exporter API.
// Keep the official parser authoritative; expose only allowlisted categories,
// never its raw warning (which can contain paths or user-provided YAML).
const reasons = [
  ['missing YAML frontmatter', 'SKILL_FRONTMATTER_REQUIRED'],
  ['frontmatter requires name and description', 'SKILL_METADATA_REQUIRED'],
  ['invalid YAML frontmatter:', 'SKILL_YAML_INVALID'],
  ['invalid skill name ', 'SKILL_NAME_INVALID'],
  ['invalid invocation frontmatter:', 'SKILL_INVOCATION_INVALID'],
];
ctx.logger.exporter({
  levels: { default: 2 },
  export(record) {
    const prefix = `skill file ${join(directory, 'SKILL.md')} ignored: `;
    const message = record.args[0];
    if (record.type !== 'warn' || typeof message !== 'string' || !message.startsWith(prefix)) return;
    const reason = message.slice(prefix.length);
    const code = reasons.find(([prefix]) => reason.startsWith(prefix))?.[1];
    if (code) diagnostics.push(code);
  },
});
try {
  await ctx.plugin(Skills);
  await ctx.plugin(Filesystem, { includeDefaultRoots: false, customSkillDirs: [dirname(directory)], watch: false });
  const entries = await ctx.skills.list();
  const selected = entries.find(s => s.resourceBase?.path === directory);
  if (!selected) {
    process.stdout.write(JSON.stringify({kind: 'orchmesh.skill-validation-error', code: diagnostics[0] ?? 'SKILL_BUNDLE_INVALID'}));
    process.exitCode = 2;
  } else {
    const value = await ctx.skills.get(selected.name);
    const { name, description, content, invocation, metadata } = value;
    const raw = await readFile(join(directory, 'SKILL.md'), 'utf8');
    const unsupported = ['hooks','context','agent','allowed-tools'].filter(k => new RegExp('^' + k + ':', 'm').test(raw.split('---')[1] ?? ''));
    process.stdout.write(JSON.stringify({name, description, content, invocation, metadata, warnings: unsupported.map(k => `未映射的专属配置：${k}`)}));
  }
} finally { await ctx.fiber.dispose(); }
