import assert from "node:assert/strict";
import { createServer, type Server } from "node:http";
import { connect } from "node:net";
import { test } from "node:test";
import { parseCaravanConfig } from "../src/config.ts";
import { readLink } from "../src/dispatch.ts";
import { createProxiedFetch } from "../src/proxy.ts";
import { defaultRegistry } from "../src/registry.ts";
import { ARTICLE_LINK, ARTICLE_PAGE } from "./article-fixture.ts";
import { startStubProxy } from "./stub-proxy.ts";
import { guardSockets } from "./socket-guard.ts";

const NEWS_SITE_MAP = "sites:\n  - hosts: [news.test]\n    handler: defuddle\n";
const SITE_MAP_WITH_X_AND_YOUTUBE = [
  "sites:",
  "  - hosts: [x.com, twitter.com]",
  "    handler: defuddle",
  "    require: post",
  "  - hosts: [youtube.com, youtu.be]",
  "    handler: defuddle",
  "    require: transcript",
  "",
].join("\n");

test("a read of a plain http link makes its only connection to the stub proxy", async (t) => {
  const stub = await startStubProxy({
    replies: { [ARTICLE_LINK]: { body: ARTICLE_PAGE } },
  });
  t.after(() => stub.close());
  const guard = guardSockets(t, [`127.0.0.1:${stub.port}`]);
  const config = parseCaravanConfig(NEWS_SITE_MAP, defaultRegistry(), (hosts) =>
    createProxiedFetch(new URL(stub.url), { redirectHosts: hosts }),
  );

  const result = await readLink(ARTICLE_LINK, config);

  assert.match(result.text, /Recorded article sentence\./);
  assert.deepEqual(stub.seen, [`GET ${ARTICLE_LINK}`]);
  assert.deepEqual([...new Set(guard.attempted)], [`127.0.0.1:${stub.port}`]);
  assert.deepEqual(guard.refused, []);
});

// Each of these is an https link, so Caravan opens a CONNECT tunnel. The stub proxy cannot serve TLS,
// so the tunnel closes after the client's first bytes. The point is the route: every connection
// goes to the proxy, and the origin is never reached directly.
for (const link of [
  "https://x.com/example_user/article/1234567890",
  "https://x.com/example_user/status/1234567890",
  "https://www.youtube.com/watch?v=exampleVid01",
  "https://youtu.be/exampleVid01",
]) {
  test(`${link} is read through the guarded proxied fetch and makes no direct request`, async (t) => {
    const stub = await startStubProxy({ connect: "accept" });
    t.after(() => stub.close());
    const guard = guardSockets(t, [`127.0.0.1:${stub.port}`]);
    const config = parseCaravanConfig(SITE_MAP_WITH_X_AND_YOUTUBE, defaultRegistry(), (hosts) =>
      createProxiedFetch(new URL(stub.url), { redirectHosts: hosts }),
    );

    await assert.rejects(() => readLink(link, config), /through the proxy/);

    const host = new URL(link).hostname;
    assert.deepEqual(stub.seen, [`CONNECT ${host}:443`]);
    assert.deepEqual(stub.tunnelBytes, [0x16]);
    assert.deepEqual([...new Set(guard.attempted)], [`127.0.0.1:${stub.port}`]);
    assert.deepEqual(guard.refused, []);
  });
}

test("the socket guard refuses a direct connection before it opens, and records it", async (t) => {
  let accepted = 0;
  const origin: Server = createServer(() => {
    accepted += 1;
  });
  await new Promise<void>((resolve) => origin.listen(0, "127.0.0.1", resolve));
  t.after(() => new Promise<void>((resolve) => origin.close(() => resolve())));
  const port = (origin.address() as { port: number }).port;
  const guard = guardSockets(t, []);

  await assert.rejects(
    () =>
      new Promise<void>((resolve, reject) => {
        const socket = connect(port, "127.0.0.1");
        socket.once("connect", () => resolve());
        socket.once("error", reject);
      }),
    /socket guard refused 127\.0\.0\.1:/,
  );
  assert.deepEqual(guard.refused, [`127.0.0.1:${port}`]);
  assert.equal(accepted, 0);
});
