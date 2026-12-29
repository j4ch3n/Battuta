import assert from "node:assert/strict";
import { test } from "node:test";
import { parseCaravanConfig } from "../src/config.ts";
import { matchSite } from "../src/match.ts";
import { TEST_CONFIG, dummyRegistry, stubFetchFor } from "./fixtures.ts";

const config = parseCaravanConfig(TEST_CONFIG, dummyRegistry(), stubFetchFor);

function handlerFor(url: string): string | undefined {
  const result = matchSite(url, config);
  return result.ok ? result.site.handlerName : undefined;
}

for (const url of [
  "https://alpha.test/post",
  "http://beta.test/",
  "https://www.alpha.test/a?b=c",
  "https://mobile.beta.test/x",
  "https://ALPHA.TEST/",
  "https://video.test/watch?v=1",
  "https://clips.test:8443/clip",
]) {
  test(`listed host or subdomain maps to its handler: ${url}`, () => {
    assert.notEqual(handlerFor(url), undefined);
  });
}

test("listed host and subdomain map to the handler named for their site", () => {
  assert.equal(handlerFor("https://www.alpha.test/a"), "alpha-handler");
  assert.equal(handlerFor("https://mobile.beta.test/x"), "alpha-handler");
  assert.equal(handlerFor("https://clips.test/clip"), "beta-handler");
});

for (const url of [
  "https://unlisted.example/post",
  "https://notalpha.test/post",
  "https://alpha.test.evil.example/post",
  "https://alpha.test@evil.example/post",
  "https://evil-alpha.test/post",
]) {
  test(`unlisted or lookalike host is refused: ${url}`, () => {
    const result = matchSite(url, config);
    assert.equal(result.ok, false);
  });
}

for (const url of [
  "ftp://alpha.test/file",
  "file:///etc/hosts",
  "javascript:alert(1)",
  "data:text/plain,hello",
  "alpha.test/post",
  "not a url",
]) {
  test(`non-http scheme or non-URL is refused: ${url}`, () => {
    const result = matchSite(url, config);
    assert.equal(result.ok, false);
  });
}

test("the longest listed host wins when two sites both cover a host", () => {
  const nested = parseCaravanConfig(
    `
sites:
  - hosts: [parent.test]
    handler: alpha-handler
  - hosts: [child.parent.test]
    handler: beta-handler
`,
    dummyRegistry(),
    stubFetchFor,
  );

  const result = matchSite("https://a.child.parent.test/", nested);
  assert.ok(result.ok);
  assert.equal(result.site.handlerName, "beta-handler");
  assert.equal(result.listedHost, "child.parent.test");
});
