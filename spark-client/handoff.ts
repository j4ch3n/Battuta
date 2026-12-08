import type { PassedResult } from "./explore.ts";
import type { CuriositySeed } from "./seeds.ts";
import type { ScheduleChange } from "./triage.ts";
import { agoPhrase, aheadPhrase } from "./time.ts";

// Silent context for CoS, so it can answer "when do you check back?" without inventing a schedule.
export function scheduleMessage(change: ScheduleChange, now: Date): string {
  return change.kind === "set"
    ? `Spark check-in set for "${change.topic}", ${aheadPhrase(change.runAt, now)}. Spark is the only scheduler; state timing only from this note.`
    : `Spark check-in for "${change.topic}" was cancelled.`;
}

const NOTES_CHARS = 300;

// Spark's brief to CoS. The instruction is part of the handoff; CoS's standing rules stay about responsibilities.
export function handoffMessage(result: PassedResult, seed: CuriositySeed, now: Date): string {
  const words = seed.notes.trim().slice(-NOTES_CHARS);
  return [
    `Owner context: they first raised "${seed.topic}" ${agoPhrase(seed.first_mentioned_at, now)} and last mentioned it ${agoPhrase(seed.last_mentioned_at, now)}.`,
    words ? `Their words, as noted: ${words}` : "",
    `Finding: ${result.finding}`,
    `Why they may care: ${result.whyOwnerCares}`,
    `Source: ${result.sourceUrl}`,
    "Instruction: reply to the owner in plain words. Open with one sentence recalling the topic and when they raised it, then give the finding in two to four sentences with its source. Do not mention this brief, Spark, or internal details. If the finding is not worth sharing, reply with only an <!-- internal --> comment.",
  ]
    .filter(Boolean)
    .join("\n");
}
