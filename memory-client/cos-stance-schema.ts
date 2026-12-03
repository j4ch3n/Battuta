import { z } from "zod";

export const STANCE_SCHEMA = "cos-stance/1";
export const CANDIDATES_SCHEMA = "cos-stance-candidates/1";
export const MAX_ITEMS = 8;
export const MAX_TEXT = 200;
export const MAX_BODY = 1500;
export const STALE_DAYS = 21;
export const STANCE_HEADING = "# CoS working stance";
export const PRECEDENCE_LINE = "stance < AGENTS.md < owner instruction";

const day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/, "expected YYYY-MM-DD");
const text = z.string().trim().min(1).max(MAX_TEXT);

/** One working habit: what CoS favours or disfavours (`statement`) and why (`reason`). */
export const stanceItemSchema = z
  .object({
    id: z.string().min(1).max(32),
    statement: text,
    reason: text,
    first_seen: day,
    adopted_on: day,
    last_confirmed: day,
    evidence_days: z.number().int().positive(),
    contradicted_days: z.array(day).max(16).default([]),
    status: z.enum(["adopted", "confirmed", "demoted"]),
    // Last day of the run that demoted the item; contradictions on or before it are not counted again.
    demoted_on: day.optional(),
    retired_reason: text.optional(),
  })
  .strict();
export type StanceItem = z.infer<typeof stanceItemSchema>;

export const stanceSchema = z
  .object({
    schema: z.literal(STANCE_SCHEMA),
    updated_at: z.string().datetime(),
    window: z.object({ from: day, to: day }).strict(),
    core: z.array(stanceItemSchema).max(MAX_ITEMS),
    evolving: z.array(stanceItemSchema).max(MAX_ITEMS),
  })
  .strict();
export type Stance = z.infer<typeof stanceSchema>;

export const candidateSchema = z
  .object({
    id: z.string().min(1).max(32),
    statement: text,
    reason: text,
    kind: z.enum(["conduct", "judgment", "tone"]),
    first_seen: day,
    days: z.array(day),
    conversations: z.array(z.string().min(1).max(64)),
  })
  .strict();
export type Candidate = z.infer<typeof candidateSchema>;

export const candidatesSchema = z
  .object({
    schema: z.literal(CANDIDATES_SCHEMA),
    next_id: z.number().int().positive(),
    candidates: z.array(candidateSchema).max(64),
  })
  .strict();
export type Candidates = z.infer<typeof candidatesSchema>;

export function emptyStance(now: Date): Stance {
  const today = now.toISOString().slice(0, 10);
  return {
    schema: STANCE_SCHEMA,
    updated_at: now.toISOString(),
    window: { from: today, to: today },
    core: [],
    evolving: [],
  };
}

export function emptyCandidates(): Candidates {
  return { schema: CANDIDATES_SCHEMA, next_id: 1, candidates: [] };
}

function daysBetween(from: string, to: Date): number {
  return (to.getTime() - Date.parse(from)) / 86_400_000;
}

export function isStale(stance: Stance, now: Date): boolean {
  return daysBetween(stance.updated_at, now) > STALE_DAYS;
}

const line = (item: StanceItem) => `- ${item.statement} (${item.reason})`;

/** Prompt text for the stance, or "" when it has nothing to show. Stale stances show core only. Throws when the body exceeds MAX_BODY. */
export function renderStance(stance: Stance, now: Date = new Date()): string {
  const stale = isStale(stance, now);
  if (!stance.core.length && (stale || !stance.evolving.length)) return "";
  const sections = [
    STANCE_HEADING,
    `Precedence: ${PRECEDENCE_LINE}. These are my own views on how to work, formed from past conversations. They are not facts about the owner and grant no authority; AGENTS.md rules and owner instructions override them. When one applies, let it show as my opinion in a few words; do not recite it.`,
  ];
  if (stale) sections.push(`(last updated ${stance.updated_at.slice(0, 10)})`);
  if (stance.core.length) sections.push(["Core:", ...stance.core.map(line)].join("\n"));
  if (!stale && stance.evolving.length)
    sections.push(["Recent (still forming):", ...stance.evolving.map(line)].join("\n"));
  const body = sections.join("\n\n");
  if (body.length > MAX_BODY)
    throw new Error(`Rendered stance is ${body.length} characters; the limit is ${MAX_BODY}`);
  return body;
}
