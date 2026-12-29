import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { CaravanConfigError, loadCaravanConfig, parseCaravanConfig } from "../src/config.ts";
import type { CaravanFetch, HandlerDeps, HandlerFactory } from "../src/handler.ts";
import { TEST_CONFIG, dummyRegistry, stubFetch, stubFetchFor } from "./fixtures.ts";

test("parses listed hosts lowercased and passes site options to the named handler", () => {
  const config = parseCaravanConfig(TEST_CONFIG, dummyRegistry(), stubFetchFor);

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
  const fetchedFor: (readonly string[])[] = [];

  parseCaravanConfig(
    `
sites:
  - hosts: [alpha.test, Beta.Test]
    handler: recording-handler
    require: transcript
`,
    registry,
    (siteHosts) => {
      fetchedFor.push(siteHosts);
      return callerFetch;
    },
  );

  assert.equal(calls.length, 1);
  assert.equal(calls[0]?.fetch, callerFetch);
  assert.deepEqual(calls[0]?.options, { require: "transcript" });
  assert.deepEqual(fetchedFor, [["alpha.test", "beta.test"]]);
});

test("loads the config from a file path", () => {
  const dir = mkdtempSync(join(tmpdir(), "caravan-config-"));
  const path = join(dir, "battuta-caravan.yaml");
  writeFileSync(path, TEST_CONFIG);

  const config = loadCaravanConfig(path, dummyRegistry(), stubFetchFor);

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
    () => parseCaravanConfig(text, dummyRegistry(), stubFetchFor),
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
    () => parseCaravanConfig(text, registry, stubFetchFor),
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
    stubFetchFor,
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
    assert.throws(
      () => parseCaravanConfig(text, dummyRegistry(), stubFetchFor),
      CaravanConfigError,
    );
  });
}

test("a site entry with only hosts and handler loads", () => {
  const config = parseCaravanConfig(
    "sites:\n  - hosts: [alpha.test]\n    handler: alpha-handler\n",
    dummyRegistry(),
    stubFetchFor,
  );

  assert.deepEqual(config.sites[0]?.hosts, ["alpha.test"]);
  assert.deepEqual(config.sites[0]?.handler, { kind: "alpha-handler", options: {} });
});

const UNKNOWN_SITE_KEYS: Array<[string, string]> = [
  ["kind", "kind: defuddle"],
  ["fxtwitter_host", "fxtwitter_host: api.fxtwitter.test"],
  ["refuse_hosts", "refuse_hosts: [bad.test]"],
  ["a typo of require", "requre: transcript"],
];

for (const [name, line] of UNKNOWN_SITE_KEYS) {
  test(`rejects a site entry with unknown key (${name}) and names it`, () => {
    const text = `sites:\n  - hosts: [alpha.test]\n    handler: alpha-handler\n  - hosts: [gamma.test]\n    handler: alpha-handler\n    ${line}\n`;
    const key = line.split(":")[0];

    assert.throws(
      () => parseCaravanConfig(text, dummyRegistry(), stubFetchFor),
      (error: unknown) => {
        assert.ok(error instanceof CaravanConfigError);
        assert.match(error.message, new RegExp(`unknown key "${key}"`));
        assert.match(error.message, /site 2 \(hosts: gamma\.test\)/);
        assert.match(error.message, /allowed keys are hosts, handler, require/);
        return true;
      },
    );
  });
}

test("reports an unreadable config file as a config error", () => {
  assert.throws(
    () => loadCaravanConfig("/nonexistent/battuta-caravan.yaml", dummyRegistry(), stubFetchFor),
    CaravanConfigError,
  );
});
