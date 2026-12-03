import { chmod, mkdir, readFile, readdir, stat, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { afterEach, describe, expect, test } from "vitest";
import { MAX_BODY, emptyCandidates, emptyStance, renderStance } from "../cos-stance-schema.ts";
import {
  CANDIDATES_FILE,
  HISTORY_FILE,
  STANCE_FILE,
  appendHistory,
  loadStance,
  readCandidates,
  writeCandidates,
  writeStance,
  type HistoryEvent,
} from "../cos-stance-store.ts";
import { NOW, stanceItem, tempDirs, validStance } from "./cos-stance-fixtures.ts";

const temp = tempDirs();
afterEach(() => temp.cleanup());

const mode = async (path: string) => (await stat(path)).mode & 0o777;
const event = (id: string): HistoryEvent => ({
  at: NOW.toISOString(),
  event: "adopted",
  id,
  window: { from: "2026-11-17", to: "2026-11-30" },
  evidence_days: 3,
});
const candidates = () => ({
  ...emptyCandidates(),
  next_id: 2,
  candidates: [
    {
      id: "s-001",
      statement: "Keep replies short.",
      reason: "Asked for twice in separate chats.",
      kind: "tone" as const,
      first_seen: "2026-11-01",
      days: ["2026-11-01"],
      conversations: ["abc"],
    },
  ],
});

describe("private storage", () => {
  test("stance, candidates and history are created with directory 0700 and files 0600", async () => {
    const root = await temp.make();
    const dir = join(root, "nested", "cos-stance");
    await writeStance(dir, validStance());
    await writeCandidates(dir, candidates());
    await appendHistory(dir, [event("s-001")]);
    expect(await mode(dir)).toBe(0o700);
    for (const file of [STANCE_FILE, CANDIDATES_FILE, HISTORY_FILE])
      expect(await mode(join(dir, file))).toBe(0o600);
    expect((await readdir(dir)).sort()).toEqual([CANDIDATES_FILE, HISTORY_FILE, STANCE_FILE]);
  });

  test("loose permissions on an existing directory and history file are tightened", async () => {
    const dir = await temp.make();
    await writeFile(join(dir, HISTORY_FILE), "", { mode: 0o644 });
    await chmod(join(dir, HISTORY_FILE), 0o644);
    await chmod(dir, 0o755);
    await appendHistory(dir, [event("s-001")]);
    expect(await mode(dir)).toBe(0o700);
    expect(await mode(join(dir, HISTORY_FILE))).toBe(0o600);
    await chmod(dir, 0o755);
    await writeStance(dir, validStance());
    expect(await mode(dir)).toBe(0o700);
  });
});

describe("atomic writes", () => {
  test("replacing a stance leaves no temporary file and the new content in full", async () => {
    const dir = await temp.make();
    await writeStance(dir, validStance());
    const next = { ...validStance(), core: [stanceItem("s-009", "Ask one question at a time.")] };
    await writeStance(dir, next);
    expect(await readdir(dir)).toEqual([STANCE_FILE]);
    expect(await loadStance(dir)).toEqual({ status: "ok", stance: next });
  });

  test.each([
    ["a schema violation", () => ({ ...validStance(), extra: 1 }) as never],
    [
      "a rendering over the size limit",
      () => ({
        ...validStance(),
        core: Array.from({ length: 8 }, (_, i) => ({
          ...stanceItem(`s-${i}`, "x".repeat(200)),
          reason: "y".repeat(200),
        })),
      }),
    ],
  ])("%s is refused before touching the active file", async (_name, build) => {
    const dir = await temp.make();
    await writeStance(dir, validStance());
    const before = await readFile(join(dir, STANCE_FILE));
    await expect(writeStance(dir, build())).rejects.toThrow();
    expect(await readFile(join(dir, STANCE_FILE))).toEqual(before);
    expect(await readdir(dir)).toEqual([STANCE_FILE]);
  });

  // The size check measures the body at the stance's own updated_at, not at the wall clock: a
  // stance written long ago is never judged as stale, so its evolving items count toward MAX_BODY.
  test("N2: a stale updated_at near MAX_BODY is written, and an over-limit body at its own updated_at is refused", async () => {
    const updated_at = "2026-01-01T00:00:00Z";
    const sized = (length: number) => {
      const build = (pad: number) => ({
        ...validStance(),
        updated_at,
        core: [stanceItem("s-001", "Lead with the answer.")],
        evolving: [
          ...["a", "b", "c", "d"].map((c, i) =>
            stanceItem(`s-00${i + 2}`, c.repeat(150), { status: "adopted" }),
          ),
          stanceItem("s-009", "z".repeat(pad), { status: "adopted" }),
        ],
      });
      const base = renderStance(build(1), new Date(updated_at)).length;
      return build(1 + length - base);
    };
    const own = new Date(updated_at);
    const atLimit = sized(MAX_BODY);
    const overLimit = sized(MAX_BODY + 1);
    expect(renderStance(atLimit, own).length).toBe(MAX_BODY);
    // Measured now the stance is stale and renders core only, so only the own-date check can refuse it.
    expect(renderStance(overLimit, NOW)).not.toBe("");
    expect(renderStance(overLimit, NOW).length).toBeLessThan(MAX_BODY);

    const dir = await temp.make();
    await writeStance(dir, atLimit);
    expect(await loadStance(dir)).toEqual({ status: "ok", stance: atLimit });
    const before = await readFile(join(dir, STANCE_FILE));
    await expect(writeStance(dir, overLimit)).rejects.toThrow(/limit/);
    expect(await readFile(join(dir, STANCE_FILE))).toEqual(before);
  });

  test("a failed replace leaves no partial or temporary file behind", async () => {
    const dir = await temp.make();
    // A directory in the target's place makes the final rename fail after the temp file is written.
    await mkdir(join(dir, STANCE_FILE));
    await expect(writeStance(dir, validStance())).rejects.toThrow();
    expect(await readdir(dir)).toEqual([STANCE_FILE]);
    expect((await stat(join(dir, STANCE_FILE))).isDirectory()).toBe(true);
  });

  test("candidates are validated before they are written", async () => {
    const dir = await temp.make();
    await expect(writeCandidates(dir, { ...candidates(), extra: 1 } as never)).rejects.toThrow();
    await expect(readdir(dir)).resolves.toEqual([]);
    await writeCandidates(dir, candidates());
    expect(await readCandidates(dir)).toEqual(candidates());
  });
});

describe("reading", () => {
  test("a missing candidates file reads as empty and a corrupt one throws", async () => {
    const dir = await temp.make();
    expect(await readCandidates(dir)).toEqual(emptyCandidates());
    await writeFile(join(dir, CANDIDATES_FILE), "{ nope");
    await expect(readCandidates(dir)).rejects.toThrow("invalid JSON");
  });

  test.each([
    ["invalid JSON", "{ nope", /invalid JSON/],
    ["a schema failure", JSON.stringify({ ...emptyStance(NOW), schema: "bad" }), /^schema:/],
    ["an oversized file", "x".repeat(70 * 1024), /too large/],
  ])("%s is unavailable with a bounded message and no rewrite", async (_name, raw, pattern) => {
    const dir = await temp.make();
    await writeFile(join(dir, STANCE_FILE), raw);
    const loaded = await loadStance(dir);
    expect(loaded.status).toBe("unavailable");
    if (loaded.status !== "unavailable") return;
    expect(loaded.error).toMatch(pattern);
    expect(loaded.error.length).toBeLessThanOrEqual(200);
    expect(await readFile(join(dir, STANCE_FILE), "utf8")).toBe(raw);
  });

  test("an unreadable path is unavailable rather than thrown", async () => {
    const dir = await temp.make();
    await mkdir(join(dir, STANCE_FILE));
    expect((await loadStance(dir)).status).toBe("unavailable");
  });
});

describe("history", () => {
  test("is append-only: earlier lines are never rewritten", async () => {
    const dir = await temp.make();
    await appendHistory(dir, [event("s-001"), event("s-002")]);
    const first = await readFile(join(dir, HISTORY_FILE), "utf8");
    await appendHistory(dir, [event("s-003")]);
    const second = await readFile(join(dir, HISTORY_FILE), "utf8");
    expect(second.startsWith(first)).toBe(true);
    expect(
      second
        .trim()
        .split("\n")
        .map((l) => (JSON.parse(l) as { id: string }).id),
    ).toEqual(["s-001", "s-002", "s-003"]);
  });

  test("an empty batch creates nothing", async () => {
    const dir = await temp.make();
    await appendHistory(dir, []);
    expect(await readdir(dir)).toEqual([]);
  });

  test("records carry metadata only, never statement or reason text", async () => {
    const dir = await temp.make();
    await appendHistory(dir, [event("s-001")]);
    const [record] = (await readFile(join(dir, HISTORY_FILE), "utf8"))
      .trim()
      .split("\n")
      .map((l) => JSON.parse(l) as Record<string, unknown>);
    expect(Object.keys(record).sort()).toEqual(["at", "event", "evidence_days", "id", "window"]);
  });
});
