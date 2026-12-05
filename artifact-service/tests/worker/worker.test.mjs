import { test } from "node:test";
import assert from "node:assert/strict";

import worker from "../../src/battuta_artifacts/worker/worker.js";

const DOMAIN = "example.test";

function fakeAssets(respond = () => new Response("asset")) {
  const paths = [];
  return {
    paths,
    fetch(request) {
      paths.push(new URL(request.url).pathname);
      return respond(request);
    },
  };
}

async function serve(url, assets) {
  return worker.fetch(new Request(url), { DOMAIN, ASSETS: assets });
}

test("subdomain requests are served from the label prefix", async () => {
  const assets = fakeAssets();
  const response = await serve("https://blog.example.test/x.css", assets);

  assert.equal(response.status, 200);
  assert.deepEqual(assets.paths, ["/blog/x.css"]);
});

test("shared host requests are served from the iamawesome prefix", async () => {
  const assets = fakeAssets();
  await serve("https://iamawesome.example.test/s/", assets);

  assert.deepEqual(assets.paths, ["/iamawesome/s/"]);
});

test("dot segments cannot escape the host label prefix", async () => {
  const cases = [
    ["https://iamawesome.example.test/../blog/x", "/iamawesome/blog/x"],
    ["https://iamawesome.example.test/%2e%2e/blog/x", "/iamawesome/blog/x"],
    ["https://blog.example.test/../../iamawesome/s/", "/blog/iamawesome/s/"],
  ];
  for (const [url, expected] of cases) {
    const assets = fakeAssets();
    await serve(url, assets);
    assert.deepEqual(assets.paths, [expected], url);
  }
});

test("hosts that are not a single label under the domain return 404 without asset access", async () => {
  const cases = [
    "https://other.test/x",
    "https://a.b.example.test/x",
    "https://example.test/x",
    "https://.example.test/x",
  ];
  for (const url of cases) {
    const assets = fakeAssets();
    const response = await serve(url, assets);
    assert.equal(response.status, 404, url);
    assert.deepEqual(assets.paths, [], url);
  }
});

test("redirect location drops the host prefix", async () => {
  const assets = fakeAssets(
    () => new Response(null, { status: 307, headers: { Location: "/iamawesome/s/" } }),
  );
  const response = await serve("https://iamawesome.example.test/s", assets);

  assert.equal(response.status, 307);
  assert.equal(response.headers.get("Location"), "/s/");
});

test("redirect to the bare label prefix becomes the site root", async () => {
  const assets = fakeAssets(
    () => new Response(null, { status: 301, headers: { Location: "/blog" } }),
  );
  const response = await serve("https://blog.example.test/", assets);

  assert.equal(response.status, 301);
  assert.equal(response.headers.get("Location"), "/");
});

test("redirects outside the host prefix are returned unchanged", async () => {
  const assets = fakeAssets(
    () => new Response(null, { status: 302, headers: { Location: "/blogpost/" } }),
  );
  const response = await serve("https://blog.example.test/x", assets);

  assert.equal(response.headers.get("Location"), "/blogpost/");
});
