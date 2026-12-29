import type { DelegateSettings, Difficulty, Effort, HarnessName, WorkerType } from "./contracts.ts";

export interface DelegatePlan {
  harness: HarnessName;
  model: string;
  effort: Effort;
}

/** The only harnesses a worker may run; the lifecycle table never names another. */
export const WORKER_HARNESSES: readonly string[] = ["claude", "agy"];

type Row = { harness: HarnessName; model: string };

/** The worker type's rows of delegate.models, by mode; undefined when the type does not delegate. */
export function rowsFor(settings: DelegateSettings, workerType: WorkerType) {
  return (settings.models as Partial<Record<WorkerType, Record<string, Row>>>)[workerType];
}

/** The harness and model of the mode's row, and the effort of the assignment's difficulty. */
export function delegatePlan(
  settings: DelegateSettings,
  workerType: WorkerType,
  mode: string,
  difficulty: Difficulty,
): DelegatePlan {
  const rows = rowsFor(settings, workerType);
  if (!rows) throw new Error(`Delegation cannot start: ${workerType} workers do not delegate.`);
  const row = Object.hasOwn(rows, mode) ? rows[mode] : undefined;
  if (!row)
    throw new Error(
      `Delegation cannot start: ${workerType} workers have no "${mode}" mode in delegate.models; use one of: ${Object.keys(rows).join(", ")}.`,
    );
  if (!WORKER_HARNESSES.includes(row.harness))
    throw new Error(
      `Delegation cannot start: the "${mode}" row names harness "${row.harness}"; workers run only ${WORKER_HARNESSES.join(" or ")}.`,
    );
  return {
    harness: row.harness,
    model: row.model,
    effort: (settings.effort as Record<Difficulty, Effort>)[difficulty],
  };
}

/** The delegation prompt section; absent unless the `delegate` tool is registered and the worker type has rows. */
export function delegationPromptSection(
  toolNames: readonly string[],
  settings: DelegateSettings | undefined,
  workerType: WorkerType,
): string | undefined {
  const rows = settings && rowsFor(settings, workerType);
  if (!toolNames.includes("delegate") || !rows) return undefined;
  const effort = Object.entries(settings.effort as Record<Difficulty, Effort>)
    .map(([difficulty, value]) => `${difficulty} ${value}`)
    .join(", ");
  return [
    "Delegation: each `delegate` run takes one of these modes, which sets its harness and model.",
    ...Object.entries(rows).map(([mode, row]) => `- ${mode}: ${row.harness} ${row.model}`),
    `Reasoning effort follows the assignment's difficulty: ${effort}.`,
    "Modes plan, research and review are read-only; implement edits files.",
    `Up to ${settings.max_runs} runs can execute in the background at once; keep handling mail and follow-ups while they run.`,
    "To wait for a run, end your turn: its requests and result start a new turn. A shell sleep delays them until it ends, so sleep at most 60 seconds at a time and never send delegate_status alongside one.",
    "Questions, permission requests and the run's result arrive as messages: answer with delegate_reply, check with delegate_status, stop with delegate_stop.",
  ].join("\n");
}
