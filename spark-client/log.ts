import { appendFileSync, mkdirSync, readdirSync, rmSync } from "node:fs";
import { join } from "node:path";

// One UTC-dated file per day; files older than the retention window are removed.
const RETENTION_DAYS = 30;
const DAY_MS = 86_400_000;
const FILE_PATTERN = /^spark-(\d{4}-\d{2}-\d{2})\.log$/;

export type SparkLogField = string | number | boolean | null;

export function messageOf(error: unknown): string {
  return error instanceof Error ? error.message.slice(0, 200) : "unknown error";
}

let openDir: string | undefined;
let openDay: string | undefined;

export function sparkLogDir(): string {
  return join(process.env.PI_CODING_AGENT_DIR ?? join(process.cwd(), ".pi"), "spark", "logs");
}

export function pruneSparkLogs(dir: string, now: Date): void {
  // Compare UTC calendar days so the window is whole days regardless of the current time of day.
  const today = Date.parse(`${now.toISOString().slice(0, 10)}T00:00:00Z`);
  for (const name of readdirSync(dir)) {
    const match = FILE_PATTERN.exec(name);
    if (!match) continue;
    const day = Date.parse(`${match[1]}T00:00:00Z`);
    if (today - day > RETENTION_DAYS * DAY_MS) rmSync(join(dir, name));
  }
}

// Callers pass identifiers and counts only; chat text, notes, tokens and keys never reach this function.
export function sparkLog(
  event: string,
  fields: Record<string, SparkLogField> = {},
  now: Date = new Date(),
): void {
  const dir = sparkLogDir();
  const day = now.toISOString().slice(0, 10);
  if (dir !== openDir || day !== openDay) {
    mkdirSync(dir, { recursive: true, mode: 0o700 });
    pruneSparkLogs(dir, now);
    openDir = dir;
    openDay = day;
  }
  const line = JSON.stringify({ ts: now.toISOString(), event, ...fields });
  appendFileSync(join(dir, `spark-${day}.log`), `${line}\n`, { mode: 0o600 });
}
