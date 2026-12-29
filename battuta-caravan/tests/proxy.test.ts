import assert from "node:assert/strict";
import { createServer } from "node:http";
import { test } from "node:test";
import { CaravanStartupError, PROXY_ENV, createProxiedFetch, readProxyUrl } from "../src/proxy.ts";
import { FAKE_PASS, FAKE_USER, startStubProxy } from "./stub-proxy.ts";
import { guardSockets } from "./socket-guard.ts";

const PAGE = "http://news.test/story";

/** A port nothing listens on: bound, read, then released. */
async function closedPort(): Promise<number> {
  const server = createServer();
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const port = (server.address() as { port: number }).port;
  await new Promise<void>((resolve) => server.close(() => resolve()));
  return port;
}

test("a missing, empty or blank proxy value stops startup and names the variable", () => {
  for (const env of [{}, { [PROXY_ENV]: "" }, { [PROXY_ENV]: "   " }]) {
    assert.throws(
      () => readProxyUrl(env),
      (error: unknown) => {
        assert.ok(error instanceof CaravanStartupError);
        assert.match(error.message, /BATTUTA_CARAVAN_PROXY_URL is required/);
        assert.match(error.message, /does not connect directly/);
        return true;
      },
    );
  }
});

test("an invalid proxy value stops startup without echoing it", () => {
  const secret = `ftp://${FAKE_USER}:${FAKE_PASS}@127.0.0.1:21`;
  for (const value of [secret, "not a url FAKEPASS", "http://"]) {
    assert.throws(
      () => readProxyUrl({ [PROXY_ENV]: value }),
      (error: unknown) => {
        assert.ok(error instanceof CaravanStartupError);
        assert.match(error.message, /BATTUTA_CARAVAN_PROXY_URL/);
        assert.doesNotMatch(error.message, /FAKEPASS/);
        return true;
      },
    );
  }
});

test("a valid http proxy value is accepted", () => {
  const url = readProxyUrl({ [PROXY_ENV]: `http://${FAKE_USER}:${FAKE_PASS}@127.0.0.1:3128` });
  assert.equal(url.hostname, "127.0.0.1");
});

test("an http link is sent to the proxy in absolute form with the proxy credentials", async (t) => {
  const stub = await startStubProxy({
    requireAuth: true,
    replies: { [PAGE]: { body: "<html><body>Recorded page</body></html>" } },
  });
  t.after(() => stub.close());
  const guard = guardSockets(t, [`127.0.0.1:${stub.port}`]);

  const response = await createProxiedFetch(new URL(stub.url))(PAGE);

  assert.equal(response.status, 200);
  assert.match(await response.text(), /Recorded page/);
  assert.deepEqual(stub.seen, [`GET ${PAGE}`]);
  assert.deepEqual(guard.refused, []);
});

test("redirects are followed through the proxy, one hop at a time", async (t) => {
  const stub = await startStubProxy({
    replies: {
      [PAGE]: { status: 302, body: "", location: "http://other.test/final" },
      "http://other.test/final": { body: "<html>Final page</html>" },
    },
  });
  t.after(() => stub.close());
  guardSockets(t, [`127.0.0.1:${stub.port}`]);

  const response = await createProxiedFetch(new URL(stub.url))(PAGE);

  assert.match(await response.text(), /Final page/);
  assert.deepEqual(stub.seen, [`GET ${PAGE}`, "GET http://other.test/final"]);
});

test("a redirect loop stops after the limit with a clear error", async (t) => {
  const stub = await startStubProxy({
    replies: { [PAGE]: { status: 302, body: "", location: PAGE } },
  });
  t.after(() => stub.close());
  guardSockets(t, [`127.0.0.1:${stub.port}`]);

  await assert.rejects(
    () => createProxiedFetch(new URL(stub.url))(PAGE),
    /Could not fetch news\.test through the proxy: more than 5 redirects/,
  );
});

test("an unreachable proxy rejects with a clear error and makes no direct request", async (t) => {
  const port = await closedPort();
  const guard = guardSockets(t, [`127.0.0.1:${port}`]);

  await assert.rejects(
    () => createProxiedFetch(new URL(`http://${FAKE_USER}:${FAKE_PASS}@127.0.0.1:${port}`))(PAGE),
    /Could not fetch news\.test through the proxy: ECONNREFUSED/,
  );
  assert.deepEqual(guard.attempted, [`127.0.0.1:${port}`]);
});

test("a proxy that refuses authentication rejects with a clear error", async (t) => {
  const stub = await startStubProxy({ requireAuth: true });
  t.after(() => stub.close());
  guardSockets(t, [`127.0.0.1:${stub.port}`]);
  const wrongProxy = new URL(`http://${FAKE_USER}:WRONG@127.0.0.1:${stub.port}`);

  await assert.rejects(
    () => createProxiedFetch(wrongProxy)(PAGE),
    /through the proxy: the proxy requires authentication \(HTTP 407\)/,
  );
});

test("https is tunnelled with CONNECT to the proxy, and TLS starts inside the tunnel", async (t) => {
  const stub = await startStubProxy({ connect: "accept" });
  t.after(() => stub.close());
  const guard = guardSockets(t, [`127.0.0.1:${stub.port}`]);

  await assert.rejects(
    () => createProxiedFetch(new URL(stub.url))("https://secure.test/story"),
    /Could not fetch secure\.test through the proxy/,
  );
  assert.deepEqual(stub.seen, ["CONNECT secure.test:443"]);
  assert.deepEqual(stub.tunnelBytes, [0x16]);
  assert.deepEqual(guard.attempted, [`127.0.0.1:${stub.port}`]);
});

test("a tunnel the proxy refuses rejects with a clear error and never reaches the origin", async (t) => {
  const stub = await startStubProxy({ connect: "refuse" });
  t.after(() => stub.close());
  const guard = guardSockets(t, [`127.0.0.1:${stub.port}`]);

  await assert.rejects(
    () => createProxiedFetch(new URL(stub.url))("https://secure.test/story"),
    /Could not fetch secure\.test through the proxy: the proxy refused the tunnel \(HTTP 403\)/,
  );
  assert.deepEqual(guard.attempted, [`127.0.0.1:${stub.port}`]);
});

test("a proxy that stays silent times out with a clear error", async (t) => {
  const stub = await startStubProxy({ silent: true });
  t.after(() => stub.close());
  guardSockets(t, [`127.0.0.1:${stub.port}`]);

  await assert.rejects(
    () => createProxiedFetch(new URL(stub.url), { timeoutMs: 50 })(PAGE),
    /Could not fetch news\.test through the proxy: no data for 50 ms/,
  );
});

test("a request with a body is refused before anything is sent", async (t) => {
  const stub = await startStubProxy();
  t.after(() => stub.close());
  const guard = guardSockets(t, [`127.0.0.1:${stub.port}`]);

  await assert.rejects(
    () => createProxiedFetch(new URL(stub.url))(PAGE, { method: "GET", body: "x" }),
    /without a body/,
  );
  assert.deepEqual(guard.attempted, []);
});
