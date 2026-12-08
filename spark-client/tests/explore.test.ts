import { beforeEach, expect, it, vi } from "vitest";
import type { AgentTool } from "@earendil-works/pi-agent-core";
import type { CuriositySeed } from "../seeds.ts";
import { exploreSeed } from "../explore.ts";

const worker = vi.hoisted(() => vi.fn());
vi.mock("../worker.ts", () => ({ runSparkWorker: worker }));

const seed: CuriositySeed = {
  id: "private-id",
  topic: "heat pumps",
  notes: "Interested in lower installation costs",
  interest_level: 2,
  ignore_count: 0,
  probe_result_discarded_count: 0,
  explored_angles: ["old", "retrofits"],
  pending_annealing: false,
  status: "active",
  first_mentioned_at: "2026-12-01T00:00:00Z",
  last_mentioned_at: "2026-12-01T00:00:00Z",
  last_probed_at: null,
  last_delivered_at: null,
  revision: 1,
};
const signal = new AbortController().signal;
const passed = {
  kind: "passed",
  angle: "shared ground loops",
  finding: "Shared ground loops reduce the drilling needed per household.",
  whyOwnerCares: "This could lower installation costs for your retrofit.",
  sourceUrl: "https://example.org/report",
};

type WorkerInput = {
  tools: AgentTool[];
  onFetchedUrl: (url: string) => void;
  mode: string;
  signal: AbortSignal;
  prompt: string;
};
const finish = (input: WorkerInput, result: unknown) =>
  input.tools[0].execute("call", result, signal, undefined);

beforeEach(() => worker.mockReset());

it("returns a sourced finding and limits the worker to the selected seed", async () => {
  worker.mockImplementationOnce(async (input: WorkerInput) => {
    expect(input.mode).toBe("explore");
    expect(input.signal).toBe(signal);
    expect(input.tools.map((tool) => tool.name)).toEqual(["finish_exploration"]);
    expect(input.prompt).toContain(seed.topic);
    expect(input.prompt).not.toContain(seed.id);
    input.onFetchedUrl(passed.sourceUrl);
    await finish(input, passed);
  });
  await expect(exploreSeed(seed, signal)).resolves.toEqual(passed);
});

it.each([
  ["unobserved source", { ...passed, sourceUrl: "https://example.org/other" }],
  ["repeated angle", { ...passed, angle: "  RETROFITS " }],
  ["empty finding", { ...passed, finding: "  " }],
  ["empty relevance", { ...passed, whyOwnerCares: " " }],
  ["empty angle", { ...passed, angle: "" }],
  ["extra fields", { ...passed, extra: true }],
])("rejects %s", async (_label, result) => {
  worker.mockImplementationOnce(async (input: WorkerInput) => {
    input.onFetchedUrl(passed.sourceUrl);
    await finish(input, result);
  });
  await expect(exploreSeed(seed, signal)).rejects.toThrow();
});

it.each([
  ["generic finding", "heat pumps", "Interested in lower installation costs"],
  ["stale source for an explicit recency requirement", "recent heat pump news", "Only this week"],
])("returns a discard when the model identifies a %s", async (_label, topic, notes) => {
  worker.mockImplementationOnce(async (input: WorkerInput) => {
    input.onFetchedUrl(passed.sourceUrl);
    await finish(input, { kind: "discarded", angle: "shared ground loops" });
  });
  await expect(exploreSeed({ ...seed, topic, notes }, signal)).resolves.toEqual({
    kind: "discarded",
    angle: "shared ground loops",
  });
});

it("rejects a missing finish, even if an invalid finish was attempted", async () => {
  worker.mockImplementationOnce(async (input: WorkerInput) => {
    await expect(finish(input, { kind: "passed" })).rejects.toThrow();
  });
  await expect(exploreSeed(seed, signal)).rejects.toThrow();
});

it("accepts only one finish", async () => {
  worker.mockImplementationOnce(async (input: WorkerInput) => {
    await finish(input, { kind: "discarded", angle: "new angle" });
    await expect(finish(input, { kind: "discarded", angle: "other" })).rejects.toThrow();
  });
  await expect(exploreSeed(seed, signal)).resolves.toEqual({
    kind: "discarded",
    angle: "new angle",
  });
});
