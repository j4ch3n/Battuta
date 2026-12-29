import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { CaravanConfigError, loadCaravanConfig, parseCaravanConfig } from "../src/config.ts";
import type { CaravanFetch, HandlerDeps, HandlerFactory } from "../src/handler.ts";
import { TEST_CONFIG, dummyRegistry, stubFetch } from "./fixtures.ts";

test("parses listed hosts lowercased and passes site options to the named handler", () => {
  const config = parseCaravanConfig(TEST_CONFIG, dummyRegistry(), stubFetch);

  assert.equal(config.sites.length, 2);
  assert.deepEqual(config.sites[0]?.hosts, ["alpha.test", "beta.test"]);
  assert.equal(config.sites[0]?.handlerName, "alpha-handler");
  assert.deepEqual(config.sites[0]?.handler, {
    kind: "alpha-handler",
    options: {},
  });
  assert.deepEqual(config.sites[1]?.handler, {
    kind: "beta-handler",
    options: { require: "transcript" },
  });
});

test("the base host passes the injected fetch and the site options to each handler factory", () => {
  const calls: HandlerDeps[] = [];
  const registry = new Map<string, HandlerFactory<{ readonly name: string }>>([
    [
      "recording-handler",
      (deps) => {
        calls.push(deps);
        return { name: "recording" };
      },
    ],
  ]);
  const callerFetch: CaravanFetch = async () => new Response("caller fetch");

  parseCaravanConfig(
    `
sites:
  - hosts: [alpha.test]
    handler: recording-handler
    require: transcript
`,
    registry,
    callerFetch,
  );

  assert.equal(calls.length, 1);
  assert.equal(calls[0]?.fetch, callerFetch);
  assert.deepEqual(calls[0]?.options, { require: "transcript" });
});

test("loads the config from a file path", () => {
  const dir = mkdtempSync(join(tmpdir(), "caravan-config-"));
  const path = join(dir, "battuta-caravan.yaml");
  writeFileSync(path, TEST_CONFIG);

  const config = loadCaravanConfig(path, dummyRegistry(), stubFetch);

  assert.equal(config.sites[1]?.handlerName, "beta-handler");
});

test("unknown handler name stops startup and names the handler and site", () => {
  const text = `
sites:
  - hosts: [alpha.test]
    handler: alpha-handler
  - hosts: [gamma.test]
    handler: missing-handler
`;

  assert.throws(
    () => parseCaravanConfig(text, dummyRegistry(), stubFetch),
    (error: unknown) => {
      assert.ok(error instanceof CaravanConfigError);
      assert.match(error.message, /unknown handler "missing-handler"/);
      assert.match(error.message, /site 2 \(hosts: gamma\.test\)/);
      assert.match(error.message, /Registered handlers: alpha-handler, beta-handler/);
      return true;
    },
  );
});

test("a handler factory that rejects its options stops startup and names the site", () => {
  const registry = new Map([
    [
      "strict-handler",
      () => {
        throw new Error("require must be transcript");
      },
    ],
  ]);
  const text = `
sites:
  - hosts: [alpha.test]
    handler: strict-handler
    require: nothing
`;

  assert.throws(
    () => parseCaravanConfig(text, registry, stubFetch),
    /site 1 \(hosts: alpha\.test\) rejected its options: require must be transcript/,
  );
});

test("a second dummy handler registered through config is routed without base-host changes", () => {
  const registry = new Map([
    ["alpha-handler", () => "alpha"],
    ["gamma-handler", () => "gamma"],
  ]);
  const config = parseCaravanConfig(
    `
sites:
  - hosts: [alpha.test]
    handler: alpha-handler
  - hosts: [gamma.test]
    handler: gamma-handler
`,
    registry,
    stubFetch,
  );

  assert.equal(config.sites[1]?.handler, "gamma");
});

const INVALID_CONFIGS: Array<[string, string]> = [
  ["invalid YAML", "sites: [unclosed"],
  ["no sites key", "other: 1\n"],
  ["empty sites list", "sites: []\n"],
  ["site is not a mapping", "sites:\n  - x.test\n"],
  ["hosts missing", "sites:\n  - handler: alpha-handler\n"],
  ["hosts empty", "sites:\n  - hosts: []\n    handler: alpha-handler\n"],
  ["host with a scheme", "sites:\n  - hosts: [https://alpha.test]\n    handler: alpha-handler\n"],
  ["host with a path", "sites:\n  - hosts: [alpha.test/post]\n    handler: alpha-handler\n"],
  ["handler missing", "sites:\n  - hosts: [alpha.test]\n"],
  [
    "host listed by two sites",
    "sites:\n  - hosts: [alpha.test]\n    handler: alpha-handler\n  - hosts: [alpha.test]\n    handler: beta-handler\n",
  ],
];

for (const [name, text] of INVALID_CONFIGS) {
  test(`rejects config with ${name}`, () => {
    assert.throws(() => parseCaravanConfig(text, dummyRegistry(), stubFetch), CaravanConfigError);
  });
}

test("reports an unreadable config file as a config error", () => {
  assert.throws(
    () => loadCaravanConfig("/nonexistent/battuta-caravan.yaml", dummyRegistry(), stubFetch),
    CaravanConfigError,
  );
});
