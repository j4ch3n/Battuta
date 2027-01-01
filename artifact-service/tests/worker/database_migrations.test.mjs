import { test } from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";

import { build } from "esbuild";

// Runs the shipped starter db.ts. Not real D1: a stand-in on node:sqlite. Its exec() reproduces the two failures
// CoS reported from D1 (no statements; a multi-line statement). Run the scratch preview for real D1 evidence.
const DB_SOURCE = fileURLToPath(
  new URL("../../src/battuta_artifacts/starters/database/src/server/db.ts", import.meta.url),
);
const SHIPPED = {
  "/migrations/0001_init.sql": readFileSync(
    new URL(
      "../../src/battuta_artifacts/starters/database/migrations/0001_init.sql",
      import.meta.url,
    ),
    "utf8",
  ),
  "/migrations/0002_sign_ups.sql": readFileSync(
    new URL(
      "../../src/battuta_artifacts/starters/signups/migrations/0002_sign_ups.sql",
      import.meta.url,
    ),
    "utf8",
  ),
};

// The two Vite-only pieces: import.meta.glob becomes the migrations set a test passes in, and DEV is true.
// cloudflare:workers becomes the env a test sets on globalThis.
const runtimeStubs = {
  name: "starter-runtime",
  setup(builder) {
    builder.onResolve({ filter: /^cloudflare:workers$/ }, () => ({
      path: "cloudflare:workers",
      namespace: "stub",
    }));
    builder.onLoad({ filter: /.*/, namespace: "stub" }, () => ({
      contents: "export const env = globalThis.__testEnv;",
      loader: "js",
    }));
    builder.onLoad({ filter: /db\.ts$/ }, async ({ path }) => {
      const source = await readFile(path, "utf8");
      const text = source
        .replace(/import\.meta\.glob\([\s\S]*?\}\)/, "globalThis.__testMigrations")
        .replace("import.meta.env.DEV", "true");
      if (!text.includes("globalThis.__testMigrations") || text.includes("import.meta.glob")) {
        throw new Error("db.ts no longer has the glob call this test replaces");
      }
      return { contents: text, loader: "ts" };
    });
  },
};

let loads = 0;
// Each call bundles db.ts afresh, so the module-level devReady starts empty for every test.
async function loadDb() {
  const { outputFiles } = await build({
    entryPoints: [DB_SOURCE],
    bundle: true,
    format: "esm",
    platform: "neutral",
    write: false,
    plugins: [runtimeStubs],
  });
  const code = `${outputFiles[0].text}\n//${++loads}`;
  return import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);
}

function fakeD1(sqlite) {
  const statement = (sql, values = []) => ({
    bind: (...bound) => statement(sql, bound),
    async run() {
      sqlite.prepare(sql).run(...values);
      return { success: true };
    },
    async all() {
      return { results: sqlite.prepare(sql).all(...values), success: true };
    },
  });
  return {
    prepare: (sql) => statement(sql),
    async exec(text) {
      const lines = text
        .split("\n")
        .map((line) => line.replace(/--.*$/, "").trim())
        .filter(Boolean);
      if (lines.length === 0) throw new Error("No SQL statements detected");
      for (const line of lines) sqlite.exec(line);
    },
  };
}

async function migrate(migrations, sqlite = new DatabaseSync(":memory:")) {
  globalThis.__testMigrations = migrations;
  globalThis.__testEnv = { DB: fakeD1(sqlite) };
  const { db } = await loadDb();
  await db();
  return sqlite;
}

const recorded = (sqlite) =>
  sqlite
    .prepare("SELECT name FROM d1_migrations ORDER BY id")
    .all()
    .map((row) => row.name);
const hasTable = (sqlite, name) =>
  sqlite.prepare("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?").get(name) !==
  undefined;

test("shipped comment-only init and multi-line sign_ups migrations apply and are recorded", async () => {
  const sqlite = await migrate(SHIPPED);

  assert.deepEqual(recorded(sqlite), ["0001_init.sql", "0002_sign_ups.sql"]);
  assert.equal(hasTable(sqlite, "sign_ups"), true);
});

test("several statements in one file apply in order", async () => {
  const sqlite = await migrate({
    "/migrations/0001_notes.sql": [
      "CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT); -- table",
      "INSERT INTO notes (body) VALUES ('first');",
      "INSERT INTO notes (body) VALUES ('second');",
    ].join("\n"),
  });

  assert.deepEqual(
    sqlite
      .prepare("SELECT body FROM notes ORDER BY id")
      .all()
      .map((row) => row.body),
    ["first", "second"],
  );
});

test("migrations already in d1_migrations are skipped", async () => {
  const sqlite = new DatabaseSync(":memory:");
  sqlite.exec(
    "CREATE TABLE d1_migrations (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL);" +
      "INSERT INTO d1_migrations (name) VALUES ('0002_sign_ups.sql');",
  );

  await migrate(SHIPPED, sqlite);

  assert.equal(hasTable(sqlite, "sign_ups"), false);
  assert.deepEqual(recorded(sqlite), ["0002_sign_ups.sql", "0001_init.sql"]);
});

test("a real SQL error fails loudly and is not recorded", async () => {
  await assert.rejects(
    migrate({
      "/migrations/0001_ok.sql": "CREATE TABLE t (id INTEGER);",
      "/migrations/0002_bad.sql": "CREATE TABLE t (id INTEGER);",
    }),
    /already exists/,
  );
});
