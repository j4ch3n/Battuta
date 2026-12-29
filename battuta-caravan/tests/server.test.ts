import assert from "node:assert/strict";
import { request, type Server } from "node:http";
import { isIP } from "node:net";
import { test, type TestContext } from "node:test";
import { parseCaravanConfig } from "../src/config.ts";
import { readLink } from "../src/dispatch.ts";
import type { CaravanFetch, HandlerFactory, SiteHandler } from "../src/handler.ts";
import { createProxiedFetch } from "../src/proxy.ts";
import { createRedactor, REDACTED } from "../src/redact.ts";
import { createCaravanServer, LISTEN_HOST, LISTEN_PORT, listenOnLoopback } from "../src/server.ts";
import { FAKE_PASS, FAKE_USER } from "./stub-proxy.ts";

async function startServer(t: TestContext, server: Server): Promise<number> {
  await listenOnLoopback(server, 0);
  t.after(() => new Promise<void>((resolve) => server.close(() => resolve())));
  return (server.address() as { port: number }).port;
}

function post(
  port: number,
  path: string,
  body: string,
  method = "POST",
): Promise<{ status: number; text: string }> {
  return new Promise((resolve, reject) => {
    const req = request({ host: "127.0.0.1", port, path, method }, (res) => {
      let text = "";
      res.setEncoding("utf8");
      res.on("data", (chunk: string) => {
        text += chunk;
      });
      res.on("end", () => resolve({ status: res.statusCode ?? 0, text }));
    });
    req.on("error", reject);
    req.end(body);
  });
}

test("the listener is fixed to loopback on port 8909", () => {
  assert.equal(LISTEN_PORT, 8909);
  assert.equal(LISTEN_HOST, "127.0.0.1");
  assert.equal(isIP(LISTEN_HOST), 4);
  assert.ok(LISTEN_HOST.startsWith("127."));
});

test("an injected port binds the listener to 127.0.0.1 and never to all interfaces", async (t) => {
  const server = createCaravanServer({
    read: async () => ({ title: "", text: "" }),
    redact: (text) => text,
    log: () => {},
  });
  await listenOnLoopback(server, 0);
  t.after(() => new Promise<void>((resolve) => server.close(() => resolve())));

  const address = server.address() as { address: string; port: number };
  assert.equal(address.address, LISTEN_HOST);
  assert.notEqual(address.address, "0.0.0.0");
  assert.notEqual(address.address, "::");
});

test("POST /read returns the title and text the read produced", async (t) => {
  const server = createCaravanServer({
    read: async (link) => ({ title: "Recorded title", text: `text of ${link}` }),
    redact: (text) => text,
    log: () => {},
  });
  const port = await startServer(t, server);

  const response = await post(port, "/read", JSON.stringify({ url: "https://x.com/a" }));

  assert.equal(response.status, 200);
  assert.deepEqual(JSON.parse(response.text), {
    title: "Recorded title",
    text: "text of https://x.com/a",
  });
});

for (const [name, method, path, body, status] of [
  ["a body that is not JSON", "POST", "/read", "not json", 400],
  ["a body without a url", "POST", "/read", "{}", 400],
  ["a url that is not a string", "POST", "/read", '{"url":3}', 400],
  ["a GET request", "GET", "/read", "", 405],
  ["another path", "POST", "/other", "{}", 404],
] as const) {
  test(`${name} is answered ${status} and no read runs`, async (t) => {
    let reads = 0;
    const server = createCaravanServer({
      read: async () => {
        reads += 1;
        return { title: "", text: "" };
      },
      redact: (text) => text,
      log: () => {},
    });
    const port = await startServer(t, server);

    const response = await post(port, path, body, method);

    assert.equal(response.status, status);
    assert.equal(reads, 0);
  });
}

test("an injected-fetch error that carries the proxy credentials is redacted in the log and the response", async (t) => {
  const proxyUrl = new URL(`http://${FAKE_USER}:${FAKE_PASS}@127.0.0.1:3128`);
  const leakyFetch: CaravanFetch = async () => {
    throw new Error(`upstream rejected ${proxyUrl.href} with ${FAKE_PASS}`);
  };
  const registry = new Map<string, HandlerFactory<SiteHandler>>([
    ["leaky-handler", (deps) => createProxiedHandler(deps.fetch)],
  ]);
  const config = parseCaravanConfig(
    "sites:\n  - hosts: [leak.test]\n    handler: leaky-handler\n",
    registry,
    () => leakyFetch,
  );
  const logged: string[] = [];
  const server = createCaravanServer({
    read: (link) => readLink(link, config),
    redact: createRedactor([proxyUrl]),
    log: (line) => logged.push(line),
  });
  const port = await startServer(t, server);

  const response = await post(port, "/read", JSON.stringify({ url: "https://leak.test/a" }));

  assert.equal(response.status, 502);
  assert.equal(logged.length, 1);
  for (const text of [response.text, ...logged]) {
    assert.doesNotMatch(text, /FAKEPASS/);
    assert.doesNotMatch(text, /user:/);
    assert.ok(text.includes(REDACTED));
  }
});

test("a read through the proxied fetch never leaks the proxy value into a read failure", async (t) => {
  const proxyUrl = new URL(`http://${FAKE_USER}:${FAKE_PASS}@127.0.0.1:1`);
  const config = parseCaravanConfig(
    "sites:\n  - hosts: [closed.test]\n    handler: fetching-handler\n",
    new Map<string, HandlerFactory<SiteHandler>>([
      ["fetching-handler", (deps) => createProxiedHandler(deps.fetch)],
    ]),
    (hosts) => createProxiedFetch(proxyUrl, { timeoutMs: 1000, redirectHosts: hosts }),
  );
  const logged: string[] = [];
  const server = createCaravanServer({
    read: (link) => readLink(link, config),
    redact: createRedactor([proxyUrl]),
    log: (line) => logged.push(line),
  });
  const port = await startServer(t, server);

  const response = await post(port, "/read", JSON.stringify({ url: "https://closed.test/a" }));

  assert.equal(response.status, 502);
  assert.match(response.text, /through the proxy/);
  for (const text of [response.text, ...logged]) {
    assert.doesNotMatch(text, /FAKEPASS/);
  }
});

/** A handler that performs one read through the injected fetch, so the proxied path is exercised. */
function createProxiedHandler(fetch: CaravanFetch): SiteHandler {
  return {
    read: async (link) => {
      await fetch(link);
      return { title: "", text: "" };
    },
  };
}
