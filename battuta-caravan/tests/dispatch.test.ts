import assert from "node:assert/strict";
import { test } from "node:test";
import { parseCaravanConfig } from "../src/config.ts";
import type { HandlerFactory, SiteHandler } from "../src/handler.ts";
import { readLink } from "../src/dispatch.ts";
import { stubFetchFor } from "./fixtures.ts";

/** Config for a test-local registry: two dummy handlers, one of them named apart from the rest. */
const CONFIG_TEXT = `
sites:
  - hosts: [alpha.test]
    handler: alpha-handler
  - hosts: [gamma.test]
    handler: gamma-handler
    require: transcript
`;

/** A dummy handler that echoes its name, its site option and the link it was given. */
function echo(name: string): HandlerFactory<SiteHandler> {
  return ({ options }) => ({
    async read(link) {
      const tag = typeof options.require === "string" ? ` ${options.require}` : "";
      return { title: `${name}${tag}`, text: link };
    },
  });
}

function registry(): Map<string, HandlerFactory<SiteHandler>> {
  return new Map([
    ["alpha-handler", echo("alpha")],
    ["gamma-handler", echo("gamma")],
  ]);
}

test("a second dummy handler registered through config reads its listed host and subdomains", async () => {
  const config = parseCaravanConfig(CONFIG_TEXT, registry(), stubFetchFor);

  assert.deepEqual(await readLink("https://gamma.test/post", config), {
    title: "gamma transcript",
    text: "https://gamma.test/post",
  });
  assert.deepEqual(await readLink("https://www.gamma.test/post", config), {
    title: "gamma transcript",
    text: "https://www.gamma.test/post",
  });
});

test("each listed host is read by its own handler", async () => {
  const config = parseCaravanConfig(CONFIG_TEXT, registry(), stubFetchFor);

  assert.equal((await readLink("https://alpha.test/x", config)).title, "alpha");
});

test("an unlisted or lookalike link is refused and no handler runs", async () => {
  let calls = 0;
  const counting = new Map<string, HandlerFactory<SiteHandler>>([
    [
      "alpha-handler",
      () => ({
        async read() {
          calls += 1;
          return { title: "", text: "" };
        },
      }),
    ],
  ]);
  const config = parseCaravanConfig(
    "sites:\n  - hosts: [alpha.test]\n    handler: alpha-handler\n",
    counting,
    stubFetchFor,
  );

  for (const url of [
    "https://notalpha.test/x",
    "https://unlisted.example/x",
    "ftp://alpha.test/x",
  ]) {
    await assert.rejects(() => readLink(url, config), /Refused link/);
  }
  assert.equal(calls, 0);
});
