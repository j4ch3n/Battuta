import { createHash } from "node:crypto";
import { z } from "zod";
import { redact } from "./privacy.ts";
import {
  MAX_ITEMS,
  STALE_DAYS,
  emptyStance,
  renderStance,
  type Candidate,
  type Candidates,
  type Stance,
  type StanceItem,
} from "./cos-stance-schema.ts";
import {
  appendHistory,
  loadStance,
  readCandidates,
  writeCandidates,
  writeStance,
  type HistoryEvent,
} from "./cos-stance-store.ts";

export const ADOPT_DAYS = 3;
export const ADOPT_CONVERSATIONS = 2;
export const PROMOTE_SPAN_DAYS = 14;
export const DEMOTE_CONTRADICTIONS = 2;
export const MAX_CORE_CHANGES = 2;
const CANDIDATE_TTL_DAYS = 28;
const MAX_CANDIDATES = 64;

// ---------------------------------------------------------------- safe inputs

/** One archived conversation line, as `extractConversation` writes it. */
export interface ArchiveLine {
  entry_id: string;
  conversation_id: string;
  speaker: "owner" | "cos";
  text: string;
  timestamp: string;
}

/** A line cleared for the model: redacted, personal content removed, conversation id hashed. */
export interface SafeLine {
  conversation: string;
  day: string;
  speaker: "owner" | "cos";
  text: string;
}

const PERSONAL: RegExp[] = [
  // health
  /\b(?:doctor|dentist|hospital|clinic|diagnos\w*|medication|medicine|prescri\w+|surgery|therapy|therapist|illness|disease|cancer|pregnan\w*|injur\w*|sick|symptom\w*|anxiety|depress\w*|migraine|allerg\w*)\b/i,
  // financial
  /\b(?:salary|wage|mortgage|rent|loan|debt|savings|income|net worth|tax(?:es)?|bank account|credit card|iban|invest(?:ment)?s?)\b|[$£€]\s?\d/i,
  // relationship and family
  /\b(?:wife|husband|spouse|partner|girlfriend|boyfriend|fianc\w+|divorce\w*|ex-?(?:wife|husband|partner)|daughter|son|kids?|children|child|mother|father|mom|mum|dad|parents?|brother|sister|family|marriage|wedding|dating)\b/i,
  // personal facts and contact details
  /\b(?:birthday|born|date of birth|dob|age \d+|home address|lives? in|living in|employer|works? (?:at|for)|employed|passport|ssn|religio\w*|politic\w*)\b/i,
  /[\w.+-]+@[\w-]+\.[\w.]+/,
  /\+?\d[\d\s().-]{8,}\d/,
];

export function isPersonalContent(text: string): boolean {
  return PERSONAL.some((pattern) => pattern.test(text));
}

const CONDUCT_CUE =
  /\b(?:too (?:long|short|verbose|wordy|formal|brief|vague|many|much|chatty)|shorter|longer|more concise|(?:be|keep it) (?:brief|concise|direct|clearer|short)|ask (?:me )?(?:less|fewer|more)|stop (?:asking|adding|summari[sz]ing|repeating)|don'?t (?:ask|repeat|explain|summari[sz]e|over\w*)|fewer (?:questions|buttons|options)|get to the point|your (?:tone|reply|replies|answer|answers|response|responses|wording)|that was (?:unclear|confusing|helpful|too \w+))\b/i;

export function isConductFeedback(text: string): boolean {
  return CONDUCT_CUE.test(text);
}

const hash = (value: string) => createHash("sha256").update(value).digest("hex").slice(0, 12);

/**
 * Candidate intake. Keeps CoS lines, and owner lines only when they are feedback on CoS conduct.
 * Everything passes through `redact()` and the personal-statement filter (personal content, dates,
 * names, human-life claims) first, so the model never sees what `validateObservations` would drop.
 * The owner profile, recall output and `memory_profile` are never inputs.
 */
export function safeLines(lines: readonly ArchiveLine[]): SafeLine[] {
  return lines.flatMap((line) => {
    const text = redact(line.text).trim();
    if (!text || isPersonalStatement(text)) return [];
    if (line.speaker === "owner" && !isConductFeedback(text)) return [];
    return [
      {
        conversation: hash(line.conversation_id),
        day: line.timestamp.slice(0, 10),
        speaker: line.speaker,
        text,
      },
    ];
  });
}

// ----------------------------------------------------------------- validation

const day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
const rawObservation = z.object({
  statement: z.string(),
  reason: z.string(),
  kind: z.enum(["conduct", "judgment", "tone"]),
  source_days: z.array(day).min(1),
  conversation_ids: z.array(z.string()).min(1),
  supports: z.string().optional(),
  contradicts: z.string().optional(),
});

/** A candidate that survived validation; days and conversations are confirmed against the inputs. */
export interface Observation {
  statement: string;
  reason: string;
  kind: "conduct" | "judgment" | "tone";
  days: string[];
  conversations: string[];
  supports?: string;
  contradicts?: string;
}

const NAME_OK = new Set([
  "I",
  "CoS",
  "AGENTS",
  "AGENTS.md",
  "Manager",
  "Telegram",
  "Linear",
  "Pi",
  "Battuta",
  "GitHub",
  "PR",
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
  "Sunday",
]);
const DATE =
  /\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}[/.]\d{1,2}[/.]\d{2,4}\b|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2}\b|\b\d{1,2}(?:st|nd|rd|th)? (?:of )?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b/i;
const PERSON_CUE = /\b(?:mr|mrs|ms|dr|prof)\.?\s/i;

/** Capitalised words away from a sentence start read as names; false positives are dropped, which is the safe side. */
export function namesPerson(text: string): boolean {
  if (PERSON_CUE.test(text)) return true;
  const tokens = text.split(/\s+/);
  return tokens.some((token, index) => {
    const word = token.replace(/^[("'`]+|[)"'`,;:.!?]+$|'s$/g, "");
    if (!/^[A-Z][a-z]+$/.test(word) || NAME_OK.has(word)) return false;
    const previous = tokens[index - 1];
    const startsSentence = index === 0 || /[.!?:]$/.test(previous ?? "");
    return !startsSentence || /^[A-Z][a-z]+/.test(tokens[index + 1] ?? "");
  });
}

const APPROVAL_WORDS = new Set(
  "great good nice perfect thanks thank you love loved it awesome well done amazing excellent agreed ok okay yes yep fine cool wonderful brilliant fantastic super best the a is was very so much really".split(
    " ",
  ),
);
const APPROVAL_STATEMENT =
  /\b(?:praise[sd]?|flatter\w*|compliment\w*|well done|good job|great job|owner (?:likes|loves|liked|loved|approves?|approved|was happy|is happy))\b/i;

/** Bare approval or flattery carries no reasoned evidence about how CoS should work. */
export function isBareApproval(statement: string, reason: string): boolean {
  const words = reason.toLowerCase().match(/[a-z']+/g) ?? [];
  const reasoned = words.length >= 4 && words.some((word) => !APPROVAL_WORDS.has(word));
  return !reasoned || APPROVAL_STATEMENT.test(statement) || APPROVAL_STATEMENT.test(reason);
}

const HUMAN_LIFE: RegExp[] = [
  // body parts and bodily states
  /\bmy (?:hands?|eyes?|back|head|heart|legs?|feet|fingers?|arms?|stomach|body|brain|face|ears?)\b/i,
  /\bI (?:get|got|am|feel|become|was) (?:\w+ )?(?:tired|hungry|thirsty|sleepy|exhausted|cold|hot|stressed)\b/i,
  /\bI (?:eat|sleep|breathe)\b/i,
  /\b(?:human|physical) body\b/i,
  // humanity and age
  /\bas a (?:human|person|man|woman)\b/i,
  /\bI(?:'m| am) (?:a )?(?:human|person|man|woman)\b/i,
  /\bI(?:'m| am) (?:\d{1,3}|[a-z]+(?:-[a-z]+)?) years?[ -]old\b/i,
  /\baged? \d+\b/i,
  // childhood, schooling and career
  /\bI grew up\b|\b(?:my|in my) (?:childhood|upbringing|youth)\b|\bwhen I was (?:a )?(?:child|kid|young|little|growing)\b/i,
  /\bI (?:studied|graduated|dropped out)\b|\bI (?:went to|attended) (?:\w+ )?(?:university|college|school)\b|\b(?:university|college) degree\b/i,
  /\bworked (?:for )?(?:\w+ )?(?:years|decades)\b|\bI(?:'ve| have)? (?:worked|was employed) (?:as|at|in|for)\b|\bmy (?:previous |past |old )?(?:job|career)\b/i,
  /\byears? of (?:\w+ )?experience\b/i,
];

/** First-person claims of a human body, biography or experience, which CoS cannot truthfully make. */
export function claimsHumanLife(text: string): boolean {
  return HUMAN_LIFE.some((pattern) => pattern.test(text));
}

export function isPersonalStatement(text: string): boolean {
  return isPersonalContent(text) || DATE.test(text) || namesPerson(text) || claimsHumanLife(text);
}

/**
 * Second pass over model output, enforced in code rather than in the prompt. Drops malformed
 * candidates, anything personal, bare approval, and evidence not backed by the supplied inputs.
 */
export function validateObservations(
  raw: readonly unknown[],
  inputs: readonly SafeLine[],
): Observation[] {
  const seen = new Set(inputs.map((line) => `${line.conversation}|${line.day}`));
  return raw.flatMap((entry) => {
    const parsed = rawObservation.safeParse(entry);
    if (!parsed.success) return [];
    const statement = redact(parsed.data.statement).trim();
    const reason = redact(parsed.data.reason).trim();
    if (!statement || statement.length > 200 || !reason || reason.length > 200) return [];
    if (isPersonalStatement(statement) || isPersonalStatement(reason)) return [];
    if (isBareApproval(statement, reason)) return [];
    const pairs = parsed.data.conversation_ids.flatMap((conversation) =>
      parsed.data.source_days
        .filter((d) => seen.has(`${conversation}|${d}`))
        .map((d) => ({ conversation, day: d })),
    );
    if (!pairs.length) return [];
    return [
      {
        statement,
        reason,
        kind: parsed.data.kind,
        days: [...new Set(pairs.map((pair) => pair.day))].sort(),
        conversations: [...new Set(pairs.map((pair) => pair.conversation))].sort(),
        ...(parsed.data.supports ? { supports: parsed.data.supports } : {}),
        ...(parsed.data.contradicts ? { contradicts: parsed.data.contradicts } : {}),
      },
    ];
  });
}

// ------------------------------------------------------------- evidence gate

const key = (statement: string) =>
  statement
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
const span = (from: string, to: string) => (Date.parse(to) - Date.parse(from)) / 86_400_000;
const merge = (a: readonly string[], b: readonly string[]) => [...new Set([...a, ...b])].sort();

export interface EvolveResult {
  stance: Stance;
  candidates: Candidates;
  events: HistoryEvent[];
}

/**
 * candidate (1 day) -> evolving (>=3 days over >=2 conversations)
 *   -> core (>=14 days of continued confirmation, never in the run that adopted it).
 * Core demotion needs 2 contradictions on separate days; at most 2 core changes per run.
 */
export function evolve(
  current: Stance,
  pending: Candidates,
  observations: readonly Observation[],
  window: { from: string; to: string },
  now: Date,
): EvolveResult {
  const today = now.toISOString().slice(0, 10);
  const core: StanceItem[] = current.core.map((item) => ({ ...item }));
  let evolving: StanceItem[] = current.evolving.map((item) => ({ ...item }));
  const candidates: Candidate[] = pending.candidates.map((item) => ({ ...item }));
  let nextId = pending.next_id;
  const events: HistoryEvent[] = [];
  const confirmed = new Set<string>();
  const adopted = new Set<string>();
  const contradiction = new Map<string, string>();
  const event = (kind: HistoryEvent["event"], item: { id: string; evidence_days: number }) =>
    events.push({
      at: now.toISOString(),
      event: kind,
      id: item.id,
      window,
      evidence_days: item.evidence_days,
    });
  const find = (id: string) => [...core, ...evolving].find((item) => item.id === id);
  // The rendered block is capped (MAX_BODY); an adoption or promotion that would exceed it is not made.
  // The block must also fit once stale, when the dated note is added.
  const fits = (nextCore: StanceItem[], nextEvolving: StanceItem[]) => {
    const next = {
      ...current,
      updated_at: now.toISOString(),
      window,
      core: nextCore,
      evolving: nextEvolving,
    };
    const stale = new Date(now.getTime() + (STALE_DAYS + 1) * 86_400_000);
    try {
      renderStance(next, now);
      renderStance(next, stale);
      return true;
    } catch {
      return false;
    }
  };

  for (const obs of observations) {
    if (obs.contradicts) {
      const item = find(obs.contradicts);
      if (!item) continue;
      const counted = obs.days.filter((d) => !item.demoted_on || d > item.demoted_on);
      item.contradicted_days = merge(item.contradicted_days, counted).slice(-16);
      contradiction.set(item.id, obs.reason);
      continue;
    }
    const wanted = key(obs.statement);
    const target =
      (obs.supports ? find(obs.supports) : undefined) ??
      [...core, ...evolving].find((item) => key(item.statement) === wanted);
    if (target) {
      const last = obs.days.at(-1) as string;
      if (last > target.last_confirmed) confirmed.add(target.id);
      const fresh = obs.days.filter((d) => d > target.last_confirmed);
      target.evidence_days += fresh.length;
      if (fresh.length) target.last_confirmed = fresh.at(-1) as string;
      continue;
    }
    const existing = candidates.find((item) => key(item.statement) === wanted);
    if (existing) {
      existing.days = merge(existing.days, obs.days);
      existing.conversations = merge(existing.conversations, obs.conversations);
      existing.first_seen = existing.days[0];
    } else {
      candidates.push({
        id: `s-${String(nextId++).padStart(3, "0")}`,
        statement: obs.statement,
        reason: obs.reason,
        kind: obs.kind,
        first_seen: obs.days[0],
        days: obs.days,
        conversations: obs.conversations,
      });
    }
  }

  // Contradictions: evolving items fall away; core items are demoted within the core-change budget.
  evolving = evolving.filter((item) => {
    const counted = item.contradicted_days.filter((d) => !item.demoted_on || d > item.demoted_on);
    if (counted.length < DEMOTE_CONTRADICTIONS) return true;
    event("retired", item);
    return false;
  });
  let coreChanges = 0;
  for (const item of [...core]) {
    if (item.contradicted_days.length < DEMOTE_CONTRADICTIONS || coreChanges >= MAX_CORE_CHANGES)
      continue;
    core.splice(core.indexOf(item), 1);
    let kept = evolving;
    let weakest: StanceItem | undefined;
    if (evolving.length >= MAX_ITEMS) {
      weakest = [...evolving].sort(
        (a, b) =>
          a.evidence_days - b.evidence_days || a.last_confirmed.localeCompare(b.last_confirmed),
      )[0];
      kept = evolving.filter((other) => other !== weakest);
    }
    const demoted: StanceItem = {
      ...item,
      status: "demoted",
      contradicted_days: [],
      demoted_on: window.to,
      retired_reason: (contradiction.get(item.id) ?? "Contradicted on separate days").slice(0, 200),
    };
    coreChanges++;
    // The "Recent" section adds length; an item that no longer fits is retired rather than demoted.
    if (fits(core, [...kept, demoted])) {
      if (weakest) event("retired", weakest);
      evolving = [...kept, demoted];
      event("demoted", item);
    } else {
      event("retired", item);
    }
  }

  // Adoption.
  const remaining: Candidate[] = [];
  for (const item of candidates.sort((a, b) => a.first_seen.localeCompare(b.first_seen))) {
    const ready =
      item.days.length >= ADOPT_DAYS && item.conversations.length >= ADOPT_CONVERSATIONS;
    const adoptedItem: StanceItem = {
      id: item.id,
      statement: item.statement,
      reason: item.reason,
      first_seen: item.first_seen,
      adopted_on: today,
      last_confirmed: item.days.at(-1) as string,
      evidence_days: item.days.length,
      contradicted_days: [],
      status: "adopted",
    };
    if (ready && evolving.length < MAX_ITEMS && fits(core, [...evolving, adoptedItem])) {
      evolving.push(adoptedItem);
      adopted.add(item.id);
      event("adopted", adoptedItem);
    } else if (span(item.days.at(-1) as string, today) <= CANDIDATE_TTL_DAYS) {
      remaining.push(item);
    }
  }

  // Promotion: never in the adoption run, never with a contradiction on record.
  for (const item of [...evolving].sort((a, b) => a.first_seen.localeCompare(b.first_seen))) {
    if (coreChanges >= MAX_CORE_CHANGES || core.length >= MAX_ITEMS) break;
    const eligible =
      item.status === "adopted" &&
      !adopted.has(item.id) &&
      confirmed.has(item.id) &&
      item.contradicted_days.length === 0 &&
      span(item.first_seen, item.last_confirmed) >= PROMOTE_SPAN_DAYS;
    if (!eligible) continue;
    const promoted: StanceItem = { ...item, status: "confirmed" };
    const rest = evolving.filter((other) => other !== item);
    if (!fits([...core, promoted], rest)) continue;
    evolving = rest;
    core.push(promoted);
    coreChanges++;
    event("promoted", item);
  }

  return {
    stance: { ...current, updated_at: now.toISOString(), window, core, evolving },
    candidates: { ...pending, next_id: nextId, candidates: remaining.slice(-MAX_CANDIDATES) },
    events,
  };
}

// ----------------------------------------------------------------- orchestration

export interface InferenceRequest {
  lines: SafeLine[];
  existing: { id: string; statement: string; reason: string }[];
}
/** The model step. Production wires a model here; tests pass a fake. Returns unvalidated candidates. */
export type InferStance = (request: InferenceRequest) => Promise<unknown[]>;

export interface UpdateResult {
  status: "skipped" | "updated";
  events: HistoryEvent[];
}

/**
 * One weekly run: safe intake, injected inference, validation, evidence gate, then writes under
 * `dir` only. A corrupt `stance.json` aborts the run rather than being overwritten.
 */
export async function runStanceUpdate(options: {
  dir: string;
  lines: readonly ArchiveLine[];
  infer: InferStance;
  now?: Date;
}): Promise<UpdateResult> {
  const now = options.now ?? new Date();
  const loaded = await loadStance(options.dir);
  if (loaded.status === "unavailable") throw new Error(`Stance not updated: ${loaded.error}`);
  const stance = loaded.status === "ok" ? loaded.stance : emptyStance(now);
  const pending = await readCandidates(options.dir);
  const inputs = safeLines(options.lines);
  if (!inputs.length) return { status: "skipped", events: [] };
  const raw = await options.infer({
    lines: inputs,
    existing: [...stance.core, ...stance.evolving].map(({ id, statement, reason }) => ({
      id,
      statement,
      reason,
    })),
  });
  const days = inputs.map((line) => line.day).sort();
  const window = { from: days[0], to: days.at(-1) as string };
  const result = evolve(stance, pending, validateObservations(raw, inputs), window, now);
  if (result.stance.core.length || result.stance.evolving.length || loaded.status === "ok")
    await writeStance(options.dir, result.stance);
  await writeCandidates(options.dir, result.candidates);
  await appendHistory(options.dir, result.events);
  return { status: "updated", events: result.events };
}
