import assert from "node:assert/strict";
import { createServer } from "node:http";
import { test } from "node:test";
import {
  CaravanStartupError,
  PROXY_ENV,
  createProxiedFetch,
  createProxiedFetchForTests,
  readProxyUrl,
} from "../src/proxy.ts";
import { makeTestOrigin } from "./origin-tls.ts";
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

  const response = await createProxiedFetch(new URL(stub.url), {
    redirectHosts: ["other.test"],
  })(PAGE);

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

test(
  "a proxy that answers CONNECT and then stays silent times out during the TLS handshake",
  { timeout: 5000 },
  async (t) => {
    const stub = await startStubProxy({ connect: "stall" });
    t.after(() => stub.close());

    await assert.rejects(
      () => createProxiedFetch(new URL(stub.url), { timeoutMs: 50 })("https://secure.test/story"),
      /Could not fetch secure\.test through the proxy: no data for 50 ms/,
    );
  },
);

// Hand-written YouTube caption shape, as Defuddle reads it: an empty caption page, a player POST
// with a JSON body that lists caption tracks, then the caption file. Run over plain http and over
// https, where the stub reads the requests inside a TLS tunnel.
const YT_CAPTION_XML = `<?xml version="1.0" encoding="utf-8" ?><transcript><text start="0" dur="2">Recorded transcript line one.</text></transcript>`;
const youtubeOrigin = makeTestOrigin("www.youtube.com");

for (const scheme of ["http", "https"] as const) {
  const YT_CAPTION_PAGE = `${scheme}://www.youtube.com/api/timedtext?v=exampleVid01&lang=en`;
  const YT_PLAYER = `${scheme}://www.youtube.com/youtubei/v1/player?prettyPrint=false`;
  const YT_CAPTION_FILE = `${scheme}://www.youtube.com/api/timedtext?v=exampleVid01&lang=en&fmt=srv3`;

  test(`Defuddle's YouTube caption shape works through the proxy over ${scheme}: empty caption page, player POST, caption file`, async (t) => {
    const playerBody = JSON.stringify({
      context: { client: { clientName: "IOS", clientVersion: "20.10.3" } },
      videoId: "exampleVid01",
    });
    const stub = await startStubProxy({
      terminateTls: youtubeOrigin,
      replies: {
        [YT_CAPTION_PAGE]: { type: "text/xml; charset=utf-8", body: "" },
        [YT_PLAYER]: {
          type: "application/json",
          body: JSON.stringify({
            captions: {
              playerCaptionsTracklistRenderer: {
                captionTracks: [{ baseUrl: YT_CAPTION_FILE, languageCode: "en" }],
              },
            },
          }),
        },
        [YT_CAPTION_FILE]: { type: "text/xml; charset=utf-8", body: YT_CAPTION_XML },
      },
    });
    t.after(() => stub.close());
    const guard = guardSockets(t, [`127.0.0.1:${stub.port}`]);
    const fetch = createProxiedFetchForTests(new URL(stub.url), { testOnlyCa: youtubeOrigin.cert });

    const page = await fetch(YT_CAPTION_PAGE);
    assert.equal(page.status, 200);
    assert.equal(await page.text(), "");

    const player = await fetch(YT_PLAYER, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: AbortSignal.timeout(4000),
      body: playerBody,
    });
    assert.equal(player.status, 200);
    const tracks = (await player.json()).captions.playerCaptionsTracklistRenderer.captionTracks;
    assert.equal(tracks[0].baseUrl, YT_CAPTION_FILE);

    const captions = await fetch(tracks[0].baseUrl);
    assert.match(await captions.text(), /Recorded transcript line one\./);

    // Over https each request opens its own CONNECT tunnel, so each one is preceded by a CONNECT.
    const exchange = (method: string, url: string) =>
      scheme === "https"
        ? ["CONNECT www.youtube.com:443", `${method} ${url}`]
        : [`${method} ${url}`];
    assert.deepEqual(stub.seen, [
      ...exchange("GET", YT_CAPTION_PAGE),
      ...exchange("POST", YT_PLAYER),
      ...exchange("GET", YT_CAPTION_FILE),
    ]);
    assert.deepEqual(stub.bodies, ["", playerBody, ""]);
    assert.deepEqual(guard.refused, []);
  });
}

test("only GET, HEAD and POST are sent, and only POST carries a body, as a string", async (t) => {
  const stub = await startStubProxy();
  t.after(() => stub.close());
  const guard = guardSockets(t, [`127.0.0.1:${stub.port}`]);
  const fetch = createProxiedFetch(new URL(stub.url));
  const refused: Array<[RequestInit, RegExp]> = [
    [{ method: "PUT" }, /sends only GET, HEAD and POST requests, not PUT/],
    [{ method: "GET", body: "x" }, /sends a request body only with POST/],
    [{ method: "HEAD", body: "x" }, /sends a request body only with POST/],
    [{ method: "POST", body: new Uint8Array([1]) }, /sends only string request bodies/],
  ];

  for (const [init, expected] of refused) {
    await assert.rejects(() => fetch(PAGE, init), expected);
  }
  assert.deepEqual(guard.attempted, []);
  assert.deepEqual(stub.seen, []);
});

test("a POST answered with a redirect is an error that is not followed, and its body is not resent", async (t) => {
  const stub = await startStubProxy({
    replies: {
      "http://news.test/submit": { status: 303, body: "", location: "http://other.test/done" },
      "http://other.test/done": { body: "<html>Done</html>" },
    },
  });
  t.after(() => stub.close());
  guardSockets(t, [`127.0.0.1:${stub.port}`]);

  await assert.rejects(
    () =>
      createProxiedFetch(new URL(stub.url), { redirectHosts: ["other.test"] })(
        "http://news.test/submit",
        { method: "POST", body: "payload" },
      ),
    /Could not fetch news\.test through the proxy: a redirect \(HTTP 303\) to a POST is not followed/,
  );
  assert.deepEqual(stub.seen, ["POST http://news.test/submit"]);
  assert.deepEqual(stub.bodies, ["payload"]);
});

test("a POST to an https origin is tunnelled like a GET, not refused for its method", async (t) => {
  const stub = await startStubProxy({ connect: "accept" });
  t.after(() => stub.close());
  const guard = guardSockets(t, [`127.0.0.1:${stub.port}`]);

  await assert.rejects(
    () =>
      createProxiedFetch(new URL(stub.url))(
        "https://www.youtube.com/youtubei/v1/player?prettyPrint=false",
        { method: "POST", body: "{}" },
      ),
    /Could not fetch www\.youtube\.com through the proxy/,
  );
  assert.deepEqual(stub.seen, ["CONNECT www.youtube.com:443"]);
  assert.deepEqual(stub.tunnelBytes, [0x16]);
  assert.deepEqual(guard.attempted, [`127.0.0.1:${stub.port}`]);
});

// A redirect may reach the request's own host, its subdomains, or a host its site entry lists.
const FOLLOWED_HOPS: Array<[origin: string, listed: string[], hop: string]> = [
  ["twitter.com", ["x.com", "twitter.com"], "x.com"],
  ["youtu.be", ["youtube.com", "youtu.be"], "www.youtube.com"],
  ["news.test", [], "www.news.test"],
];

for (const [origin, listed, hop] of FOLLOWED_HOPS) {
  test(`a redirect from ${origin} to ${hop} is followed`, async (t) => {
    const stub = await startStubProxy({
      replies: {
        [`http://${origin}/story`]: { status: 302, body: "", location: `http://${hop}/final` },
        [`http://${hop}/final`]: { body: "<html>Final page</html>" },
      },
    });
    t.after(() => stub.close());
    const guard = guardSockets(t, [`127.0.0.1:${stub.port}`]);

    const response = await createProxiedFetch(new URL(stub.url), { redirectHosts: listed })(
      `http://${origin}/story`,
    );

    assert.match(await response.text(), /Final page/);
    assert.deepEqual(stub.seen, [`GET http://${origin}/story`, `GET http://${hop}/final`]);
    assert.deepEqual(guard.refused, []);
  });
}

// Unlisted hops and lookalikes of a listed host are refused before any request is sent to them.
const REFUSED_HOPS: Array<[origin: string, listed: string[], hop: string]> = [
  ["news.test", [], "evil.test"],
  ["twitter.com", ["x.com", "twitter.com"], "notx.com"],
  ["twitter.com", ["x.com", "twitter.com"], "x.com.evil.test"],
  ["youtu.be", ["youtube.com", "youtu.be"], "www.youtube.com.evil.test"],
];

for (const [origin, listed, hop] of REFUSED_HOPS) {
  test(`a redirect from ${origin} to unlisted ${hop} is refused and never requested`, async (t) => {
    const stub = await startStubProxy({
      replies: {
        [`http://${origin}/story`]: { status: 302, body: "", location: `http://${hop}/final` },
        [`http://${hop}/final`]: { body: "<html>Must not be read</html>" },
      },
    });
    t.after(() => stub.close());
    const guard = guardSockets(t, [`127.0.0.1:${stub.port}`]);

    await assert.rejects(
      () =>
        createProxiedFetch(new URL(stub.url), { redirectHosts: listed })(`http://${origin}/story`),
      (error: unknown) => {
        assert.ok(error instanceof Error);
        assert.equal(
          error.message,
          `Could not fetch ${origin} through the proxy: a redirect to ${hop} is not listed for this site`,
        );
        return true;
      },
    );
    assert.deepEqual(stub.seen, [`GET http://${origin}/story`]);
    assert.deepEqual(guard.attempted, [`127.0.0.1:${stub.port}`]);
  });
}

test("a request whose signal is already aborted is refused before any connection", async (t) => {
  const stub = await startStubProxy();
  t.after(() => stub.close());
  const guard = guardSockets(t, [`127.0.0.1:${stub.port}`]);
  const controller = new AbortController();
  controller.abort();

  await assert.rejects(
    () => createProxiedFetch(new URL(stub.url))(PAGE, { signal: controller.signal }),
    /Could not fetch news\.test through the proxy: the request was aborted/,
  );
  assert.deepEqual(guard.attempted, []);
});

test("an abort while the proxy stays silent rejects with a clear error, not the silence timeout", async (t) => {
  const stub = await startStubProxy({ silent: true });
  t.after(() => stub.close());
  guardSockets(t, [`127.0.0.1:${stub.port}`]);

  await assert.rejects(
    () => createProxiedFetch(new URL(stub.url))(PAGE, { signal: AbortSignal.timeout(50) }),
    /Could not fetch news\.test through the proxy: the request was aborted/,
  );
});

test("an abort while the response body is still arriving makes reading it reject", async (t) => {
  const stub = await startStubProxy({
    replies: { [PAGE]: { body: "<html>Partly</html>", stall: true } },
  });
  t.after(() => stub.close());
  guardSockets(t, [`127.0.0.1:${stub.port}`]);
  const controller = new AbortController();

  const response = await createProxiedFetch(new URL(stub.url))(PAGE, {
    signal: controller.signal,
  });
  controller.abort();

  await assert.rejects(
    () => response.text(),
    /Could not fetch news\.test through the proxy: the request was aborted/,
  );
});

test("an abort while the CONNECT tunnel is pending rejects with a clear error", async (t) => {
  const stub = await startStubProxy({ connect: "silent" });
  t.after(() => stub.close());
  guardSockets(t, [`127.0.0.1:${stub.port}`]);

  await assert.rejects(
    () =>
      createProxiedFetch(new URL(stub.url))("https://secure.test/story", {
        signal: AbortSignal.timeout(50),
      }),
    /Could not fetch secure\.test through the proxy: the request was aborted/,
  );
  assert.deepEqual(stub.seen, ["CONNECT secure.test:443"]);
});
