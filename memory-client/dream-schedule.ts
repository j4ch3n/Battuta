import type { SchedulerStore } from "./scheduler-store.ts";

export const DREAM_HOUR = 5;
export const DREAM_MINUTE = 30;
export const DREAM_CRON = "0 30 5 * * *";

export const DREAM_JOB_ID = "battuta-memory-dream";
export const DREAM_JOB_NAME = "nightly-memory-dream";
export const DREAM_PROMPT =
  "Call memory_dream exactly once. Expect started, already_running or lock_found. For started, tell the owner the dream has started; its result follows later as a memory-dream message. For lock_found, tell the owner when the lock was taken and ask whether to clear it and rerun. When the memory-dream result arrives, report its status and counts honestly, without inventing a summary. Do not request or repeat private dream reflections.";

export function ownedDreamTask(task: SchedulerStore["tasks"][number]): boolean {
  return (
    task.id === DREAM_JOB_ID &&
    task.name === DREAM_JOB_NAME &&
    task.action === "prompt" &&
    task.type === "cron" &&
    task.schedule === DREAM_CRON &&
    task.scope === "global" &&
    task.prompt === DREAM_PROMPT &&
    task.cwd === undefined &&
    task.sessionFile === undefined &&
    task.expiresAt === undefined &&
    task.maxRuns === undefined
  );
}

export function reconcileDreamSchedule(store: SchedulerStore, now: string): SchedulerStore {
  const matching = store.tasks.filter(
    (task) => task.id === DREAM_JOB_ID || task.name === DREAM_JOB_NAME,
  );
  if (matching.length > 1 || matching.some((task) => !ownedDreamTask(task)))
    throw new Error("Dream job ownership conflict");
  if (matching.length) return store;
  return {
    ...store,
    revision: store.revision + 1,
    tasks: [
      ...store.tasks,
      {
        id: DREAM_JOB_ID,
        name: DREAM_JOB_NAME,
        action: "prompt",
        type: "cron",
        schedule: DREAM_CRON,
        scope: "global",
        status: "pending",
        enabled: true,
        prompt: DREAM_PROMPT,
        createdAt: now,
        runCount: 0,
      },
    ],
  };
}
