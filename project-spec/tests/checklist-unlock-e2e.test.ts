// End to end: the real TypeScript writer and the real `battuta-project checklist` CLI through the change route
// (lock, tick, judge, unlock, rewrite one criterion, lock again, carry-over, judge, check). Everything lives in
// a temporary HOME and project; the CLI runs without LINEAR_API_TOKEN; the commit is real, in a temporary repo.
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync } from "node:fs";
import { readFile, readdir, writeFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, describe, test } from "vitest";
import { fixture, input } from "./fixtures.ts";

const cli = join(
  resolve(dirname(fileURLToPath(import.meta.url)), "../../project-context-cli/.venv/bin"),
  "battuta-project",
);
const LOCKED = /checklist is locked.*unlock/is;

interface Pending {
  target_version: string;
  unlocked_by: string;
  unlocked_at: string;
  archived_to: string;
}
interface Carried {
  carried_from: string;
}
interface Progress {
  criteria: Record<string, Carried>;
  todos: Record<string, Carried>;
}
interface Checked {
  reasons: string[];
}
interface Item {
  id: string;
  state: string;
}
interface Shown {
  criteria: Item[];
  todos: Item[];
}

const checklist = (c2: string) => `# E2E checklist

## Goal

One purpose.

## Acceptance criteria (pass/fail)

C1. First criterion.
C2. ${c2}

## Ordered todos

T1. First todo.
T2. Second todo.
`;
const sha = (text: string) => createHash("sha256").update(text).digest("hex");
const measured: Record<string, number> = {};
const cleanups: Array<() => Promise<void>> = [];
afterEach(async () => {
  for (const cleanup of cleanups.splice(0)) await cleanup();
});

async function setup() {
  const f = await fixture();
  cleanups.push(f.cleanup);
  const code = join(f.projects, "atlas/code");
  const git = (...args: string[]) =>
    execFileSync("git", ["-C", code, "-c", "user.name=t", "-c", "user.email=t@t.test", ...args], {
      env: {
        PATH: process.env.PATH,
        HOME: f.root,
        GIT_CONFIG_GLOBAL: "/dev/null",
        GIT_CONFIG_NOSYSTEM: "1",
      },
      encoding: "utf8",
    }).trim();
  git("init", "-q");
  await writeFile(join(code, "a.txt"), "a");
  git("add", "a.txt");
  git("commit", "-q", "-m", "first");
  const commit = git("rev-parse", "HEAD");

  const spec = (content: string) => ({ ...input, content });
  await f.cos.initSpec(spec("# API v1\n"));
  const v2 = await f.cos.updateSpec(spec("# API v2\n"));
  const first = await f.manager.writeChecklist(spec(checklist("Second criterion.")));
  const folder = join(f.projects, "atlas/specs/api-design");

  const run = (name: string, ...args: string[]) => {
    const env: NodeJS.ProcessEnv = { ...process.env, HOME: f.root };
    delete env.LINEAR_API_TOKEN;
    const started = Date.now();
    return new Promise<{ code: number | null; out: string; ms: number }>((done, fail) => {
      const child = spawn(
        cli,
        ["checklist", name, "--project", "atlas", "--spec", "api-design", ...args],
        {
          env,
        },
      );
      // A spawn that cannot start (a missing Python environment, say) fails the test now, not at its timeout.
      child.on("error", (error) =>
        fail(
          new Error(
            `Cannot start battuta-project: ${error.message}. Create the environment first: uv sync --locked --project project-context-cli`,
          ),
        ),
      );
      let out = "";
      child.stdout.on("data", (data) => (out += data));
      child.stderr.on("data", (data) => (out += data));
      child.on("close", (code) => {
        measured[`${name} ${args[0] ?? ""}`.trim()] = Date.now() - started;
        done({ code, out, ms: Date.now() - started });
      });
    });
  };
  const lock = (version: string, specSha: string, checklistSha: string) =>
    run(
      "lock",
      "--spec-version",
      version,
      "--spec-sha256",
      specSha,
      "--checklist-sha256",
      checklistSha,
      "--by",
      "cos",
    );
  const tick = (todo: string) => run("tick", "--todo", todo, "--by", "coder");
  const judge = (criterion: string) =>
    run(
      "judge",
      "--criterion",
      criterion,
      "--verdict",
      "pass",
      "--evidence",
      `ok ${criterion}`,
      "--commit",
      commit,
      "--by",
      "reviewer",
    );
  const json = async <T>(path: string) =>
    JSON.parse(await readFile(join(folder, path), "utf8")) as T;

  /** Lock v2, tick both todos and pass both criteria. */
  async function lockedAndJudged() {
    assert.equal((await lock("v2", v2.sha256, first.sha256)).code, 0);
    for (const todo of ["T1", "T2"]) assert.equal((await tick(todo)).code, 0);
    for (const criterion of ["C1", "C2"]) assert.equal((await judge(criterion)).code, 0);
    assert.equal((await run("check")).code, 0);
  }
  return { f, spec, v2, first, folder, run, lock, tick, judge, json, lockedAndJudged };
}

describe("the change route end to end", () => {
  test("unlock, rewrite C2, lock v3: C2 starts open, C1, T1 and T2 are carried, judging C2 closes the check", async () => {
    const t = await setup();
    const started = Date.now();
    await t.lockedAndJudged();
    const archivedProgress = await readFile(join(t.folder, "progress.json"), "utf8");

    const unlocking = await t.run("unlock", "--spec-version", "v3", "--by", "cos");
    assert.equal(unlocking.code, 0, unlocking.out);
    assert.equal(existsSync(join(t.folder, "lock.json")), false);
    const pending = await t.json<Pending>("unlock.json");
    assert.deepEqual(Object.keys(pending).sort(), [
      "archived_to",
      "target_version",
      "unlocked_at",
      "unlocked_by",
    ]);
    assert.equal(pending.target_version, "v3");
    assert.equal(pending.unlocked_by, "cos");
    assert.match(pending.unlocked_at, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/);
    assert.equal(
      await readFile(join(t.folder, pending.archived_to, "progress.json"), "utf8"),
      archivedProgress,
    );
    assert.deepEqual((await readdir(join(t.folder, pending.archived_to))).sort(), [
      "checklist.md",
      "lock.json",
      "progress.json",
    ]);

    // Unlocked: the archived passes are not current, and ticking is refused.
    const unlockedCheck = await t.run("check", "--json");
    assert.equal(unlockedCheck.code, 1);
    assert.equal(
      (JSON.parse(unlockedCheck.out) as Checked).reasons[0],
      "unlocked: lock to the new version to continue",
    );
    assert.equal((await t.tick("T1")).code, 1);

    // The TypeScript writer is allowed again while unlocked.
    const rewritten = await t.f.manager.writeChecklist(
      t.spec(checklist("Second criterion, reworded.")),
    );
    assert.match(await readFile(rewritten.path, "utf8"), /Second criterion, reworded\./);
    const v3 = await t.f.cos.updateSpec(t.spec("# API v3\n"));

    const older = await t.lock("v2", v3.sha256, rewritten.sha256);
    assert.equal(older.code, 1, "an older version than the unlock target is refused");
    assert.equal(existsSync(join(t.folder, "lock.json")), false);
    const relock = await t.lock("v3", v3.sha256, rewritten.sha256);
    assert.equal(relock.code, 0, relock.out);
    assert.equal(existsSync(join(t.folder, "unlock.json")), false);

    const progress = await t.json<Progress>("progress.json");
    assert.deepEqual(Object.keys(progress.criteria), ["C1"]);
    assert.deepEqual(Object.keys(progress.todos).sort(), ["T1", "T2"]);
    for (const entry of [progress.criteria.C1, progress.todos.T1, progress.todos.T2])
      assert.equal(entry.carried_from, pending.archived_to);

    const open = await t.run("check", "--json");
    assert.equal(open.code, 1, open.out);
    const reasons: string[] = (JSON.parse(open.out) as Checked).reasons;
    assert.equal(reasons.length, 1);
    assert.match(reasons[0], /^C2: no verdict recorded/);
    const shown = JSON.parse((await t.run("show", "--json")).out) as Shown;
    assert.deepEqual(
      [...shown.criteria, ...shown.todos].map((item: { id: string; state: string }) => [
        item.id,
        item.state,
      ]),
      [
        ["C1", "pass"],
        ["C2", "open"],
        ["T1", "done"],
        ["T2", "done"],
      ],
    );

    assert.equal((await t.judge("C2")).code, 0);
    const closed = await t.run("check");
    assert.equal(closed.code, 0, closed.out);
    measured["whole flow"] = Date.now() - started;
    for (const [key, ms] of Object.entries(measured)) console.log(`MEASURED ${key} = ${ms} ms`);
  }, 180_000);

  test("a failed unlock leaves the spec locked: lock.json present, check passes, tick works, writer still refused", async () => {
    const t = await setup();
    await t.lockedAndJudged();
    const lockBefore = await readFile(join(t.folder, "lock.json"), "utf8");
    const progressBefore = await readFile(join(t.folder, "progress.json"), "utf8");
    await writeFile(join(t.folder, "history"), "not a directory"); // the archive step cannot create its folder

    const failed = await t.run("unlock", "--spec-version", "v3", "--by", "cos");
    assert.equal(failed.code, 1);
    assert.match(failed.out, /still locked/);
    assert.equal(await readFile(join(t.folder, "lock.json"), "utf8"), lockBefore);
    assert.equal(await readFile(join(t.folder, "progress.json"), "utf8"), progressBefore);
    assert.equal(existsSync(join(t.folder, "unlock.json")), false);
    assert.equal(await readFile(join(t.folder, "history"), "utf8"), "not a directory");

    assert.equal((await t.run("check")).code, 0);
    assert.equal((await t.tick("T1")).code, 0);
    await assert.rejects(t.f.manager.writeChecklist(t.spec(checklist("Changed."))), LOCKED);
    assert.equal(sha(await readFile(join(t.folder, "checklist.md"), "utf8")), t.first.sha256);
  }, 120_000);
});
