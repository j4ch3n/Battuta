import { describe, expect, it } from "vitest";
import { handoffMessage, scheduleMessage } from "../handoff.ts";
import type { PassedResult } from "../explore.ts";
import type { CuriositySeed } from "../seeds.ts";
import { agoPhrase, aheadPhrase } from "../time.ts";

const now = new Date("2026-12-08T12:00:00Z");
const minutesBefore = (minutes: number) => new Date(now.getTime() - minutes * 60_000).toISOString();
const minutesAhead = (minutes: number) => new Date(now.getTime() + minutes * 60_000).toISOString();

describe("time phrases", () => {
  it.each([
    [1, "a minute ago"],
    [40, "40 minutes ago"],
    [300, "about 5 hours ago"],
    [60 * 24 * 3, "about 3 days ago"],
  ])("renders %i minutes back as %s", (minutes, phrase) => {
    expect(agoPhrase(minutesBefore(minutes), now)).toBe(phrase);
  });

  it("renders future times relative to now", () => {
    expect(aheadPhrase(minutesAhead(60 * 24 * 2), now)).toBe("in about 2 days");
  });
});

const seed: CuriositySeed = {
  id: "seed-1",
  topic: "DNA sequencing costs",
  notes: "Owner: wonders why sequencing got cheaper",
  interest_level: 1,
  ignore_count: 0,
  probe_result_discarded_count: 0,
  explored_angles: [],
  pending_annealing: false,
  status: "active",
  first_mentioned_at: minutesBefore(300),
  last_mentioned_at: minutesBefore(300),
  last_probed_at: null,
  last_delivered_at: null,
  revision: 1,
};
const result: PassedResult = {
  kind: "passed",
  angle: "critique",
  finding: "Cost per genome fell about 920-fold in four years.",
  whyOwnerCares: "It explains the sequencing curve.",
  sourceUrl: "https://example.com/source",
};

describe("handoff brief", () => {
  it("recalls the topic and when it was raised, then carries the finding and source", () => {
    const text = handoffMessage(result, seed, now);
    expect(text).toContain('first raised "DNA sequencing costs" about 5 hours ago');
    expect(text).toContain("Owner: wonders why sequencing got cheaper");
    expect(text).toContain(result.finding);
    expect(text).toContain(result.sourceUrl);
    expect(text).toContain("Open with one sentence");
  });

  it("keeps only the recent end of long owner notes", () => {
    const long = { ...seed, notes: `${"old ".repeat(200)}latest words` };
    expect(handoffMessage(result, long, now)).toContain("latest words");
    expect(handoffMessage(result, long, now).length).toBeLessThan(1500);
  });
});

describe("schedule context", () => {
  it("states a new check-in by its rough timing", () => {
    expect(
      scheduleMessage(
        { kind: "set", topic: "send contract", runAt: minutesAhead(60 * 24 * 3) },
        now,
      ),
    ).toContain('Spark check-in set for "send contract", in about 3 days.');
  });

  it("states a cancellation", () => {
    expect(scheduleMessage({ kind: "cancelled", topic: "send contract" }, now)).toBe(
      'Spark check-in for "send contract" was cancelled.',
    );
  });
});
