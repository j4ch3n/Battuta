import { describe, expect, test } from "vitest";
import {
  DREAM_CRON,
  DREAM_JOB_ID,
  DREAM_JOB_NAME,
  DREAM_PROMPT,
  reconcileDreamSchedule,
} from "../dream-schedule.ts";
import {
  STANCE_CRON,
  STANCE_JOB_ID,
  STANCE_JOB_NAME,
  STANCE_PROMPT,
  ownedStanceTask,
  reconcileStanceSchedule,
} from "../cos-stance-schedule.ts";
import type { SchedulerStore } from "../scheduler-store.ts";

const now = "2026-12-03T12:00:00.000Z";
const empty = (): SchedulerStore => ({ version: 2, revision: 4, tasks: [] });
const other = {
  id: "other",
  action: "notify" as const,
  type: "once" as const,
  schedule: "+5m",
  message: "Hello",
  scope: "session" as const,
  status: "pending" as const,
  enabled: true,
  sessionFile: "/session",
};

describe("stance schedule", () => {
  test("creates one owned weekly task and leaves other tasks untouched", () => {
    const output = reconcileStanceSchedule({ ...empty(), tasks: [other] }, now);
    expect(output.revision).toBe(5);
    expect(output.tasks[0]).toEqual(other);
    expect(output.tasks).toHaveLength(2);
    expect(output.tasks[1]).toMatchObject({
      id: STANCE_JOB_ID,
      name: STANCE_JOB_NAME,
      action: "prompt",
      type: "cron",
      scope: "global",
      enabled: true,
      createdAt: now,
    });
    expect(ownedStanceTask(output.tasks[1])).toBe(true);
    expect(ownedStanceTask(other)).toBe(false);
  });

  test("an existing owned task is left alone, including local state", () => {
    const created = reconcileStanceSchedule(empty(), now);
    created.tasks[0] = { ...created.tasks[0], enabled: false, runCount: 3, lastRun: now };
    const before = JSON.stringify(created);
    expect(reconcileStanceSchedule(created, now)).toBe(created);
    expect(JSON.stringify(created)).toBe(before);
  });

  const conflict = (patch: Record<string, unknown>) => ({
    id: STANCE_JOB_ID,
    name: STANCE_JOB_NAME,
    action: "prompt" as const,
    type: "cron" as const,
    schedule: STANCE_CRON,
    scope: "global" as const,
    status: "pending" as const,
    enabled: true,
    prompt: STANCE_PROMPT,
    ...patch,
  });

  test.each([
    ["same id, different schedule", { schedule: "0 0 3 * * *" }],
    ["same id, different prompt", { prompt: "Other" }],
    ["same name, different id", { id: "someone-else" }],
    ["same id, different name", { name: "other-name" }],
    ["same id, session scope", { scope: "session" }],
  ])("throws on a conflicting task: %s", (_name, patch) => {
    const store = { ...empty(), tasks: [conflict(patch)] };
    const before = JSON.stringify(store);
    expect(() => reconcileStanceSchedule(store, now)).toThrow("ownership conflict");
    expect(JSON.stringify(store)).toBe(before);
  });

  test("throws when the id and the name belong to two different tasks", () => {
    const store = {
      ...empty(),
      tasks: [conflict({ name: "x" }), conflict({ id: "y" })],
    };
    expect(() => reconcileStanceSchedule(store, now)).toThrow("ownership conflict");
  });
});

describe("independence from the dream", () => {
  test("shares no id, name, prompt or cron with the dream job", () => {
    expect(STANCE_JOB_ID).not.toBe(DREAM_JOB_ID);
    expect(STANCE_JOB_NAME).not.toBe(DREAM_JOB_NAME);
    expect(STANCE_PROMPT).not.toBe(DREAM_PROMPT);
    expect(STANCE_CRON).not.toBe(DREAM_CRON);
  });

  test("never references dream task ids or dream state paths", () => {
    const task = reconcileStanceSchedule(empty(), now).tasks[0];
    const serialised = JSON.stringify(task);
    expect(serialised).not.toContain(DREAM_JOB_ID);
    expect(serialised).not.toContain(DREAM_JOB_NAME);
    expect(serialised).not.toMatch(/dream\.lock|battuta-memory-dream|dream-state/);
  });

  test("the two reconcilers coexist in either order without touching each other", () => {
    const a = reconcileDreamSchedule(reconcileStanceSchedule(empty(), now), now);
    const b = reconcileStanceSchedule(reconcileDreamSchedule(empty(), now), now);
    for (const store of [a, b]) {
      expect(store.tasks.map((task) => task.id).sort()).toEqual(
        [DREAM_JOB_ID, STANCE_JOB_ID].sort(),
      );
      expect(reconcileStanceSchedule(store, now)).toBe(store);
      expect(reconcileDreamSchedule(store, now)).toBe(store);
    }
  });
});
