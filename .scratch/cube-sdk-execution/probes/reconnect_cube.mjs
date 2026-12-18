// Point at the built entry of @cubesandbox/sdk 0.9.0 with its local undici dependency.
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import assert from "node:assert/strict";
const entry = resolve(process.argv[2]);
const { MockAgent, setGlobalDispatcher } = createRequire(entry)("undici");
const { Config, Sandbox, VERSION } = await import(pathToFileURL(entry).href);
assert.equal(VERSION, "0.9.0");
const mock = new MockAgent();
mock.disableNetConnect();
setGlobalDispatcher(mock);
const apiUrl = "http://control.invalid";
const cfg = new Config({
  apiUrl,
  apiKey: "unit-key",
  proxyScheme: "http",
  sandboxDomain: "cube.invalid",
});
const ctl = mock.get(apiUrl);
const sbid = "sandbox-test",
  domain = "cube.invalid",
  templateID = "test-template",
  stub = { sandboxID: sbid, domain, templateID, clientID: "node-A" };
const route = "/sandboxes/" + sbid;
const secret = crypto.randomUUID();
const authHeader = "cube-traffic-access-token";
const meta = {
  ...stub,
  metadata: { "om-op": "unit-A" },
  state: "running",
  volumeMounts: [{ name: "hostdir-0", path: "/workspace", readOnly: false }],
};
ctl
  .intercept({ path: "/sandboxes", method: "POST" })
  .reply(201, { ...stub, trafficAccessToken: secret });
const created = await Sandbox.create({
  template: templateID,
  config: cfg,
  network: { allowPublicTraffic: false },
});
assert.equal(created.trafficAccessToken, secret);
ctl.intercept({ path: route + "/connect", method: "POST" }).reply(200, stub);
const plain = await Sandbox.connect(sbid, { config: cfg });
assert.equal(plain.trafficAccessToken, null);
const data = mock.get("http://49983-sandbox-test.cube.invalid");
const readURL = /^\/files\?/;
function expectToken(opts, want) {
  const headers = new Headers(opts.headers);
  assert.equal(headers.get(authHeader), want);
  assert.equal(headers.get("authorization"), null);
}
data.intercept({ path: readURL }).reply(403, (opts) => {
  expectToken(opts, null);
  return "missing";
});
await assert.rejects(
  plain.files.read("/workspace/id", { user: "agent" }),
  (e) => String(e).includes("missing"),
);
const restored = new Sandbox(
  { ...stub, trafficAccessToken: created.trafficAccessToken },
  cfg,
);
ctl.intercept({ path: route }).reply(200, meta);
const current = await restored.getInfo();
assert.equal(current.metadata["om-op"], "unit-A");
assert.equal(current.sandboxID, sbid);
data.intercept({ path: readURL }).reply(200, (opts) => {
  expectToken(opts, secret);
  return "marker-A";
});
assert.equal(
  await restored.files.read("/workspace/id", { user: "agent" }),
  "marker-A",
);
for (const code of [200, 502, 503, 410, 404]) {
  ctl.intercept({ path: route }).reply(200, meta);
  data.intercept({ path: "/health" }).reply(code, (opts) => {
    expectToken(opts, secret);
    return "health";
  });
  assert.equal(await restored.isRunning(), code === 200);
}
for (const state of ["paused", "pausing"]) {
  ctl.intercept({ path: route }).reply(200, { ...meta, state });
  assert.equal(await restored.isRunning(), false);
}
ctl.intercept({ path: route }).reply(404, { message: "missing" });
assert.equal(await restored.isRunning(), false);
ctl.intercept({ path: route, method: "DELETE" }).reply(204);
assert.equal(await restored.kill(), undefined);
mock.assertNoPendingInterceptors();
await mock.close();
console.log(
  VERSION,
  "Mocked control + data: token absent from connect, 403 then 200, 8 health scenarios and void delete verified",
);
