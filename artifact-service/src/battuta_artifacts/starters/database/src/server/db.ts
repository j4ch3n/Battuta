import { env } from "cloudflare:workers";
import type { AppDatabase } from "../database";

// Every migrations/*.sql file, read at build time as text and applied in name order.
const migrations = import.meta.glob("/migrations/*.sql", {
  query: "?raw",
  eager: true,
  import: "default",
}) as Record<string, string>;

let devReady: Promise<void> | undefined;

// shortcut: drops -- comments, then splits on ';'; a ';' or '--' inside a string literal breaks it. The starter migrations have neither.
function statementsOf(sql: string): string[] {
  return sql
    .replace(/--.*$/gm, "")
    .split(";")
    .map((statement) => statement.trim())
    .filter((statement) => statement.length > 0);
}

// Dev only: applies the migrations to the local D1 once, recording them in the d1_migrations table Wrangler uses.
async function applyDevMigrations(database: D1Database): Promise<void> {
  await database
    .prepare(
      "CREATE TABLE IF NOT EXISTS d1_migrations (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL)",
    )
    .run();
  const applied = await database.prepare("SELECT name FROM d1_migrations").all<{ name: string }>();
  const done = new Set(applied.results.map((row) => row.name));
  for (const path of Object.keys(migrations).sort()) {
    const name = path.slice(path.lastIndexOf("/") + 1);
    if (done.has(name)) continue;
    for (const statement of statementsOf(migrations[path])) await database.prepare(statement).run();
    await database.prepare("INSERT INTO d1_migrations (name) VALUES (?)").bind(name).run();
  }
}

// The app's database. Server code only; deploy applies migrations before the Worker goes live.
export async function db(): Promise<D1Database> {
  const { DB } = env as unknown as AppDatabase;
  if (import.meta.env.DEV) {
    devReady ??= applyDevMigrations(DB);
    await devReady;
  }
  return DB;
}
