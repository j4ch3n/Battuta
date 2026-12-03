import { execFile } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";
import { afterEach, expect, test } from "vitest";
import { STANCE_JOB_ID, STANCE_PROMPT, ownedStanceTask } from "../cos-stance-schedule.ts";
import { ownedDreamTask, reconcileDreamSchedule } from "../dream-schedule.ts";
import { initializeSchedulerStore, readSchedulerStore } from "../scheduler-store.ts";

const dirs: string[] = [];
afterEach(async () => {
  await Promise.all(dirs.splice(0).map((dir) => rm(dir, { recursive: true, force: true })));
});

async function workspace() {
  const dir = await mkdtemp(join(tmpdir(), "stance-setup-"));
  dirs.push(dir);
  return { dir, store: join(dir, "jobs.json") };
}

function configure(dir: string, store: string, release = false) {
  return promisify(execFile)(
    process.execPath,
    ["configure-dream.mjs", dir, ...(release ? ["--release"] : [])],
    { env: { ...process.env, PI_SCHEDULER_STATE_FILE: store } },
  );
}

test("dev setup adds one stance task next to the dream task and is idempotent", async () => {
  const { dir, store } = await workspace();
  await initializeSchedulerStore(store);
  await configure(dir, store);
  const first = await readFile(store, "utf8");
  const tasks = (await readSchedulerStore(store)).tasks;
  expect(tasks.filter(ownedStanceTask)).toHaveLength(1);
  expect(tasks.filter(ownedDreamTask)).toHaveLength(1);
  expect(tasks).toHaveLength(2);
  await configure(dir, store);
  expect(await readFile(store, "utf8")).toBe(first);
});

test("dev setup leaves an existing dream task byte-identical", async () => {
  const { dir, store } = await workspace();
  const seeded = reconcileDreamSchedule(
    { version: 2, revision: 0, tasks: [] },
    "2026-12-01T00:00:00.000Z",
  );
  await writeFile(store, JSON.stringify(seeded, null, 2) + "\n");
  await configure(dir, store);
  const after = await readSchedulerStore(store);
  expect(after.tasks[0]).toEqual(seeded.tasks[0]);
  expect(after.tasks.map((task) => task.id)).toEqual([seeded.tasks[0].id, STANCE_JOB_ID]);
});

test("release setup creates the store with both tasks", async () => {
  const { dir, store } = await workspace();
  const { stdout } = await configure(dir, store, true);
  expect(JSON.parse(stdout)).toEqual([{ path: store, created: true }]);
  const tasks = (await readSchedulerStore(store)).tasks;
  expect(tasks.filter(ownedDreamTask)).toHaveLength(1);
  expect(tasks.filter(ownedStanceTask)).toHaveLength(1);
  expect(tasks).toHaveLength(2);
});

test("a conflicting stance task stops setup with the ownership error and writes nothing", async () => {
  const { dir, store } = await workspace();
  await initializeSchedulerStore(store);
  const current = await readSchedulerStore(store);
  const conflicting = {
    ...reconcileDreamSchedule({ ...current, tasks: [] }, "2026-12-01T00:00:00.000Z").tasks[0],
    id: STANCE_JOB_ID,
    name: "weekly-cos-stance",
    schedule: "0 0 9 * * 1",
    prompt: `${STANCE_PROMPT} Also something else.`,
  };
  await writeFile(store, JSON.stringify({ ...current, tasks: [conflicting] }, null, 2) + "\n");
  const before = await readFile(store, "utf8");
  await expect(configure(dir, store)).rejects.toThrow(/ownership conflict/);
  expect(await readFile(store, "utf8")).toBe(before);
});
