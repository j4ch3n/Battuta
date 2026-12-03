import type { SchedulerStore } from "./scheduler-store.ts";

// Weekly, Monday 06:15 local: after the 05:30 dream window, with its own task, never the dream's.
export const STANCE_CRON = "0 15 6 * * 1";

export const STANCE_JOB_ID = "battuta-cos-stance-weekly";
export const STANCE_JOB_NAME = "weekly-cos-stance";
export const STANCE_PROMPT =
  "Run the weekly CoS stance review: update my working stance from recent conversations using the evidence rules, and tell the owner only what changed. Do not repeat private conversation text.";

export function ownedStanceTask(task: SchedulerStore["tasks"][number]): boolean {
  return (
    task.id === STANCE_JOB_ID &&
    task.name === STANCE_JOB_NAME &&
    task.action === "prompt" &&
    task.type === "cron" &&
    task.schedule === STANCE_CRON &&
    task.scope === "global" &&
    task.prompt === STANCE_PROMPT &&
    task.cwd === undefined &&
    task.sessionFile === undefined &&
    task.expiresAt === undefined &&
    task.maxRuns === undefined
  );
}

export function reconcileStanceSchedule(store: SchedulerStore, now: string): SchedulerStore {
  const matching = store.tasks.filter(
    (task) => task.id === STANCE_JOB_ID || task.name === STANCE_JOB_NAME,
  );
  if (matching.length > 1 || matching.some((task) => !ownedStanceTask(task)))
    throw new Error("CoS stance job ownership conflict");
  if (matching.length) return store;
  return {
    ...store,
    revision: store.revision + 1,
    tasks: [
      ...store.tasks,
      {
        id: STANCE_JOB_ID,
        name: STANCE_JOB_NAME,
        action: "prompt",
        type: "cron",
        schedule: STANCE_CRON,
        scope: "global",
        status: "pending",
        enabled: true,
        prompt: STANCE_PROMPT,
        createdAt: now,
        runCount: 0,
      },
    ],
  };
}
