import assert from "node:assert/strict";
import { test } from "node:test";
import { parseCaravanConfig } from "../src/config.ts";
import type { CaravanFetch } from "../src/handler.ts";
import { readLink } from "../src/dispatch.ts";
import { defaultRegistry } from "../src/registry.ts";

test("the default registry builds the handler a config names, with the injected fetch", async () => {
  const requested: string[] = [];
  const countingFetch: CaravanFetch = async (input) => {
    requested.push(String(input));
    return new Response("unused");
  };
  const config = parseCaravanConfig(
    "sites:\n  - hosts: [example.test]\n    handler: defuddle\n",
    defaultRegistry(),
    () => countingFetch,
  );

  assert.equal(config.sites[0]?.handlerName, "defuddle");
  await assert.rejects(() => readLink("https://example.test/post", config));
  assert.deepEqual(requested, ["https://example.test/post"]);
});
