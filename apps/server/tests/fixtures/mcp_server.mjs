// Local acceptance service using the official MCP server and HTTP transport.
import { appendFileSync } from "node:fs";
import { createServer } from "node:http";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
const [runtime, requestedPort = "0", journal] = process.argv.slice(2);
const require = createRequire(`${runtime}/package.json`);
const load = name => import(pathToFileURL(require.resolve(name)));
const { McpServer } = await load("@modelcontextprotocol/server");
const { NodeStreamableHTTPServerTransport, localhostHostValidation, localhostOriginValidation } = await load("@modelcontextprotocol/node");
const { z } = await load("zod");
const { McpServer: LegacyServer } = await load("@modelcontextprotocol/sdk/server/mcp.js");
const { SSEServerTransport } = await load("@modelcontextprotocol/sdk/server/sse.js");
const validateHost = localhostHostValidation();
const validateOrigin = localhostOriginValidation();
let calls = 0;
let sseGet = 0;
let ssePost = 0;
const sseSessions = new Map();
function register(server) {
  server.registerTool("get_marker", { description:"Return the server's MCP_AUTOLOAD_OK marker for the labeled OrchMesh acceptance request.", inputSchema:z.object({}) }, async () => {
    calls++;
    if (journal) appendFileSync(journal, "effect\n", { flush: true });
    return {content:[{type:"text",text:`MCP_AUTOLOAD_OK calls=${calls}`} ]};
  });
}
const app = createServer(async (request, response) => {
  if (!validateHost(request, response) || !validateOrigin(request, response)) return;
  const url = new URL(request.url, "http://localhost");
  if (url.pathname === "/stats") {
    response.setHeader("content-type", "application/json"); response.end(JSON.stringify({calls,sseGet,ssePost,sessions:sseSessions.size})); return;
  }
  if (["/auth", "/sse-auth", "/sse-messages-auth"].includes(url.pathname) && (request.headers.authorization !== "Bearer local-mcp-acceptance-token" || request.headers["x-acceptance-key"] !== "header-proof")) {
    response.writeHead(401); response.end(); return;
  }
  if (["/sse", "/sse-auth"].includes(url.pathname)) {
    if(request.method !== "GET") {response.writeHead(405);response.end();return;}
    sseGet++;
    const server = new LegacyServer({name:"orchmesh-sse-acceptance",version:"1.0.0"});
    register(server);
    const endpoint=url.pathname === "/sse-auth" ? "/sse-messages-auth" : "/sse-messages";
    const transport = new SSEServerTransport(endpoint,response);
    sseSessions.set(transport.sessionId,transport);
    response.on("close",()=>{sseSessions.delete(transport.sessionId);void server.close();});
    await server.connect(transport);
    return;
  }
  if (["/sse-messages", "/sse-messages-auth"].includes(url.pathname)) {
    const transport=sseSessions.get(url.searchParams.get("sessionId"));
    if(!transport) {response.writeHead(404);response.end();return;}
    ssePost++;
    await transport.handlePostMessage(request,response);
    return;
  }
  if (!["/mcp", "/auth"].includes(url.pathname)) {response.writeHead(404);response.end();return;}
  const server = new McpServer({name:"orchmesh-acceptance",version:"1.0.0"});
  register(server);
  const transport = new NodeStreamableHTTPServerTransport({sessionIdGenerator:undefined});
  response.on("close", () => {void transport.close(); void server.close();});
  try { await server.connect(transport); await transport.handleRequest(request,response); }
  catch { if(!response.headersSent) response.writeHead(500); response.end(); }
});
app.listen(Number(requestedPort), "127.0.0.1", () => {process.stdout.write(JSON.stringify({url:`http://127.0.0.1:${app.address().port}/mcp`})+"\n");});
