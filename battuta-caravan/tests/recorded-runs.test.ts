import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { request, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { fileURLToPath } from "node:url";
import { test, type TestContext } from "node:test";
import { loadCaravanConfig } from "../src/config.ts";
import { readLink } from "../src/dispatch.ts";
import { createProxiedFetchForTests } from "../src/proxy.ts";
import { defaultRegistry } from "../src/registry.ts";
import { createRedactor } from "../src/redact.ts";
import { createCaravanServer, listenOnLoopback } from "../src/server.ts";
import { makeTestOrigin } from "./origin-tls.ts";
import { guardSockets } from "./socket-guard.ts";
import { FAKE_PASS, startStubProxy, type RecordedReply } from "./stub-proxy.ts";

/**
 * Recorded runs of the real read path: the committed site map, the Defuddle handler, the proxied
 * fetch and POST /read. Upstream replies come from hand-written files in fixtures-recorded/ and are
 * served by a stub proxy. The socket guard refuses any connect except to the stub and to Caravan.
 */

const SITE_MAP_PATH = fileURLToPath(new URL("../../config/battuta-caravan.yaml", import.meta.url));

const HTML = "text/html; charset=utf-8";
const JSON_TYPE = "application/json";
const XML_TYPE = "text/xml; charset=utf-8";

const X_ARTICLE = "https://x.com/example_user/article/1234567891";
const X_POST = "https://x.com/example_user/status/1234567890";
const YOUTUBE_VIDEO = "https://www.youtube.com/watch?v=exampleVid01";
const FXTWITTER_ARTICLE = "https://api.fxtwitter.com/example_user/status/1234567891";
const FXTWITTER_POST = "https://api.fxtwitter.com/example_user/status/1234567890";
const YOUTUBE_CAPTIONS = "https://www.youtube.com/api/timedtext?v=exampleVid01&lang=en";

// One test-only identity covers every origin the recorded replies come from.
const origin = makeTestOrigin(["x.com", "api.fxtwitter.com", "www.youtube.com"]);

interface Run {
  readonly status: number;
  readonly body: string;
  readonly logs: readonly string[];
  /** Requests the stub proxy received, as "METHOD URL" or "CONNECT host:port". */
  readonly proxied: readonly string[];
  /** Connects the socket guard refused. Must stay empty. */
  readonly refused: readonly string[];
}

function recorded(name: string): string {
  return readFileSync(new URL(`./fixtures-recorded/${name}`, import.meta.url), "utf8");
}

function postRead(port: number, link: string): Promise<{ status: number; body: string }> {
  return new Promise((resolve, reject) => {
    const req = request(
      { host: "127.0.0.1", port, path: "/read", method: "POST", agent: false },
      (res) => {
        let body = "";
        res.setEncoding("utf8");
        res.on("data", (chunk: string) => {
          body += chunk;
        });
        res.on("end", () => resolve({ status: res.statusCode ?? 0, body }));
      },
    );
    req.on("error", reject);
    req.end(JSON.stringify({ url: link }));
  });
}

/** Starts the stub and Caravan's listener the way startCaravan does, then reads one link through POST /read. */
async function runRecorded(
  t: TestContext,
  link: string,
  replies: Readonly<Record<string, RecordedReply>>,
): Promise<Run> {
  const stub = await startStubProxy({ replies, terminateTls: origin });
  t.after(() => stub.close());
  const proxyUrl = new URL(stub.url);
  const config = loadCaravanConfig(SITE_MAP_PATH, defaultRegistry(), (siteHosts) =>
    // The test-only CA is the only difference from startCaravan; verification stays on.
    createProxiedFetchForTests(proxyUrl, { redirectHosts: siteHosts, testOnlyCa: origin.cert }),
  );
  const logs: string[] = [];
  const server: Server = createCaravanServer({
    read: (url) => readLink(url, config),
    redact: createRedactor([proxyUrl]),
    log: (line) => {
      logs.push(line);
    },
  });
  await listenOnLoopback(server, 0);
  t.after(
    () =>
      new Promise<void>((resolve) => {
        server.closeAllConnections();
        server.close(() => resolve());
      }),
  );
  const { port } = server.address() as AddressInfo;
  const guard = guardSockets(t, [`127.0.0.1:${stub.port}`, `127.0.0.1:${port}`]);

  const response = await postRead(port, link);
  return {
    ...response,
    logs,
    proxied: [...stub.seen],
    refused: [...guard.refused],
  };
}

function record(t: TestContext, label: string, link: string, run: Run): void {
  t.diagnostic(
    `recorded ${label}: ${JSON.stringify({
      link,
      status: run.status,
      body: run.body,
      proxied: run.proxied,
      refused: run.refused,
    })}`,
  );
}

function assertGoesThroughProxy(run: Run, hrefs: readonly string[]): void {
  assert.deepEqual(run.refused, [], "no direct connect was attempted");
  for (const href of hrefs) {
    assert.ok(run.proxied.includes(`GET ${href}`), `${href} was requested through the proxy`);
  }
}

function assertNoCredential(run: Run): void {
  assert.ok(!run.body.includes(FAKE_PASS), "the response carries no proxy credential");
  assert.ok(
    run.logs.every((line) => !line.includes(FAKE_PASS)),
    "the log carries no proxy credential",
  );
}

test("recorded X article: POST /read returns its title and text, with every request through the proxy", async (t) => {
  const run = await runRecorded(t, X_ARTICLE, {
    [X_ARTICLE]: { type: HTML, body: recorded("x-article-page.html") },
    [FXTWITTER_ARTICLE]: { type: JSON_TYPE, body: recorded("x-article-fxtwitter.json") },
  });
  record(t, "X article", X_ARTICLE, run);

  assert.equal(run.status, 200);
  const result = JSON.parse(run.body) as { title: string; text: string };
  assert.equal(result.title, "Recorded article title");
  assert.match(result.text, /Recorded article paragraph one\./);
  assert.match(result.text, /Recorded article paragraph two\./);
  assertGoesThroughProxy(run, [X_ARTICLE, FXTWITTER_ARTICLE]);
  assertNoCredential(run);
});

test("recorded X post: POST /read returns the post text from FxTwitter, with every request through the proxy", async (t) => {
  const run = await runRecorded(t, X_POST, {
    [X_POST]: { type: HTML, body: recorded("x-post-page.html") },
    [FXTWITTER_POST]: { type: JSON_TYPE, body: recorded("x-post-fxtwitter.json") },
  });
  record(t, "X post", X_POST, run);

  assert.equal(run.status, 200);
  const result = JSON.parse(run.body) as { title: string; text: string };
  assert.match(result.text, /Recorded post text for the test\./);
  assertGoesThroughProxy(run, [X_POST, FXTWITTER_POST]);
  assertNoCredential(run);
});

test("recorded YouTube video with captions: POST /read returns the transcript, with every request through the proxy", async (t) => {
  const run = await runRecorded(t, YOUTUBE_VIDEO, {
    [YOUTUBE_VIDEO]: { type: HTML, body: recorded("youtube-watch-captions.html") },
    [YOUTUBE_CAPTIONS]: { type: XML_TYPE, body: recorded("youtube-timedtext.xml") },
  });
  record(t, "YouTube with captions", YOUTUBE_VIDEO, run);

  assert.equal(run.status, 200);
  const result = JSON.parse(run.body) as { title: string; text: string };
  assert.equal(result.title, "Example video");
  assert.match(result.text, /Recorded transcript line one\./);
  assert.match(result.text, /Recorded transcript line two\./);
  assertGoesThroughProxy(run, [YOUTUBE_VIDEO, YOUTUBE_CAPTIONS]);
  assertNoCredential(run);
});

test("recorded YouTube video without captions: POST /read answers a clear error, never success", async (t) => {
  const run = await runRecorded(t, YOUTUBE_VIDEO, {
    [YOUTUBE_VIDEO]: { type: HTML, body: recorded("youtube-watch-no-captions.html") },
  });
  record(t, "YouTube without captions", YOUTUBE_VIDEO, run);

  assert.equal(run.status, 502);
  const result = JSON.parse(run.body) as { error: string; text?: string };
  assert.match(result.error, /No transcript is available for this link, so no text was read/);
  assert.equal(result.text, undefined);
  assertGoesThroughProxy(run, [YOUTUBE_VIDEO]);
  assertNoCredential(run);
});

test("recorded X post without an FxTwitter answer: POST /read answers the FxTwitter error, as the committed require: post entry demands", async (t) => {
  const run = await runRecorded(t, X_POST, {
    [X_POST]: { type: HTML, body: recorded("x-post-page.html") },
  });
  record(t, "X post without FxTwitter", X_POST, run);

  assert.equal(run.status, 502);
  const result = JSON.parse(run.body) as { error: string; text?: string };
  assert.match(result.error, /api\.fxtwitter\.com did not return the post text for x\.com/);
  assert.equal(result.text, undefined);
  assertGoesThroughProxy(run, [X_POST, FXTWITTER_POST]);
  assertNoCredential(run);
});

// Links the site map does not list. Caravan refuses them before any handler or request runs. This is a
// refusal check with a stub proxy. It is not a live comparison with pi-web-access 0.48.0.
const REFUSED_LINKS = [
  "https://example-writer.substack.com/p/recorded-post",
  "https://mp.weixin.qq.com/s/recordedArticle",
  "https://papers.example.org/recorded-paper.pdf",
  "https://github.com/example-owner/example-repo",
];

for (const link of REFUSED_LINKS) {
  test(`refusal check: the running Caravan refuses ${new URL(link).hostname}, and no request leaves the proxy`, async (t) => {
    const run = await runRecorded(t, link, {});
    record(t, `refusal ${new URL(link).hostname}`, link, run);

    assert.equal(run.status, 502);
    assert.match(
      (JSON.parse(run.body) as { error: string }).error,
      /Refused link: host "[^"]+" is not listed/,
    );
    assert.deepEqual(run.proxied, []);
    assert.deepEqual(run.refused, []);
    assertNoCredential(run);
  });
}
