import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { request } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { CaravanConfigError } from "../src/config.ts";
import { CaravanStartupError, PROXY_ENV } from "../src/proxy.ts";
import { startCaravan } from "../src/startup.ts";
import { ARTICLE_LINK, ARTICLE_PAGE } from "./article-fixture.ts";
import { FAKE_PASS, FAKE_USER, startStubProxy } from "./stub-proxy.ts";
import { guardSockets } from "./socket-guard.ts";

const SITE_MAP = "sites:\n  - hosts: [news.test]\n    handler: defuddle\n";

function siteMapFile(text: string): string {
  const path = join(mkdtempSync(join(tmpdir(), "caravan-startup-")), "battuta-caravan.yaml");
  writeFileSync(path, text);
  return path;
}

function postRead(port: number, link: string): Promise<{ status: number; text: string }> {
  return new Promise((resolve, reject) => {
    const req = request({ host: "127.0.0.1", port, path: "/read", method: "POST" }, (res) => {
      let text = "";
      res.setEncoding("utf8");
      res.on("data", (chunk: string) => {
        text += chunk;
      });
      res.on("end", () => resolve({ status: res.statusCode ?? 0, text }));
    });
    req.on("error", reject);
    req.end(JSON.stringify({ url: link }));
  });
}

for (const env of [{}, { [PROXY_ENV]: "" }, { [PROXY_ENV]: " " }]) {
  test("startup without a proxy value stops before any connection or listener", async (t) => {
    const guard = guardSockets(t, []);

    await assert.rejects(
      () => startCaravan({ env, configPath: siteMapFile(SITE_MAP), port: 0, log: () => {} }),
      (error: unknown) => {
        assert.ok(error instanceof CaravanStartupError);
        assert.match(error.message, /BATTUTA_CARAVAN_PROXY_URL is required/);
        return true;
      },
    );
    assert.deepEqual(guard.attempted, []);
  });
}

test("an unknown handler name in the site map stops startup with a clear error", async (t) => {
  const stub = await startStubProxy();
  t.after(() => stub.close());
  const guard = guardSockets(t, []);

  await assert.rejects(
    () =>
      startCaravan({
        env: { [PROXY_ENV]: stub.url },
        configPath: siteMapFile("sites:\n  - hosts: [news.test]\n    handler: no-such-handler\n"),
        port: 0,
        log: () => {},
      }),
    (error: unknown) => {
      assert.ok(error instanceof CaravanConfigError);
      assert.match(error.message, /unknown handler "no-such-handler"/);
      return true;
    },
  );
  assert.deepEqual(guard.attempted, []);
});

test("a typo of the Defuddle require option stops startup and names the option and site", async (t) => {
  const stub = await startStubProxy();
  t.after(() => stub.close());
  const guard = guardSockets(t, []);

  await assert.rejects(
    () =>
      startCaravan({
        env: { [PROXY_ENV]: stub.url },
        configPath: siteMapFile(
          "sites:\n  - hosts: [news.test]\n    handler: defuddle\n    requre: transcript\n",
        ),
        port: 0,
        log: () => {},
      }),
    (error: unknown) => {
      assert.ok(error instanceof CaravanConfigError);
      assert.match(error.message, /unknown option "requre"/);
      assert.match(error.message, /site 1 \(hosts: news\.test\)/);
      return true;
    },
  );
  assert.deepEqual(guard.attempted, []);
});

test("an unsupported require value on the Defuddle entry stops startup and names the value and site", async (t) => {
  const stub = await startStubProxy();
  t.after(() => stub.close());
  const guard = guardSockets(t, []);

  await assert.rejects(
    () =>
      startCaravan({
        env: { [PROXY_ENV]: stub.url },
        configPath: siteMapFile(
          "sites:\n  - hosts: [news.test]\n    handler: defuddle\n    require: captions\n",
        ),
        port: 0,
        log: () => {},
      }),
    (error: unknown) => {
      assert.ok(error instanceof CaravanConfigError);
      assert.match(
        error.message,
        /"require" must be "transcript" or "post" when set, got "captions"/,
      );
      assert.match(error.message, /site 1 \(hosts: news\.test\)/);
      return true;
    },
  );
  assert.deepEqual(guard.attempted, []);
});

test("startup listens on loopback, and a read goes through the proxy with the proxy credentials", async (t) => {
  const stub = await startStubProxy({
    requireAuth: true,
    replies: { [ARTICLE_LINK]: { body: ARTICLE_PAGE } },
  });
  t.after(() => stub.close());
  const guard = guardSockets(t, [`127.0.0.1:${stub.port}`]);

  const running = await startCaravan({
    env: { [PROXY_ENV]: stub.url },
    configPath: siteMapFile(SITE_MAP),
    port: 0,
    log: () => {},
  });
  t.after(() => running.close());
  guard.allow(`127.0.0.1:${running.port}`);

  const response = await postRead(running.port, ARTICLE_LINK);

  assert.equal(response.status, 200);
  assert.match(JSON.parse(response.text).text, /Recorded article sentence\./);
  assert.deepEqual(stub.seen, [`GET ${ARTICLE_LINK}`]);
  assert.deepEqual(guard.refused, []);
});

test("startup logs and responses never carry the proxy credentials", async (t) => {
  const stub = await startStubProxy({ replies: {} });
  t.after(() => stub.close());
  const guard = guardSockets(t, [`127.0.0.1:${stub.port}`]);
  const logged: string[] = [];
  const running = await startCaravan({
    env: { [PROXY_ENV]: stub.url },
    configPath: siteMapFile(SITE_MAP),
    port: 0,
    log: (line) => logged.push(line),
  });
  t.after(() => running.close());
  guard.allow(`127.0.0.1:${running.port}`);
  // The origin is not recorded at the stub, so the read fails with a clear error.
  const response = await postRead(running.port, ARTICLE_LINK);

  assert.equal(response.status, 502);
  assert.equal(logged.length, 1);
  for (const text of [response.text, ...logged]) {
    assert.doesNotMatch(text, new RegExp(FAKE_PASS));
    assert.doesNotMatch(text, new RegExp(`${FAKE_USER}:`));
  }
});
