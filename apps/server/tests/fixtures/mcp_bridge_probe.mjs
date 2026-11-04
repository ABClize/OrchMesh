import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
const [runtime, url, transport = "streamable-http"] = process.argv.slice(2);
const require = createRequire(`${runtime}/package.json`);
const load = name => import(pathToFileURL(require.resolve(name)));
const { Context } = await load("@deepseek-ai/cordis");
const { default: Prompt } = await load("@deepseek-ai/dsh-system-prompt");
const { default: Tools } = await load("@deepseek-ai/dsh-tools");
const { mountMcp } = await import(pathToFileURL(`${runtime}/task-mcp.mjs`));
const ctx = new Context();
try {
  await ctx.plugin(Prompt).await(); await ctx.plugin(Tools).await();
  await mountMcp(ctx,[{serverName:"acceptance",transport,url}],{strict:true});
  const schemas=ctx.tools.schemas();
  const result=await ctx.tools.execute({callId:"acceptance-call",name:"mcp__acceptance__get_marker",arguments:{},signal:new AbortController().signal});
  process.stdout.write(JSON.stringify({schemas,result}));
} finally { await ctx.fiber.dispose(); }
