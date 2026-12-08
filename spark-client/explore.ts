import type { AgentTool } from "@earendil-works/pi-agent-core";
import { Type } from "typebox";
import { Value } from "typebox/value";
import { sparkLog } from "./log.ts";
import { maintainCuriositySeeds, recordProbe, type CuriositySeed } from "./seeds.ts";
import { pickSeed } from "./triage.ts";
import { runSparkWorker } from "./worker.ts";

const parameters = Type.Union([
  Type.Object(
    { kind: Type.Literal("discarded"), angle: Type.String({ minLength: 1, maxLength: 200 }) },
    { additionalProperties: false },
  ),
  Type.Object(
    {
      kind: Type.Literal("passed"),
      angle: Type.String({ minLength: 1, maxLength: 200 }),
      finding: Type.String({ minLength: 1, maxLength: 2000 }),
      whyOwnerCares: Type.String({ minLength: 1, maxLength: 2000 }),
      sourceUrl: Type.String({ minLength: 1, maxLength: 2048 }),
    },
    { additionalProperties: false },
  ),
]);

export type ExploreResult =
  | { kind: "discarded"; angle: string }
  | { kind: "passed"; angle: string; finding: string; whyOwnerCares: string; sourceUrl: string };

export type PassedResult = Extract<ExploreResult, { kind: "passed" }>;

export async function runSparkExploration(
  signal: AbortSignal,
  handoff: (result: PassedResult, seed: CuriositySeed) => void,
  record: typeof recordProbe = recordProbe,
): Promise<void> {
  const seed = pickSeed(await maintainCuriositySeeds(), new Date(), Math.random);
  if (!seed) {
    sparkLog("exploration_skipped", { reason: "no_eligible_seed" });
    return;
  }
  const result = await exploreSeed(seed, signal);
  const recorded = await record({
    id: seed.id,
    angle: result.angle,
    result: result.kind,
    expectedRevision: seed.revision,
  });
  sparkLog("probe_recorded", { seed_id: seed.id, kind: result.kind, recorded });
  if (recorded && result.kind === "passed") handoff(result, seed);
}

export async function exploreSeed(
  seed: CuriositySeed,
  signal: AbortSignal,
): Promise<ExploreResult> {
  const angles = seed.explored_angles.slice(-5).map((angle) => angle.slice(0, 200));
  const fetched = new Set<string>();
  let result: ExploreResult | undefined;
  const tool: AgentTool = {
    name: "finish_exploration",
    label: "Finish exploration",
    description: "Submit a passed finding or discard the exploration.",
    parameters,
    execute(_id, input) {
      if (
        result ||
        !Value.Check(parameters, input) ||
        !input.angle.trim() ||
        (input.kind === "passed" &&
          (!input.finding.trim() ||
            !input.whyOwnerCares.trim() ||
            angles.some(
              (angle) => angle.trim().toLowerCase() === input.angle.trim().toLowerCase(),
            ) ||
            !fetched.has(input.sourceUrl)))
      )
        return Promise.reject(new Error("Invalid exploration result"));
      result = input;
      return Promise.resolve({
        content: [{ type: "text", text: "Recorded" }],
        details: undefined,
      });
    },
  };
  const outcome = await runSparkWorker({
    mode: "explore",
    signal,
    tools: [tool],
    finishTool: "finish_exploration",
    onFetchedUrl: (url) => fetched.add(url),
    prompt: `Explore only this seed: ${JSON.stringify({
      topic: seed.topic.slice(0, 200),
      notes: seed.notes.slice(0, 1000),
      recentAngles: angles,
    })}.
Rotate among recent shifts, critique, adjacent ideas, and practical deep dives; avoid the recent angles. Examine a source with fetch_content. Pass only a concrete finding with a specific explanation of why this owner cares and the URL you examined. Judge specificity and source recency from the fetched content. If the seed explicitly requires recent information, discard unless the source meets that requirement; older sources are acceptable otherwise. Discard generic, repeated, stale-for-the-seed, or unsupported findings. Finish exactly once using finish_exploration.`,
  });
  if (!result && outcome.budgetExhausted) {
    // Unfinished research counts as a discarded probe, so the seed still gets accounting.
    return { kind: "discarded", angle: "round budget exhausted" };
  }
  if (!result) throw new Error("Exploration did not finish");
  return result;
}
