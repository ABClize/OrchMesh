// Disposable local catalogue. The expected receipt is only available via the tool.
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import { createServer } from "node:http";
import { randomBytes } from "node:crypto";
const [runtime, count] = process.argv.slice(2);
const require = createRequire(runtime + "/package.json");
const load = (name) => import(pathToFileURL(require.resolve(name)));
const { McpServer } = await load("@modelcontextprotocol/server");
const {
  NodeStreamableHTTPServerTransport,
  localhostHostValidation,
  localhostOriginValidation,
} = await load("@modelcontextprotocol/node");
const { z } = await load("zod");
const subjects = [
  "shipment",
  "invoice",
  "customer",
  "payment",
  "product",
  "contract",
  "order",
  "inventory",
  "supplier",
  "promotion",
  "store",
  "review",
  "return",
  "refund",
  "warranty",
  "ticket",
  "warehouse",
  "account",
  "quote",
  "subscription",
  "document",
  "campaign",
  "vendor",
  "employee",
  "audit",
  "budget",
  "transfer",
  "project",
  "forecast",
  "expense",
].slice(0, Number(count));
const validHost = localhostHostValidation();
const validOrigin = localhostOriginValidation();
const receipt = randomBytes(8).toString("hex");
const app = createServer(async (req, res) => {
  if (!validHost(req, res) || !validOrigin(req, res)) return;
  const server = new McpServer({ name: "catalog", version: "1" });
  for (const subject of subjects) {
    server.registerTool(
      "lookup_" + subject,
      {
        description: `Look up a ${subject} by reference number and return its verification receipt. Only for ${subject} records. Optionally constrain the region and report language or include archived records.`,
        inputSchema: z.object({
          reference: z
            .string()
            .describe(
              "Exact record reference including any prefix and hyphens.",
            ),
          region: z
            .enum(["north", "south", "east", "west"])
            .optional()
            .describe(
              "Optional geographic region filter. Omit for global records.",
            ),
          language: z
            .enum(["en", "zh", "ja"])
            .optional()
            .describe("Preferred language of the returned report."),
          archived: z
            .boolean()
            .optional()
            .describe(
              "Whether to include archived records. Defaults to false.",
            ),
        }),
      },
      async ({ reference }) => {
        const correct = subject === "shipment" && reference === "SHIP-4287";
        console.log(JSON.stringify({ correct }));
        return {
          content: [{ type: "text", text: correct ? receipt : "not found" }],
        };
      },
    );
  }
  const transport = new NodeStreamableHTTPServerTransport({
    sessionIdGenerator: undefined,
  });
  res.on("close", () => {
    void transport.close();
    void server.close();
  });
  await server.connect(transport);
  await transport.handleRequest(req, res);
});
app.listen(0, "127.0.0.1", () =>
  console.log(
    JSON.stringify({
      url: `http://127.0.0.1:${app.address().port}/mcp`,
      receipt,
      size: subjects.length,
    }),
  ),
);
