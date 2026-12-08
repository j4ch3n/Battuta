import { describe, expect, it, vi } from "vitest";
import { sparkActivity } from "../activity.ts";
import type { JobRef } from "../follow-ups.ts";
import type { CuriositySeed } from "../seeds.ts";

const now = new Date("2026-12-08T12:00:00Z");
const hoursFrom = (hours: number) => new Date(now.getTime() + hours * 3_600_000).toISOString();

const job = (topic: string, status: string, runAt: string): JobRef => ({
  id: topic,
  name: `spark-follow-up-${topic}`,
  target_role: "cos",
  drill_id: "timed-nudge",
  idempotency_key: `spark-follow-up-${topic}`,
  status,
  params: { event: topic, message: "m", spark_source_cursor: "c", created_by: "spark" },
  schedule: { type: "once", run_at: runAt },
});

const seed = (topic: string, lastHoursAgo: number): CuriositySeed => ({
  id: topic,
  topic,
  notes: "",
  interest_level: 1,
  ignore_count: 0,
  probe_result_discarded_count: 0,
  explored_angles: [],
  pending_annealing: false,
  status: "active",
  first_mentioned_at: hoursFrom(-lastHoursAgo),
  last_mentioned_at: hoursFrom(-lastHoursAgo),
  last_probed_at: null,
  last_delivered_at: null,
  revision: 1,
});

describe("sparkActivity", () => {
  it("lists active check-ins with rough timing and curiosity topics with when they were raised", async () => {
    const result = await sparkActivity(
      {
        listFollowUps: vi.fn(() =>
          Promise.resolve([job("send contract", "active", hoursFrom(72))]),
        ),
        listActiveSeeds: vi.fn(() => Promise.resolve([seed("DNA sequencing costs", 5)])),
      },
      now,
    );
    expect(result).toEqual({
      checkIns: [{ jobId: "send contract", topic: "send contract", checkBack: "in about 3 days" }],
      curiosity: [{ topic: "DNA sequencing costs", lastRaised: "about 5 hours ago" }],
    });
  });

  it("leaves out cancelled and completed check-ins", async () => {
    const result = await sparkActivity(
      {
        listFollowUps: vi.fn(() =>
          Promise.resolve([
            job("done", "completed", hoursFrom(-1)),
            job("dropped", "cancelled", hoursFrom(24)),
            job("paused", "paused", hoursFrom(24)),
          ]),
        ),
        listActiveSeeds: vi.fn(() => Promise.resolve([])),
      },
      now,
    );
    expect(result.checkIns.map((item) => item.topic)).toEqual(["paused"]);
    expect(result.curiosity).toEqual([]);
  });

  it("bounds the list and the topic length", async () => {
    const result = await sparkActivity(
      {
        listFollowUps: vi.fn(() => Promise.resolve([])),
        listActiveSeeds: vi.fn(() =>
          Promise.resolve(Array.from({ length: 80 }, (_, i) => seed(`${i}${"x".repeat(300)}`, 1))),
        ),
      },
      now,
    );
    expect(result.curiosity).toHaveLength(50);
    expect(result.curiosity[0].topic.length).toBe(200);
  });
});
