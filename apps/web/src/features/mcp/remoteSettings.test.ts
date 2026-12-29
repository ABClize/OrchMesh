import { expect, test } from "vitest";
import { remoteSettings } from "./remoteSettings";

test("imports one remote connection and never silently drops settings", () => {
  const config = {
    url: "https://example.test/mcp",
    type: "http",
    headers: { "X-Dept": "north" },
  };
  expect(
    remoteSettings(JSON.stringify({ mcpServers: { warehouse: config } })),
  ).toEqual({
    name: "warehouse",
    url: config.url,
    transport: "streamable-http",
    headers: JSON.stringify(config.headers, null, 2),
    token: "",
  });
  expect(
    remoteSettings(
      JSON.stringify({ name: "old", url: config.url, transport: "sse" }),
    ).transport,
  ).toBe("sse");
  for (const bad of [
    null,
    { mcpServers: { a: config, b: config } },
    { ...config, env: {} },
    { ...config, command: "local" },
    { ...config, type: "stdio" },
    { ...config, headers: { foo: 22 } },
    { ...config, url: "file:///tmp/test" },
    { ...config, url: "https://user:password@example.test/" },
  ]) {
    expect(() => remoteSettings(JSON.stringify(bad))).toThrow(/连接/);
  }
});
