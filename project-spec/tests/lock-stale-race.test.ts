// Stale-lock takeover of the TypeScript specs lock (withLock). A waiter that saw a stale lock and is held back
// before removing it must not remove the lock another waiter took in the meantime.
import assert from "node:assert/strict";
import { mkdir, mkdtemp, realpath, rm, stat, utimes } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, expect, test } from "vitest";
import { withLock } from "../store/transactions.ts";

let root: string;
let specs: string;
let lockDir: string;

beforeEach(async () => {
  root = await mkdtemp(join(tmpdir(), "battuta-lock-"));
  specs = join(root, "specs");
  await mkdir(specs);
  lockDir = `${await realpath(specs)}.lock`;
});

afterEach(async () => {
  await rm(root, { recursive: true, force: true });
  await rm(lockDir, { recursive: true, force: true });
  await rm(`${lockDir}.guard`, { recursive: true, force: true });
});

async function makeStale(path: string) {
  await mkdir(path);
  const old = new Date(Date.now() - 60_000);
  await utimes(path, old, old);
}

test("a waiter held back after seeing a stale lock cannot remove the lock another waiter took meanwhile", async () => {
  await makeStale(lockDir);
  let seen!: () => void;
  let resume!: () => void;
  const seenStale = new Promise<void>((done) => (seen = done));
  const gate = new Promise<void>((done) => (resume = done));
  let held = false;
  let enteredA = false;
  const a = withLock(
    { specs },
    () => {
      enteredA = true;
      return Promise.resolve();
    },
    {
      afterStaleCheck: async (stale) => {
        if (!stale || held) return;
        held = true;
        seen();
        await gate;
      },
    },
  ).then(
    () => "acquired",
    (error: Error) => error.message,
  );
  await seenStale;

  let releaseB!: () => void;
  let bHolds!: () => void;
  const bGate = new Promise<void>((done) => (releaseB = done));
  const bTaken = new Promise<void>((done) => (bHolds = done));
  const b = withLock({ specs }, async () => {
    bHolds();
    await bGate;
  });
  try {
    await bTaken; // waiter B took the stale lock over while A is held back
    resume();
    const outcome = await a;
    assert.equal(enteredA, false, "waiter A must not enter while waiter B holds the lock");
    assert.match(outcome, /already being held/i);
    await expect(stat(lockDir)).resolves.toBeTruthy(); // B's lock survived A's resume
  } finally {
    resume();
    releaseB();
    await b.catch(() => undefined);
  }
  await expect(stat(lockDir)).rejects.toMatchObject({ code: "ENOENT" });
  await expect(stat(`${lockDir}.guard`)).rejects.toMatchObject({ code: "ENOENT" }); // no guard left behind
}, 30_000);

test("a leftover guard refuses naming it and removes neither the stale lock nor the guard", async () => {
  await makeStale(lockDir);
  const guard = `${lockDir}.guard`;
  await mkdir(guard); // a crashed takeover left it behind
  let entered = false;
  await expect(
    withLock({ specs }, () => {
      entered = true;
      return Promise.resolve();
    }),
  ).rejects.toThrow(guard);
  assert.equal(entered, false);
  await expect(stat(lockDir)).resolves.toBeTruthy();
  await expect(stat(guard)).resolves.toBeTruthy();
}, 30_000);
