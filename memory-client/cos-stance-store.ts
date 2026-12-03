import { chmod, mkdir, open, readFile } from "node:fs/promises";
import { join } from "node:path";
import { atomicPrivateWrite } from "./dream-files.ts";
import {
  candidatesSchema,
  emptyCandidates,
  renderStance,
  stanceSchema,
  type Candidates,
  type Stance,
} from "./cos-stance-schema.ts";

export const STANCE_FILE = "stance.json";
export const CANDIDATES_FILE = "stance.candidates.json";
export const HISTORY_FILE = "stance.history.jsonl";
const MAX_FILE_BYTES = 64 * 1024;
const MAX_ERROR = 200;

/** The CoS private home is Pi's agent directory (`~/.battuta/pi-bots/cos-bot/.pi` in a deployed bot). */
export function stanceDir(env: NodeJS.ProcessEnv = process.env): string | undefined {
  const home = env.PI_CODING_AGENT_DIR;
  return home?.trim() ? join(home, "cos-stance") : undefined;
}

export type StanceLoad =
  | { status: "absent" }
  | { status: "ok"; stance: Stance }
  | { status: "unavailable"; error: string };

const bounded = (message: string) => message.replace(/\s+/g, " ").slice(0, MAX_ERROR);

async function readJson(path: string): Promise<{ found: false } | { found: true; value: unknown }> {
  let raw: string;
  try {
    raw = await readFile(path, "utf8");
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return { found: false };
    throw new Error(`cannot read ${path.split("/").at(-1)}`, { cause: error });
  }
  if (raw.length > MAX_FILE_BYTES) throw new Error("file too large");
  try {
    return { found: true, value: JSON.parse(raw) };
  } catch {
    throw new Error("invalid JSON");
  }
}

/** Read-only: never rewrites the file. A missing file is `absent`; anything unreadable is `unavailable`. */
export async function loadStance(dir: string): Promise<StanceLoad> {
  try {
    const file = await readJson(join(dir, STANCE_FILE));
    if (!file.found) return { status: "absent" };
    const parsed = stanceSchema.safeParse(file.value);
    if (!parsed.success) {
      const issue = parsed.error.issues[0];
      return {
        status: "unavailable",
        error: bounded(`schema: ${issue?.path.join(".") ?? ""} ${issue?.message ?? "invalid"}`),
      };
    }
    return { status: "ok", stance: parsed.data };
  } catch (error) {
    return {
      status: "unavailable",
      error: bounded(error instanceof Error ? error.message : "unreadable"),
    };
  }
}

/** Validates the schema and the rendered size before replacing the active file. */
export async function writeStance(dir: string, stance: Stance): Promise<void> {
  const valid = stanceSchema.parse(stance);
  renderStance(valid, new Date(valid.updated_at));
  await atomicPrivateWrite(join(dir, STANCE_FILE), JSON.stringify(valid, null, 2) + "\n");
}

export async function readCandidates(dir: string): Promise<Candidates> {
  const file = await readJson(join(dir, CANDIDATES_FILE));
  return file.found ? candidatesSchema.parse(file.value) : emptyCandidates();
}

export async function writeCandidates(dir: string, candidates: Candidates): Promise<void> {
  await atomicPrivateWrite(
    join(dir, CANDIDATES_FILE),
    JSON.stringify(candidatesSchema.parse(candidates), null, 2) + "\n",
  );
}

/** Metadata only (ids, events, windows); never conversation text. */
export interface HistoryEvent {
  at: string;
  event: "adopted" | "promoted" | "demoted" | "retired";
  id: string;
  window: { from: string; to: string };
  evidence_days: number;
}

export async function appendHistory(dir: string, events: HistoryEvent[]): Promise<void> {
  if (!events.length) return;
  await mkdir(dir, { recursive: true, mode: 0o700 });
  await chmod(dir, 0o700);
  const path = join(dir, HISTORY_FILE);
  const file = await open(path, "a", 0o600);
  try {
    await file.writeFile(events.map((event) => JSON.stringify(event) + "\n").join(""));
    await file.sync();
    await file.chmod(0o600);
  } finally {
    await file.close();
  }
}
