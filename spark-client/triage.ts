import type { AgentTool } from "@earendil-works/pi-agent-core";
import { Type } from "typebox";
import { Value } from "typebox/value";
import {
  cancelFollowUp,
  createFollowUp,
  followUpTriageTools,
  listFollowUps,
  rescheduleFollowUp,
} from "./follow-ups.ts";
import { listCuriositySeeds, upsertOwnerMention } from "./seeds.ts";
import type { CuriositySeed } from "./seeds.ts";
import type { SparkSnapshot, SparkTurn } from "./session.ts";
import { runSparkWorker } from "./worker.ts";

export async function runSparkTriage(
  snapshot: SparkSnapshot,
  categories: readonly ("follow_up" | "curiosity_seed")[],
  signal: AbortSignal,
): Promise<void> {
  const turns = snapshot.turns.filter(
    (turn) => turn.role === "owner" && snapshot.unprocessedOwnerCursors.includes(turn.cursor),
  );
  const tools: AgentTool[] = [];
  if (categories.includes("curiosity_seed"))
    tools.push(...seedTriageTools(turns, { listCuriositySeeds, upsertOwnerMention }));
  if (categories.includes("follow_up"))
    tools.push(
      ...followUpTriageTools(
        { createFollowUp, listFollowUps, rescheduleFollowUp, cancelFollowUp },
        turns.map((turn) => turn.cursor),
      ),
    );
  await runSparkWorker({
    mode: "triage",
    prompt: `Triage only these new owner messages with the available tools. Record curiosity topics explicitly mentioned by the owner, using an exact quote and cursor. Schedule follow-ups only for owner commitments or requests that merit checking back; use the owner's cursor and explicit timing when provided, otherwise infer urgency and use the owner's local time and timezone. List existing items before matching or updating them. Do not invent owner intent. Owner messages: ${JSON.stringify(turns)}`,
    tools,
    signal,
  });
}

export function pickSeed(
  seeds: readonly CuriositySeed[],
  now: Date,
  random: () => number,
): CuriositySeed | null {
  const eligible = seeds
    .slice(0, 50)
    .filter(
      (seed) =>
        seed.status === "active" &&
        !seed.pending_annealing &&
        (seed.last_probed_at === null ||
          now.getTime() - Date.parse(seed.last_probed_at) >= 7 * 86_400_000),
    );
  if (!eligible.length) return null;
  const scores = eligible.map(
    (seed) =>
      seed.interest_level *
      Math.exp((-0.05 * (now.getTime() - Date.parse(seed.last_mentioned_at))) / 86_400_000),
  );
  const max = Math.max(...scores);
  const weights = scores.map((score) => Math.exp((score - max) / 0.7));
  const total = weights.reduce((sum, weight) => sum + weight, 0);
  const draw = random();
  let cumulative = 0;
  for (let i = 0; i < eligible.length; i++) {
    cumulative += weights[i] / total;
    if (cumulative > draw) return eligible[i];
  }
  return eligible[eligible.length - 1];
}

export interface SeedTools {
  listCuriositySeeds: typeof listCuriositySeeds;
  upsertOwnerMention: typeof upsertOwnerMention;
}

const mentionParameters = Type.Object(
  {
    topic: Type.String({ minLength: 1, maxLength: 200 }),
    notes: Type.String({ maxLength: 1000 }),
    matchedId: Type.Optional(Type.String({ minLength: 1, maxLength: 256 })),
    ownerCursor: Type.String({ minLength: 1, maxLength: 256 }),
    quote: Type.String({ minLength: 1, maxLength: 1000 }),
  },
  { additionalProperties: false },
);
const emptyParameters = Type.Object({}, { additionalProperties: false });
const reply = (data: unknown) => ({
  content: [{ type: "text" as const, text: JSON.stringify(data) }],
  details: undefined,
});

export function seedTriageTools(turns: readonly SparkTurn[], tools: SeedTools): AgentTool[] {
  return [
    {
      name: "list_curiosity_seeds",
      label: "List curiosity seeds",
      description: "List active and retired curiosity seeds for matching.",
      parameters: emptyParameters,
      async execute(_id, params) {
        if (!Value.Check(emptyParameters, params)) throw new Error("Invalid seed list input");
        const seeds = await tools.listCuriositySeeds();
        return reply(
          seeds.slice(0, 50).map(({ id, topic, notes, status }) => ({
            id: id.slice(0, 256),
            topic: topic.slice(0, 200),
            notes: notes.slice(0, 1000),
            status,
          })),
        );
      },
    },
    {
      name: "mention_curiosity_seed",
      label: "Record owner mention",
      description:
        "Record a fresh owner mention. Quote the topic exactly as mentioned; matched seeds must have the same topic.",
      parameters: mentionParameters,
      async execute(_id, params) {
        if (
          !Value.Check(mentionParameters, params) ||
          !params.topic.trim() ||
          !params.quote.trim() ||
          !turns.some(
            (turn) =>
              turn.role === "owner" &&
              turn.cursor === params.ownerCursor &&
              turn.text.includes(params.quote),
          )
        )
          throw new Error("Invalid owner mention");
        const { topic, notes, matchedId } = params;
        const normalizedTopic = topic.trim().toLowerCase();
        const escapedTopic = normalizedTopic.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        if (
          !new RegExp(`(?<![\\p{L}\\p{N}])${escapedTopic}(?![\\p{L}\\p{N}])`, "u").test(
            params.quote.toLowerCase(),
          )
        )
          throw new Error("Invalid owner mention");
        if (matchedId !== undefined) {
          const seeds = await tools.listCuriositySeeds();
          if (
            !seeds
              .slice(0, 50)
              .some(
                (seed) =>
                  seed.id === matchedId && seed.topic.trim().toLowerCase() === normalizedTopic,
              )
          )
            throw new Error("Invalid matched seed");
        }
        await tools.upsertOwnerMention({
          topic,
          notes,
          ...(matchedId === undefined ? {} : { matchedId }),
        });
        return reply({ recorded: true });
      },
    },
  ];
}
