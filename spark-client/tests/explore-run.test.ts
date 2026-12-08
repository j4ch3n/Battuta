import { beforeEach, expect, it, vi } from "vitest";
import { runSparkExploration, type PassedResult } from "../explore.ts";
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
const passed: PassedResult = {
  kind: "passed",
  angle: "new angle",
  finding: "finding",
  whyOwnerCares: "relevant",
  sourceUrl: "https://example.com",
};

beforeEach(() => {
  vi.clearAllMocks();
  mocks.maintain.mockResolvedValue([seed]);
  mocks.record.mockResolvedValue(true);
});

it("does not invoke a worker for an empty pool", async () => {
  mocks.maintain.mockResolvedValue([]);
  await runSparkExploration(signal, vi.fn());
  expect(mocks.worker).not.toHaveBeenCalled();
});

it("uses the supplied ordered probe writer before handoff", async () => {
  mocks.worker.mockImplementation(async ({ tools, onFetchedUrl }) => {
    onFetchedUrl?.(passed.sourceUrl);
    await tools[0].execute("1", passed);
    return { roundsUsed: 1, budgetExhausted: false };
  });
  const record = vi.fn<typeof recordProbe>().mockResolvedValue(true);
  const handoff = vi.fn();
  await runSparkExploration(signal, handoff, record);
  expect(record).toHaveBeenCalledOnce();
  expect(mocks.record).not.toHaveBeenCalled();
  expect(handoff).toHaveBeenCalledOnce();
});

it.each(["discarded", "passed"] as const)(
  "persists a %s result before any handoff",
  async (kind) => {
    const result: PassedResult | { kind: "discarded"; angle: string } =
      kind === "passed" ? passed : { kind, angle: "new angle" };
    mocks.worker.mockImplementation(async ({ tools, onFetchedUrl }) => {
      onFetchedUrl?.(passed.sourceUrl);
      await tools[0].execute("1", result);
      return { roundsUsed: 1, budgetExhausted: false };
    });
    const handoff = vi.fn(() => expect(mocks.record).toHaveBeenCalledOnce());
    await runSparkExploration(signal, handoff);
    expect(mocks.record).toHaveBeenCalledWith({
      id: seed.id,
      angle: result.angle,
      result: kind,
      expectedRevision: seed.revision,
    });
    if (kind === "passed") expect(handoff).toHaveBeenCalledExactlyOnceWith(result, seed);
    else expect(handoff).not.toHaveBeenCalled();
  },
);

it.each(["conflict", "record error", "worker error"] as const)(
  "does not hand off on %s",
  async (failure) => {
    mocks.worker.mockImplementation(async ({ tools, onFetchedUrl }) => {
      if (failure === "worker error") throw new Error("worker error");
      onFetchedUrl?.(passed.sourceUrl);
      await tools[0].execute("1", passed);
      return { roundsUsed: 1, budgetExhausted: false };
    });
    if (failure === "conflict") mocks.record.mockResolvedValue(false);
    if (failure === "record error") mocks.record.mockRejectedValue(new Error("record error"));
    const handoff = vi.fn();
    const run = runSparkExploration(signal, handoff);
    if (failure === "conflict") await expect(run).resolves.toBeUndefined();
    else await expect(run).rejects.toThrow(failure);
    expect(mocks.worker).toHaveBeenCalledOnce();
    expect(mocks.record).toHaveBeenCalledTimes(failure === "worker error" ? 0 : 1);
    expect(handoff).not.toHaveBeenCalled();
  },
);
