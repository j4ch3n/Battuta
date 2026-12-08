import { beforeEach, expect, it, vi } from "vitest";
import { exploreSeed, runSparkExploration } from "../explore.ts";
import type { CuriositySeed, maintainCuriositySeeds, recordProbe } from "../seeds.ts";
import type { runSparkWorker } from "../worker.ts";

const mocks = vi.hoisted(() => ({
  maintain: vi.fn<typeof maintainCuriositySeeds>(),
  record: vi.fn<typeof recordProbe>(),
  worker: vi.fn<typeof runSparkWorker>(),
}));
vi.mock("../seeds.ts", () => ({
  maintainCuriositySeeds: mocks.maintain,
  recordProbe: mocks.record,
}));
vi.mock("../worker.ts", () => ({ runSparkWorker: mocks.worker }));

const seed: CuriositySeed = {
  id: "seed-1",
  topic: "topic",
  notes: "",
  interest_level: 1,
  ignore_count: 0,
  probe_result_discarded_count: 0,
  explored_angles: [],
  pending_annealing: false,
  status: "active",
  first_mentioned_at: new Date().toISOString(),
  last_mentioned_at: new Date().toISOString(),
  last_probed_at: null,
  last_delivered_at: null,
  revision: 3,
};
const signal = new AbortController().signal;

beforeEach(() => {
  vi.clearAllMocks();
  mocks.maintain.mockResolvedValue([seed]);
  mocks.record.mockResolvedValue(true);
});

it("records an unfinished exploration as a discarded probe when the round budget runs out", async () => {
  mocks.worker.mockResolvedValue({ roundsUsed: 15, budgetExhausted: true });
  const handoff = vi.fn();
  await runSparkExploration(signal, handoff);
  expect(mocks.record).toHaveBeenCalledWith({
    id: seed.id,
    angle: "round budget exhausted",
    result: "discarded",
    expectedRevision: seed.revision,
  });
  expect(handoff).not.toHaveBeenCalled();
});

it("still fails when a run ends without a finish and without using its budget", async () => {
  mocks.worker.mockResolvedValue({ roundsUsed: 2, budgetExhausted: false });
  await expect(exploreSeed(seed, signal)).rejects.toThrow("Exploration did not finish");
});

it("passes the finish tool name so the last round can narrow to it", async () => {
  mocks.worker.mockResolvedValue({ roundsUsed: 1, budgetExhausted: true });
  await exploreSeed(seed, signal);
  expect(mocks.worker.mock.calls[0][0]).toMatchObject({ finishTool: "finish_exploration" });
});
