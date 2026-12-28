// Cross-language specs-lock interop: the real TypeScript store (withLock/mutate) against the real Python
// `battuta-project checklist` CLI and battuta_project.specs_lock. Every lock is taken through its own side's
// real code path; the tests only look at the lock directory <realpath(specs)>.lock both sides must share.
// Everything lives in temporary directories under a temporary HOME.
import assert from "node:assert/strict";
import { type ChildProcess, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { mkdir, readFile, rm, stat, utimes } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, test } from "vitest";
import { fixture, input } from "./fixtures.ts";

const here = dirname(fileURLToPath(import.meta.url));
const cli = resolve(here, "../../project-context-cli/.venv/bin");
const pyClient = join(here, "interop/lock_client.py");
const tsClient = join(here, "interop/lock-client.ts");
const LOCKED = /checklist is locked.*unlock/is;
const HELD = /already being held/i;
const STALE_MS = 10_000;
const PY_WAIT_MS = 15_000;

const CHECKLIST = `# Interop checklist

## Goal

One purpose.

## Acceptance criteria (pass/fail)

C1. First criterion.

## Ordered todos

T1. First todo.
T2. Second todo.
`;

const sha = (text: string) => createHash("sha256").update(text).digest("hex");
const measured: Record<string, unknown> = {};
const note = (key: string, value: unknown) => {
  measured[key] = value;
  console.log(`MEASURED ${key} = ${JSON.stringify(value)}`);
};

/** A spawn that cannot start (a missing Python environment, say) fails the test now, not at its timeout. */
const startFailure = (command: string, error: Error) =>
  new Error(
    `Cannot start ${command}: ${error.message}. Create the environment first: uv sync --locked --project project-context-cli`,
  );
const exited = (child: ChildProcess, command: string) =>
  new Promise<void>((done, fail) => {
    child.on("error", (error) => fail(startFailure(command, error)));
    child.on("close", () => done());
  });

const live: ChildProcess[] = [];
const cleanups: Array<() => Promise<void>> = [];

afterEach(async () => {
  for (const child of live.splice(0)) child.kill("SIGKILL");
  for (const cleanup of cleanups.splice(0)) await cleanup();
});

async function setup() {
  const f = await fixture();
  cleanups.push(f.cleanup);
  await f.cos.initSpec(input);
  const saved = await f.manager.writeChecklist({ ...input, content: CHECKLIST });
  const specs = realpathSync(join(f.projects, "atlas/specs"));
  return {
    f,
    specs,
    lockDir: `${specs}.lock`,
    checklist: saved.path,
    saved,
    lockJson: join(specs, "api-design/lock.json"),
    progress: join(specs, "api-design/progress.json"),
  };
}
type Setup = Awaited<ReturnType<typeof setup>>;

const write = (s: Setup, content: string) => s.f.manager.writeChecklist({ ...input, content });

/** The real Python CLI, with HOME at the temporary root and no Linear token. */
function py(s: Setup, ...args: string[]) {
  const env: NodeJS.ProcessEnv = { ...process.env, HOME: s.f.root };
  delete env.LINEAR_API_TOKEN;
  const started = Date.now();
  return new Promise<{ code: number | null; out: string; ms: number }>((done, fail) => {
    const child = spawn(join(cli, "battuta-project"), args, { env });
    child.on("error", (error) => fail(startFailure("battuta-project", error)));
    live.push(child);
    let out = "";
    child.stdout.on("data", (data) => (out += data));
    child.stderr.on("data", (data) => (out += data));
    child.on("close", (code) => done({ code, out, ms: Date.now() - started }));
  });
}
const lockArgs = (s: Setup) => [
  "checklist",
  "lock",
  "--project",
  "atlas",
  "--spec",
  "api-design",
  "--spec-version",
  "v1",
  "--spec-sha256",
  sha(input.content),
  "--checklist-sha256",
  s.saved.sha256,
  "--by",
  "cos",
];
const tickArgs = [
  "checklist",
  "tick",
  "--project",
  "atlas",
  "--spec",
  "api-design",
  "--todo",
  "T1",
  "--by",
  "manager",
];
const tick = (s: Setup) => py(s, ...tickArgs);

/** A helper process that holds the specs lock through its own side's real code path. */
async function holder(side: "py" | "ts", specs: string, seconds?: number) {
  const args = ["hold", specs, ...(seconds === undefined ? [] : [String(seconds)])];
  const child =
    side === "py"
      ? spawn(join(cli, "python"), ["-I", pyClient, ...args])
      : spawn(process.execPath, [tsClient, ...args], { cwd: join(here, "..") });
  live.push(child);
  let out = "";
  let err = "";
  child.stderr.on("data", (data) => (err += data));
  const ready = new Promise<number>((done, fail) => {
    child.stdout.on("data", (data) => {
      out += data;
      const match = /READY (\d+)/.exec(out);
      if (match) done(Number(match[1]));
    });
    child.on("error", (error) => fail(startFailure(`${side} holder`, error)));
    child.on("close", () => fail(new Error(`${side} holder exited before READY: ${err}`)));
  });
  const closed = new Promise<string>((done) => child.on("close", () => done(out)));
  const readyAt = await ready;
  return {
    child,
    readyAt,
    out: () => out,
    closed,
    release: () => {
      child.stdin.end();
      return closed;
    },
    /** A crash: the process dies holding the lock and leaves its lock directory behind. */
    crash: async () => {
      child.kill("SIGKILL");
      await new Promise((done) => child.on("close", done));
    },
  };
}

const age = (path: string) => stat(path).then((s) => Date.now() - s.mtimeMs);
const sleep = (ms: number) => new Promise((done) => setTimeout(done, ms));

/** Time one TypeScript writer call (the real store mutate) and report how it ended. */
async function tsWrite(s: Setup, content: string) {
  const started = Date.now();
  try {
    await write(s, content);
    return { ok: true as const, ms: Date.now() - started, error: "" };
  } catch (error) {
    return { ok: false as const, ms: Date.now() - started, error: String(error) };
  }
}

async function untouched(s: Setup) {
  assert.equal(await readFile(s.checklist, "utf8"), CHECKLIST, "checklist.md must not be written");
}

describe("lock path", () => {
  test("both sides take <realpath(specs)>.lock, each through its own real code path", async () => {
    const s = await setup();
    assert.equal(s.lockDir, `${realpathSync(s.specs)}.lock`);
    for (const side of ["py", "ts"] as const) {
      assert.equal(existsSync(s.lockDir), false);
      const held = await holder(side, s.specs);
      assert.ok(existsSync(s.lockDir), `${side} holder must create ${s.lockDir}`);
      note(`lock path taken by ${side}`, s.lockDir);
      await held.release();
      assert.equal(existsSync(s.lockDir), false, `${side} holder must remove its lock on release`);
    }
  }, 30_000);
});

describe("live locks exclude each other", () => {
  test("1. Python holds, TypeScript refuses within its real window and never writes", async () => {
    const s = await setup();
    const held = await holder("py", s.specs);
    const result = await tsWrite(s, "Replacement while Python holds");
    assert.equal(result.ok, false);
    assert.match(result.error, HELD);
    await untouched(s);
    assert.ok(existsSync(s.lockDir), "the live Python lock is untouched");
    note("TS retry window against a live Python lock (ms)", result.ms);
    // Expected window: 40 retries, 10 ms growing by 1.2x to a 100 ms cap, about 3.2 s.
    expect(result.ms).toBeGreaterThan(2500);
    expect(result.ms).toBeLessThan(6000);
    await held.release();
    assert.equal((await tsWrite(s, "After release")).ok, true);
  }, 30_000);

  test("1b. Python holds briefly: TypeScript waits, then writes only after the release", async () => {
    const s = await setup();
    const held = await holder("py", s.specs, 1.5);
    const result = await tsWrite(s, "Written after Python released");
    const releasing = Number(/RELEASING (\d+)/.exec(await held.closed)![1]);
    assert.equal(result.ok, true, result.error);
    assert.ok(
      (await stat(s.checklist)).mtimeMs >= releasing,
      "the write must follow the Python release",
    );
    assert.equal(await readFile(s.checklist, "utf8"), "Written after Python released");
    note("TS waited for a 1.5 s Python hold (ms)", result.ms);
  }, 30_000);

  test("2. TypeScript holds, Python refuses within its bounded wait, then succeeds after release", async () => {
    const s = await setup();
    assert.equal((await py(s, ...lockArgs(s))).code, 0);
    const held = await holder("ts", s.specs);
    const refused = await tick(s);
    assert.notEqual(refused.code, 0);
    assert.match(refused.out, /could not take the specs lock within 15s/);
    assert.equal(
      existsSync(s.progress),
      false,
      "progress.json must not be written while the lock is live",
    );
    assert.ok(existsSync(s.lockDir), "the live TypeScript lock is untouched");
    note("Python wait against a live TS lock (ms)", refused.ms);
    expect(refused.ms).toBeGreaterThan(PY_WAIT_MS - 500);
    expect(refused.ms).toBeLessThan(PY_WAIT_MS + 3000);
    await held.release();
    const done = await tick(s);
    assert.equal(done.code, 0, done.out);
    assert.ok(existsSync(s.progress));
    note("Python tick after TS release (ms)", done.ms);
  }, 60_000);

  test("2b. TypeScript releases while Python waits: Python gets the lock after the release", async () => {
    const s = await setup();
    assert.equal((await py(s, ...lockArgs(s))).code, 0);
    const held = await holder("ts", s.specs, 2);
    const result = await tick(s);
    const releasing = Number(/RELEASING (\d+)/.exec(await held.closed)![1]);
    assert.equal(result.code, 0, result.out);
    assert.ok(
      (await stat(s.progress)).mtimeMs >= releasing,
      "the Python write must follow the TS release",
    );
    note("Python waited for a 2 s TS hold (ms)", result.ms);
  }, 60_000);
});

describe("checklist guard across languages", () => {
  test("3. after Python `checklist lock`, a TypeScript checklist change is refused and others are allowed", async () => {
    const s = await setup();
    const locking = await py(s, ...lockArgs(s));
    assert.equal(locking.code, 0, locking.out);
    assert.ok(existsSync(s.lockJson));
    await assert.rejects(write(s, "Replacement"), LOCKED);
    await untouched(s);
    const review = await s.f.manager.writeReview({
      ...input,
      spec_version: "v1",
      checklist_sha256: s.saved.sha256,
    });
    assert.equal(await readFile(review.path, "utf8"), input.content);
    await s.f.cos.updateSpec({ ...input, content: "Second version" });
    await untouched(s);
    // A Python tick on the locked checklist still works and leaves the checklist file alone.
    assert.equal((await tick(s)).code, 0);
    await untouched(s);
  }, 60_000);
});

describe("unlock across languages", () => {
  test("3b. after Python `checklist unlock` a TypeScript checklist change is allowed; after Python locks again it is refused", async () => {
    const s = await setup();
    assert.equal((await py(s, ...lockArgs(s))).code, 0);
    assert.equal(
      (
        await py(
          s,
          "checklist",
          "unlock",
          "--project",
          "atlas",
          "--spec",
          "api-design",
          "--spec-version",
          "v2",
          "--by",
          "cos",
        )
      ).code,
      0,
    );
    assert.equal(existsSync(s.lockJson), false);
    const edited = CHECKLIST.replace("First criterion.", "First criterion, reworded.");
    const changed = await write(s, edited);
    assert.equal(await readFile(s.checklist, "utf8"), edited);
    const relock = await py(
      s,
      ...lockArgs(s).map((arg) =>
        arg === "v1" ? "v2" : arg === s.saved.sha256 ? changed.sha256 : arg,
      ),
    );
    assert.equal(relock.code, 0, relock.out);
    await assert.rejects(
      write(s, CHECKLIST.replace("First criterion.", "First criterion, changed again.")),
      LOCKED,
    );
    assert.equal(await readFile(s.checklist, "utf8"), edited);
  }, 60_000);
});

describe("stale locks", () => {
  test("4. a Python process crashes holding the lock: TypeScript refuses before stale and takes over after", async () => {
    const s = await setup();
    const held = await holder("py", s.specs);
    await held.crash();
    assert.ok(existsSync(s.lockDir), "a crashed holder leaves its lock directory behind");
    const crashedAt = Date.now();
    const startAge = await age(s.lockDir);

    // (a) before the lock is stale, the TypeScript writer refuses with a clear error and writes nothing.
    const before = await tsWrite(s, "Written before stale");
    assert.equal(before.ok, false);
    assert.match(before.error, HELD);
    await untouched(s);
    assert.ok(existsSync(s.lockDir), "the unexpired lock is not removed");
    note("4a TS refusal before stale: window (ms)", before.ms);
    note("4a lock age at TS refusal end (ms)", await age(s.lockDir));
    expect(await age(s.lockDir)).toBeLessThan(STALE_MS);

    // (b) once stale (mtime older than 10 s), a new call takes over with no manual cleanup.
    await sleep(Math.max(0, STALE_MS + 500 - (await age(s.lockDir))));
    const ageAtCall = await age(s.lockDir);
    const after = await tsWrite(s, "Written after stale");
    note("4b lock age when the TS call started (ms)", ageAtCall);
    note("4b TS call after stale: outcome", after.ok ? "succeeded" : `failed: ${after.error}`);
    note("4b TS call after stale: elapsed (ms)", after.ms);
    note("4b crash to takeover (ms)", Date.now() - crashedAt);
    note("4 lock age right after the crash (ms)", startAge);
    assert.equal(after.ok, true, after.error);
    assert.equal(await readFile(s.checklist, "utf8"), "Written after stale");
    assert.equal(existsSync(s.lockDir), false, "the new holder released its own lock");
  }, 60_000);

  test("5. a TypeScript process crashes holding the lock: Python refuses a short wait, then reclaims within 15 s", async () => {
    const s = await setup();
    assert.equal((await py(s, ...lockArgs(s))).code, 0);
    const held = await holder("ts", s.specs);
    await held.crash();
    assert.ok(existsSync(s.lockDir), "a crashed holder leaves its lock directory behind");
    const crashedAt = Date.now();

    // (a) before stale, a Python waiter with a short wait refuses with a clear error and writes nothing.
    const log = join(s.f.root, "short-wait.log");
    const short = await runWaiter("py", s.specs, log, "short", {
      goInMs: 0,
      holdMs: 0,
      waitSeconds: 2,
    });
    assert.match(short, /^refused short \d+ could not take the specs lock within 2s/m);
    assert.ok(existsSync(s.lockDir), "the unexpired lock is not removed");
    await untouched(s);

    // (b) the real CLI waits up to 15 s, longer than the 10 s stale threshold, and takes over by itself.
    const result = await tick(s);
    note("5 Python wait for a crashed TS lock (ms)", result.ms);
    note("5 crash to Python takeover (ms)", Date.now() - crashedAt);
    assert.equal(result.code, 0, result.out);
    assert.ok(existsSync(s.progress));
    assert.equal(
      existsSync(s.lockDir),
      false,
      "no manual cleanup, and the Python lock was released",
    );
    expect(Date.now() - crashedAt).toBeGreaterThan(STALE_MS - 1000);
    expect(result.ms).toBeLessThan(PY_WAIT_MS);
  }, 60_000);
});

type Side = "py" | "ts";

/** Start a waiter helper on `specs`; resolve with its log once it exits. */
async function runWaiter(
  side: Side,
  specs: string,
  log: string,
  id: string,
  opts: { goInMs: number; holdMs: number; waitSeconds?: number },
) {
  const go = String(Date.now() + opts.goInMs);
  const args = ["wait", specs, go, id, log, String(opts.holdMs)];
  const child =
    side === "py"
      ? spawn(join(cli, "python"), ["-I", pyClient, ...args, String(opts.waitSeconds ?? 20)])
      : spawn(process.execPath, [tsClient, ...args], { cwd: join(here, "..") });
  live.push(child);
  await exited(child, `${side} waiter`);
  return existsSync(log) ? readFileSync(log, "utf8") : "";
}

/** Two waiters released at the same instant on one stale lock. */
async function race(root: string, specs: string, sides: [Side, Side], trial: number) {
  const log = join(root, `race-${sides.join("-")}-${trial}.log`);
  const lock = `${specs}.lock`;
  await mkdir(lock);
  const old = new Date(Date.now() - 60_000);
  await utimes(lock, old, old);
  const go = String(Date.now() + 2500);
  const children = sides.map((side, index) => {
    const args = ["wait", specs, go, `${side}${index}`, log, "600"];
    const child =
      side === "py"
        ? spawn(join(cli, "python"), ["-I", pyClient, ...args, "20"])
        : spawn(process.execPath, [tsClient, ...args], { cwd: join(here, "..") });
    live.push(child);
    return exited(child, `${side} waiter`);
  });
  await Promise.all(children);
  const lines = readFileSync(log, "utf8").trim().split("\n");
  const enters = lines.filter((l) => l.startsWith("enter")).map((l) => l.split(" "));
  const exits = lines.filter((l) => l.startsWith("exit")).map((l) => l.split(" "));
  const refused = lines.filter((l) => l.startsWith("refused"));
  // Overlap: one waiter entered before the other had left.
  const intervals = enters.map(([, id, at]) => ({
    id,
    enter: Number(at),
    exit: Number(exits.find((e) => e[1] === id)?.[2]),
  }));
  const overlap =
    intervals.length === 2 &&
    intervals[0].enter < intervals[1].exit &&
    intervals[1].enter < intervals[0].exit;
  return { intervals, refused, overlap, lines, lockLeft: existsSync(lock) };
}

describe("two waiters on one stale lock", () => {
  test.each([
    ["py", "py"],
    ["ts", "ts"],
    ["py", "ts"],
  ] as Array<[Side, Side]>)(
    "6. %s + %s: only one holds the lock at a time",
    async (a, b) => {
      const s = await setup();
      const trials = Number(process.env.INTEROP_RACE_TRIALS ?? 12);
      let overlaps = 0;
      const gaps: number[] = [];
      for (let trial = 0; trial < trials; trial++) {
        const result = await race(s.f.root, s.specs, [a, b], trial);
        if (result.overlap) {
          overlaps++;
          console.log(`OVERLAP ${a}+${b} trial ${trial}: ${result.lines.join(" | ")}`);
        }
        assert.equal(result.lockLeft, false, "the lock must be released at the end");
        assert.deepEqual(result.refused, [], `a waiter was refused: ${result.refused.join(" | ")}`);
        assert.equal(result.intervals.length, 2, "each waiter gets the lock in turn");
        gaps.push(Math.abs(result.intervals[0].enter - result.intervals[1].enter));
        await rm(`${s.specs}.lock`, { recursive: true, force: true });
      }
      note(`6 ${a}+${b}: trials, overlaps`, [trials, overlaps]);
      note(`6 ${a}+${b}: gap between the two entries (ms, min/max)`, [
        Math.min(...gaps),
        Math.max(...gaps),
      ]);
      assert.equal(
        overlaps,
        0,
        `${overlaps} of ${trials} trials had both waiters hold the stale lock at once`,
      );
    },
    Math.max(120_000, Number(process.env.INTEROP_RACE_TRIALS ?? 12) * 8_000),
  );
});
