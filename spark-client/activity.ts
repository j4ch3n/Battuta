import type { JobRef } from "./follow-ups.ts";
import type { CuriositySeed } from "./seeds.ts";
import { agoPhrase, aheadPhrase } from "./time.ts";

const MAX_ITEMS = 50;
const MAX_TOPIC_CHARS = 200;

export interface SparkActivity {
  checkIns: { jobId: string; topic: string; checkBack: string }[];
  curiosity: { topic: string; lastRaised: string }[];
}

// Read-only summary of what Spark is following, in rough phrases. Ownership is applied by the injected follow-up list.
export async function sparkActivity(
  deps: {
    listFollowUps: () => Promise<JobRef[]>;
    listActiveSeeds: () => Promise<CuriositySeed[]>;
  },
  now: Date,
): Promise<SparkActivity> {
  const [jobs, seeds] = await Promise.all([deps.listFollowUps(), deps.listActiveSeeds()]);
  return {
    checkIns: jobs
      .filter((job) => job.status === "active" || job.status === "paused")
      .slice(0, MAX_ITEMS)
      .map((job) => ({
        jobId: job.id,
        topic: job.params.event.slice(0, MAX_TOPIC_CHARS),
        checkBack: aheadPhrase(job.schedule.run_at, now),
      })),
    curiosity: seeds.slice(0, MAX_ITEMS).map((seed) => ({
      topic: seed.topic.slice(0, MAX_TOPIC_CHARS),
      lastRaised: agoPhrase(seed.last_mentioned_at, now),
    })),
  };
}
