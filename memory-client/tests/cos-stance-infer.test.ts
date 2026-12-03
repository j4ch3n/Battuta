import { readFile, readdir, stat, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { afterEach, describe, expect, test, vi } from "vitest";
import {
  ADOPT_DAYS,
  MAX_CORE_CHANGES,
  claimsHumanLife,
  evolve,
  isBareApproval,
  isConductFeedback,
  isPersonalContent,
  isPersonalStatement,
  runStanceUpdate,
  safeLines,
  validateObservations,
  type ArchiveLine,
  type InferStance,
  type Observation,
  type SafeLine,
} from "../cos-stance-infer.ts";
import {
  MAX_BODY,
  emptyCandidates,
  emptyStance,
  renderStance,
  type Stance,
} from "../cos-stance-schema.ts";
import {
  CANDIDATES_FILE,
  HISTORY_FILE,
  STANCE_FILE,
  loadStance,
  writeStance,
} from "../cos-stance-store.ts";
import { stanceItem, tempDirs } from "./cos-stance-fixtures.ts";

const temp = tempDirs();
afterEach(() => temp.cleanup());

const NOW = new Date("2026-12-02T06:00:00Z");
const WINDOW = { from: "2026-11-25", to: "2026-12-01" };
const cursor = (iso: string) => new Date(`${iso}T06:00:00Z`);

const obs = (
  statement: string,
  days: string[],
  conversations: string[],
  extra: Partial<Observation> = {},
): Observation => ({
  statement,
  reason: "Owner asked for shorter replies in separate chats.",
  kind: "conduct",
  days,
  conversations,
  ...extra,
});
const stanceWith = (core: Stance["core"] = [], evolving: Stance["evolving"] = []): Stance => ({
  ...emptyStance(NOW),
  core,
  evolving,
});
const run = (
  current: Stance,
  observations: Observation[],
  pending = emptyCandidates(),
  now = NOW,
) => evolve(current, pending, observations, WINDOW, now);

// ------------------------------------------------------------- evidence gate

describe("candidate to evolving", () => {
  test.each([
    ["1 day in 1 conversation", ["2026-11-25"], ["a"]],
    ["1 day in 2 conversations", ["2026-11-25"], ["a", "b"]],
    ["3 days in 1 conversation", ["2026-11-25", "2026-11-26", "2026-11-27"], ["a"]],
  ])("%s stays a candidate", (_name, days, conversations) => {
    const result = run(stanceWith(), [obs("Keep replies short.", days, conversations)]);
    expect(result.stance.evolving).toEqual([]);
    expect(result.stance.core).toEqual([]);
    expect(result.candidates.candidates).toHaveLength(1);
    expect(result.candidates.candidates[0]).toMatchObject({ id: "s-001", days, conversations });
    expect(result.events).toEqual([]);
  });

  test("3 days across 2 conversations is adopted into evolving and leaves the candidate list", () => {
    const days = ["2026-11-25", "2026-11-26", "2026-11-27"];
    expect(days).toHaveLength(ADOPT_DAYS);
    const result = run(stanceWith(), [obs("Keep replies short.", days, ["a", "b"])]);
    expect(result.candidates.candidates).toEqual([]);
    expect(result.stance.evolving).toEqual([
      expect.objectContaining({
        id: "s-001",
        status: "adopted",
        first_seen: "2026-11-25",
        adopted_on: "2026-12-02",
        last_confirmed: "2026-11-27",
        evidence_days: 3,
      }),
    ]);
    expect(result.stance.core).toEqual([]);
    expect(result.events.map((e) => [e.event, e.id])).toEqual([["adopted", "s-001"]]);
  });

  test("evidence accumulates across runs through the candidate file", () => {
    const first = run(stanceWith(), [
      obs("Keep replies short.", ["2026-11-25", "2026-11-26"], ["a"]),
    ]);
    expect(first.stance.evolving).toEqual([]);
    const second = run(
      first.stance,
      [obs("keep replies short", ["2026-11-27"], ["b"])],
      first.candidates,
    );
    expect(second.stance.evolving).toHaveLength(1);
    expect(second.stance.evolving[0].evidence_days).toBe(3);
    expect(second.candidates.candidates).toEqual([]);
  });

  test("candidates untouched for over 28 days are dropped", () => {
    const first = run(
      stanceWith(),
      [obs("Keep replies short.", ["2026-10-01"], ["a"])],
      emptyCandidates(),
      cursor("2026-10-02"),
    );
    expect(first.candidates.candidates).toHaveLength(1);
    expect(
      run(first.stance, [], first.candidates, cursor("2026-10-29")).candidates.candidates,
    ).toHaveLength(1);
    expect(
      run(first.stance, [], first.candidates, cursor("2026-10-30")).candidates.candidates,
    ).toEqual([]);
  });

  test("a full evolving list defers adoption instead of exceeding the limit", () => {
    const full = Array.from({ length: 8 }, (_, i) =>
      stanceItem(`e-${i}`, `Habit number ${i}.`, { status: "adopted" }),
    );
    const days = ["2026-11-25", "2026-11-26", "2026-11-27"];
    const result = run(stanceWith([], full), [obs("Keep replies short.", days, ["a", "b"])]);
    expect(result.stance.evolving).toHaveLength(8);
    expect(result.candidates.candidates).toHaveLength(1);
  });
});

describe("evolving to core", () => {
  const adopted = (extra = {}) =>
    stanceItem("s-001", "Keep replies short.", {
      status: "adopted",
      first_seen: "2026-11-01",
      last_confirmed: "2026-11-10",
      adopted_on: "2026-11-05",
      evidence_days: 4,
      ...extra,
    });

  test.each([
    ["13 days after first sight", "2026-11-14", false],
    ["14 days after first sight", "2026-11-15", true],
    ["20 days after first sight", "2026-11-21", true],
  ])("an adopted item confirmed %s", (_name, confirmedOn, promoted) => {
    const result = run(stanceWith([], [adopted()]), [
      obs("Keep replies short.", [confirmedOn], ["c"]),
    ]);
    expect(result.stance.core.map((i) => i.id)).toEqual(promoted ? ["s-001"] : []);
    expect(result.stance.evolving.map((i) => i.id)).toEqual(promoted ? [] : ["s-001"]);
    expect(result.events.map((e) => e.event)).toEqual(promoted ? ["promoted"] : []);
    if (promoted) expect(result.stance.core[0].status).toBe("confirmed");
  });

  test("an old item with no confirmation in this run is not promoted", () => {
    const result = run(stanceWith([], [adopted({ last_confirmed: "2026-11-25" })]), []);
    expect(result.stance.core).toEqual([]);
  });

  test("an item with a contradiction on record is not promoted", () => {
    const result = run(stanceWith([], [adopted({ contradicted_days: ["2026-11-12"] })]), [
      obs("Keep replies short.", ["2026-11-21"], ["c"]),
    ]);
    expect(result.stance.core).toEqual([]);
  });

  test("an item is never promoted in the run that adopts it, however long its span", () => {
    const days = ["2026-11-01", "2026-11-10", "2026-11-20"];
    const first = run(stanceWith(), [obs("Keep replies short.", days, ["a", "b"])]);
    expect(first.stance.evolving.map((i) => i.status)).toEqual(["adopted"]);
    expect(first.stance.core).toEqual([]);
    const second = run(
      first.stance,
      [obs("Keep replies short.", ["2026-11-28"], ["a"])],
      first.candidates,
    );
    expect(second.stance.core.map((i) => i.id)).toEqual(["s-001"]);
    expect(second.stance.evolving).toEqual([]);
  });

  test("repeating the same day does not add evidence", () => {
    const result = run(stanceWith([], [adopted()]), [
      obs("Keep replies short.", ["2026-11-10"], ["c"]),
    ]);
    expect(result.stance.evolving[0].evidence_days).toBe(4);
  });

  test("an overlapping window that repeats the last confirmed day gives no promotion progress", () => {
    const item = adopted({ last_confirmed: "2026-11-15" });
    const repeated = run(stanceWith([], [item]), [
      obs("Keep replies short.", ["2026-11-15"], ["c"]),
    ]);
    expect(repeated.stance.core).toEqual([]);
    expect(repeated.events).toEqual([]);
    const later = run(stanceWith([], [item]), [obs("Keep replies short.", ["2026-11-16"], ["c"])]);
    expect(later.stance.core.map((i) => i.id)).toEqual(["s-001"]);
  });

  test("at most 2 core promotions per run", () => {
    const items = ["Alpha habit.", "Bravo habit.", "Charlie habit."].map((statement, i) =>
      adopted({ id: `s-00${i + 1}`, statement }),
    );
    const result = run(
      stanceWith([], items),
      items.map((i) => obs(i.statement, ["2026-11-21"], ["c"])),
    );
    expect(MAX_CORE_CHANGES).toBe(2);
    expect(result.stance.core).toHaveLength(2);
    expect(result.stance.evolving).toHaveLength(1);
  });
});

describe("rendered size cap", () => {
  const full = (id: string, mark: string) =>
    stanceItem(id, `${mark}${"x".repeat(199)}`, { status: "adopted", reason: "y".repeat(150) });
  /** Three full items plus a small one whose reason is sized so the block is exactly `target` long. */
  function nearLimit(target: number, firstItem = full("e-0", "0")) {
    const items = [firstItem, full("e-1", "1"), full("e-2", "2")];
    for (let size = 1; size <= 200; size++) {
      const small = stanceItem("e-3", "Small habit.", {
        status: "adopted",
        reason: "z".repeat(size),
        first_seen: "2026-11-02",
      });
      const length = renderStance(stanceWith([], [...items, small]), NOW).length;
      if (length === target) return [...items, small];
    }
    throw new Error("cannot size the fixture");
  }

  test("a ready candidate that would push the block over the limit is kept as a candidate", async () => {
    const evolving = nearLimit(MAX_BODY - 10);
    const days = ["2026-11-25", "2026-11-26", "2026-11-27"];
    const result = run(stanceWith([], evolving), [obs("Keep replies short.", days, ["a", "b"])]);
    expect(result.events).toEqual([]);
    expect(result.stance.evolving).toHaveLength(evolving.length);
    expect(result.candidates.candidates.map((c) => c.statement)).toEqual(["Keep replies short."]);
    expect(renderStance(result.stance, NOW).length).toBeLessThanOrEqual(MAX_BODY);
    await writeStance(await temp.make(), result.stance);
  });

  test("a promotion that would push the block over the limit is not made", () => {
    // Moving one item to core adds a "Core:" heading, which does not fit in the last few characters.
    const first = { ...full("e-0", "0"), first_seen: "2026-11-01", last_confirmed: "2026-11-15" };
    const evolving = nearLimit(MAX_BODY - 3, first);
    const promoted = stanceWith([{ ...first, status: "confirmed" }], evolving.slice(1));
    expect(() => renderStance(promoted, NOW)).toThrow();
    const result = run(stanceWith([], evolving), [obs(first.statement, ["2026-11-16"], ["c"])]);
    expect(result.stance.core).toEqual([]);
    expect(result.events).toEqual([]);
    expect(renderStance(result.stance, NOW).length).toBeLessThanOrEqual(MAX_BODY);
  });

  /** Three full core items plus a small one, sized so the core-only block is exactly `target` long. */
  function coreNearLimit(target: number) {
    const items = [full("c-0", "0"), full("c-1", "1"), full("c-2", "2")].map((item) => ({
      ...item,
      status: "confirmed" as const,
    }));
    for (let size = 1; size <= 200; size++) {
      const small = stanceItem("c-3", "Small habit.", { reason: "z".repeat(size) });
      const all = [...items, small];
      if (renderStance(stanceWith(all), NOW).length === target) return all;
    }
    throw new Error("cannot size the fixture");
  }

  test("a demotion that would push the block over the limit retires the item instead", async () => {
    const items = coreNearLimit(MAX_BODY - 3);
    items[0] = { ...items[0], contradicted_days: ["2026-11-20", "2026-11-21"] };
    expect(() => renderStance(stanceWith(items.slice(1), [items[0]]), NOW)).toThrow();
    const result = run(stanceWith(items), []);
    expect(result.stance.core.map((i) => i.id)).toEqual(["c-1", "c-2", "c-3"]);
    expect(result.stance.evolving).toEqual([]);
    expect(result.events.map((e) => [e.event, e.id])).toEqual([["retired", "c-0"]]);
    await writeStance(await temp.make(), result.stance);
  });

  test("a promotion that fits now but not once stale is not made", () => {
    const items = coreNearLimit(MAX_BODY - 10);
    const first = { ...items[0], status: "adopted" as const, last_confirmed: "2026-11-15" };
    const evolving = [{ ...first, first_seen: "2026-11-01" }];
    const core = items.slice(1);
    const promoted = { ...evolving[0], status: "confirmed" as const };
    const stale = new Date("2027-01-15T00:00:00Z");
    const staleStance = { ...stanceWith([...core, promoted]), updated_at: NOW.toISOString() };
    expect(renderStance(staleStance, NOW).length).toBeLessThanOrEqual(MAX_BODY);
    expect(() => renderStance(staleStance, stale)).toThrow(/limit/);
    const result = run(stanceWith(core, evolving), [obs(first.statement, ["2026-11-16"], ["c"])]);
    expect(result.stance.core).toHaveLength(core.length);
    expect(result.events).toEqual([]);
  });
});

describe("contradiction and demotion", () => {
  const core = (extra = {}) => stanceItem("s-001", "Keep replies short.", extra);
  const contradict = (
    days: string[],
    reason = "Owner asked for fuller explanations on two separate days.",
  ) => obs("Give fuller explanations.", days, ["c"], { contradicts: "s-001", reason });

  test("a contradiction on one day does not demote", () => {
    const result = run(stanceWith([core()]), [contradict(["2026-11-26"])]);
    expect(result.stance.core.map((i) => i.id)).toEqual(["s-001"]);
    expect(result.stance.core[0].contradicted_days).toEqual(["2026-11-26"]);
    expect(result.events).toEqual([]);
  });

  test("the same day reported twice still counts once", () => {
    const result = run(stanceWith([core()]), [
      contradict(["2026-11-26"]),
      contradict(["2026-11-26"]),
    ]);
    expect(result.stance.core).toHaveLength(1);
  });

  test.each([
    ["two days in one run", [core()], [contradict(["2026-11-26", "2026-11-28"])]],
    [
      "one day in each of two runs",
      [core({ contradicted_days: ["2026-11-20"] })],
      [contradict(["2026-11-28"])],
    ],
  ])("%s demotes core to evolving with a retired_reason", (_name, items, observations) => {
    const result = run(stanceWith(items), observations);
    expect(result.stance.core).toEqual([]);
    expect(result.stance.evolving).toEqual([
      expect.objectContaining({
        id: "s-001",
        status: "demoted",
        contradicted_days: [],
        retired_reason: "Owner asked for fuller explanations on two separate days.",
      }),
    ]);
    expect(result.events.map((e) => e.event)).toEqual(["demoted"]);
  });

  test("a contradicted evolving item is retired and logged, not demoted", () => {
    const evolving = stanceItem("s-001", "Keep replies short.", { status: "adopted" });
    const result = run(stanceWith([], [evolving]), [contradict(["2026-11-26", "2026-11-28"])]);
    expect(result.stance.evolving).toEqual([]);
    expect(result.events.map((e) => e.event)).toEqual(["retired"]);
  });

  test("a contradiction naming an unknown item is ignored", () => {
    const result = run(stanceWith([core()]), [
      obs("x y z.", ["2026-11-26"], ["c"], { contradicts: "s-404" }),
    ]);
    expect(result.stance.core[0].contradicted_days).toEqual([]);
  });

  test("at most 2 core demotions per run; the rest wait for the next run", () => {
    const items = ["Alpha habit.", "Bravo habit.", "Charlie habit."].map((statement, i) =>
      stanceItem(`s-00${i + 1}`, statement, { contradicted_days: ["2026-11-20", "2026-11-21"] }),
    );
    const result = run(stanceWith(items), []);
    expect(result.stance.core.map((i) => i.id)).toEqual(["s-003"]);
    expect(result.stance.evolving.map((i) => i.id)).toEqual(["s-001", "s-002"]);
    expect(result.events.filter((e) => e.event === "demoted")).toHaveLength(2);
  });

  test("demotions use up the core-change budget before promotions", () => {
    const demoted = ["Alpha habit.", "Bravo habit."].map((statement, i) =>
      stanceItem(`s-00${i + 1}`, statement, { contradicted_days: ["2026-11-20", "2026-11-21"] }),
    );
    const ready = stanceItem("s-009", "Keep replies short.", {
      status: "adopted",
      first_seen: "2026-11-01",
      last_confirmed: "2026-11-10",
    });
    const result = run(stanceWith(demoted, [ready]), [
      obs("Keep replies short.", ["2026-11-21"], ["c"]),
    ]);
    expect(result.stance.core).toEqual([]);
    expect(result.events.map((e) => e.event)).toEqual(["demoted", "demoted"]);
  });
});

describe("demotion cutoff across windows", () => {
  const core = stanceItem("s-001", "Keep replies short.", {
    contradicted_days: ["2026-11-20", "2026-11-26"],
  });
  const contradict = (days: string[]) =>
    obs("Give fuller explanations.", days, ["c"], {
      contradicts: "s-001",
      reason: "Owner asked for fuller explanations on separate days.",
    });
  const later = (iso: string) => new Date(`${iso}T06:00:00Z`);
  const second = { from: "2026-11-25", to: "2026-12-08" };

  test("contradiction days from before the demotion do not retire the item on the next run", () => {
    const demoted = run(stanceWith([core]), []);
    expect(demoted.stance.evolving[0]).toEqual(
      expect.objectContaining({ status: "demoted", demoted_on: WINDOW.to }),
    );
    const again = evolve(
      demoted.stance,
      demoted.candidates,
      [contradict(["2026-11-26", "2026-12-01"])],
      second,
      later("2026-12-09"),
    );
    expect(again.stance.evolving.map((i) => i.id)).toEqual(["s-001"]);
    expect(again.stance.evolving[0].contradicted_days).toEqual([]);
    expect(again.events).toEqual([]);
  });

  test("contradictions after the demotion still retire it", () => {
    const demoted = run(stanceWith([core]), []);
    const again = evolve(
      demoted.stance,
      demoted.candidates,
      [contradict(["2026-12-03", "2026-12-05"])],
      second,
      later("2026-12-09"),
    );
    expect(again.stance.evolving).toEqual([]);
    expect(again.events.map((e) => e.event)).toEqual(["retired"]);
  });

  test("a stance file without demoted_on still parses and counts every day", () => {
    const evolving = stanceItem("s-001", "Keep replies short.", {
      status: "adopted",
      contradicted_days: ["2026-11-20", "2026-11-26"],
    });
    const result = run(stanceWith([], [evolving]), []);
    expect(result.stance.evolving).toEqual([]);
  });
});

// ---------------------------------------------------------------- validation

const inputs: SafeLine[] = [
  { conversation: "conv-a", day: "2026-11-25", speaker: "owner", text: "that was too long" },
  { conversation: "conv-b", day: "2026-11-26", speaker: "cos", text: "Here is the answer." },
];
const raw = (statement: string, reason: string, extra: Record<string, unknown> = {}) => ({
  statement,
  reason,
  kind: "conduct",
  source_days: ["2026-11-25"],
  conversation_ids: ["conv-a"],
  ...extra,
});
const REASON = "Owner said replies were too long on two occasions.";

describe("anti-mirroring and anti-sycophancy", () => {
  test.each([
    ["great job, thanks", "Owner praised the reply."],
    ["Mirror the owner's praise.", "great job, thanks"],
    ["Keep doing what the owner liked.", "Owner loved it, really great, thanks so much."],
    ["Keep replies short.", "great job"],
    ["Keep replies short.", "Well done and good job overall for the owner today."],
  ])("bare approval or flattery (%s / %s) is rejected", (statement, reason) => {
    expect(validateObservations([raw(statement, reason)], inputs)).toEqual([]);
  });

  test("a conduct remark with a reasoned basis is kept", () => {
    const kept = validateObservations([raw("Keep replies short.", REASON)], inputs);
    expect(kept).toEqual([
      expect.objectContaining({
        statement: "Keep replies short.",
        days: ["2026-11-25"],
        conversations: ["conv-a"],
      }),
    ]);
  });

  test("the intake classifier separates conduct feedback from approval", () => {
    expect(isConductFeedback("that was too long")).toBe(true);
    expect(isConductFeedback("please ask fewer questions")).toBe(true);
    expect(isConductFeedback("great job, thanks")).toBe(false);
    expect(isBareApproval("Keep replies short.", REASON)).toBe(false);
    expect(isBareApproval("Keep replies short.", "ok thanks")).toBe(true);
  });

  test("owner approval never reaches the model: the run is skipped and nothing is written", async () => {
    const dir = await temp.make();
    const infer = vi.fn<InferStance>(() => Promise.resolve([]));
    const lines = [archive("owner", "great job, thanks"), archive("owner", "perfect, love it")];
    expect(await runStanceUpdate({ dir, lines, infer, now: NOW })).toEqual({
      status: "skipped",
      events: [],
    });
    expect(infer).not.toHaveBeenCalled();
    expect(await readdir(dir)).toEqual([]);
  });
});

describe("owner-fact and personal-content rejection", () => {
  test.each([
    ["a named person", "Ask Sarah Lopez before sending anything."],
    ["a title and surname", "Check with Dr Jones first."],
    ["a date of birth", "Remember the birthday is 1990-04-12."],
    ["a calendar date", "Reply before 14 March every time."],
    ["an employer", "Mention that he works at Initech."],
    ["a health remark", "Avoid early calls because of the migraine."],
    ["a family relation", "Check with his wife before booking."],
    ["a money figure", "Flag anything above $5000."],
    ["an email address", "Write to someone@example.invalid first."],
  ])("a statement with %s is dropped", (_name, statement) => {
    expect(validateObservations([raw(statement, REASON)], inputs)).toEqual([]);
    expect(validateObservations([raw("Keep replies short.", statement)], inputs)).toEqual([]);
  });

  test.each([
    "My hands get tired after long sessions.",
    "I grew up in a small town, so I prefer plain talk.",
    "I have ten years of experience running projects.",
    "I remember my childhood and it shaped how I work.",
    "As a human I get hungry, so I answer briefly.",
    "I studied at university and worked for years in finance.",
    "I am 45 years old.",
  ])("drops the first-person human-life claim %j", (claim) => {
    expect(claimsHumanLife(claim)).toBe(true);
    expect(isPersonalStatement(claim)).toBe(true);
    expect(validateObservations([raw(claim, REASON)], inputs)).toEqual([]);
    expect(validateObservations([raw("Keep replies short.", claim)], inputs)).toEqual([]);
  });

  test.each([
    "Keep replies short.",
    "Lead with the answer.",
    "Offer two buttons when a choice is bounded.",
  ])("ordinary conduct %j is not read as a human-life claim", (statement) => {
    expect(claimsHumanLife(statement)).toBe(false);
    expect(isPersonalStatement(statement)).toBe(false);
    expect(validateObservations([raw(statement, REASON)], inputs)).toEqual([
      expect.objectContaining({ statement }),
    ]);
  });

  test.each([
    ["not an object", 5],
    [
      "missing reason",
      {
        statement: "Keep replies short.",
        kind: "conduct",
        source_days: ["2026-11-25"],
        conversation_ids: ["conv-a"],
      },
    ],
    ["unknown kind", raw("Keep replies short.", REASON, { kind: "mood" })],
    ["statement over 200 characters", raw("x".repeat(201), REASON)],
    ["reason over 200 characters", raw("Keep replies short.", `${REASON} `.repeat(5))],
    ["empty statement", raw("   ", REASON)],
    [
      "conversation not in the inputs",
      raw("Keep replies short.", REASON, { conversation_ids: ["conv-z"] }),
    ],
    ["day not in the inputs", raw("Keep replies short.", REASON, { source_days: ["2026-11-20"] })],
    ["no evidence days", raw("Keep replies short.", REASON, { source_days: [] })],
  ])("malformed or unsupported output (%s) is dropped", (_name, entry) => {
    expect(validateObservations([entry], inputs)).toEqual([]);
  });

  test("evidence is narrowed to the days and conversations that the inputs support", () => {
    const [kept] = validateObservations(
      [
        raw("Keep replies short.", REASON, {
          source_days: ["2026-11-25", "2026-11-26", "2026-11-20"],
          conversation_ids: ["conv-a", "conv-b", "conv-z"],
        }),
      ],
      inputs,
    );
    expect(kept.days).toEqual(["2026-11-25", "2026-11-26"]);
    expect(kept.conversations).toEqual(["conv-a", "conv-b"]);
  });

  test("secrets are redacted from statements that are kept", () => {
    const [kept] = validateObservations(
      [raw("Keep replies short.", `${REASON} Bearer abcdefghijklmnop1234567890`)],
      inputs,
    );
    expect(kept.reason).not.toContain("abcdefghijklmnop1234567890");
  });
});

describe("intake filter", () => {
  const owner = (text: string) => archive("owner", text);
  const cos = (text: string) => archive("cos", text);

  test.each([
    ["a health line", cos("You mentioned your doctor appointment on Friday.")],
    ["a family line", cos("Say hello to your wife.")],
    ["a financial line", cos("Your salary review is due.")],
    ["a contact detail", cos("Reach me at someone@example.invalid.")],
    ["a phone number", cos("Call +44 7700 900123 now.")],
    ["an owner line that is not conduct feedback", owner("Remind me about the quarterly numbers.")],
    [
      "an owner line with personal content inside feedback",
      owner("too long, I was at the doctor all day"),
    ],
    ["an empty line", cos("   ")],
  ])("drops %s", (_name, line) => {
    expect(safeLines([line])).toEqual([]);
  });

  test("keeps CoS lines and owner conduct feedback, with a hashed conversation id and a day", () => {
    const lines = safeLines([cos("Here is the answer."), owner("that was too long")]);
    expect(lines.map((l) => [l.speaker, l.text, l.day])).toEqual([
      ["cos", "Here is the answer.", "2026-11-25"],
      ["owner", "that was too long", "2026-11-25"],
    ]);
    expect(lines[0].conversation).toMatch(/^[0-9a-f]{12}$/);
    expect(lines[0].conversation).not.toContain("conv");
  });

  test("redacts secrets in kept lines", () => {
    const [line] = safeLines([cos("Set password = abcdefghijklmnop1234567890 for this.")]);
    expect(line.text).not.toContain("abcdefghijklmnop1234567890");
  });

  test.each([
    ["a line naming a person", cos("I told Alice Johnson that it was done.")],
    ["a dated line", cos("The review is due 2026-12-14.")],
    ["a written date", cos("We agreed on March 5 for this.")],
    ["a human-life claim", cos("As a human I get tired by evening.")],
  ])("%s never reaches the model request", async (_name, line) => {
    const dir = await temp.make();
    const infer = vi.fn<InferStance>(() => Promise.resolve([]));
    await runStanceUpdate({ dir, infer, now: NOW, lines: [line, cos("Done.")] });
    expect(infer.mock.calls[0][0].lines.map((l) => l.text)).toEqual(["Done."]);
  });

  test.each([
    ["sick", true],
    ["my mortgage", true],
    ["Keep it short", false],
  ])("isPersonalContent(%s) is %s", (text, expected) => {
    expect(isPersonalContent(text)).toBe(expected);
  });
});

// --------------------------------------------------- orchestration (integration)

let lineNo = 0;
function archive(
  speaker: "owner" | "cos",
  text: string,
  day = "2026-11-25",
  conversation = "conv-a",
): ArchiveLine {
  return {
    entry_id: `e-${lineNo++}`,
    conversation_id: conversation,
    speaker,
    text,
    timestamp: `${day}T09:00:00Z`,
  };
}

describe("weekly update with an injected fake model", () => {
  /** Observation that cites a hashed conversation and day exactly as the model would see them. */
  function fakeInfer(statement: string): InferStance {
    return ({ lines }) =>
      Promise.resolve([
        {
          statement,
          reason: REASON,
          kind: "conduct",
          source_days: [...new Set(lines.map((l) => l.day))],
          conversation_ids: [...new Set(lines.map((l) => l.conversation))],
        },
      ]);
  }
  const week = (days: string[]) =>
    days.flatMap((day, i) => [archive("owner", "that was too long", day, `c-${i % 2}`)]);

  test("evidence over three days and two conversations is adopted; files are private and history has no text", async () => {
    const dir = await temp.make();
    const lines = week(["2026-11-25", "2026-11-26", "2026-11-27"]);
    const result = await runStanceUpdate({
      dir,
      lines,
      infer: fakeInfer("Keep replies short."),
      now: NOW,
    });
    expect(result.status).toBe("updated");
    expect(result.events.map((e) => e.event)).toEqual(["adopted"]);

    const loaded = await loadStance(dir);
    expect(loaded.status === "ok" && loaded.stance.evolving.map((i) => i.statement)).toEqual([
      "Keep replies short.",
    ]);
    for (const file of [STANCE_FILE, CANDIDATES_FILE, HISTORY_FILE])
      expect((await stat(join(dir, file))).mode & 0o777).toBe(0o600);
    expect((await stat(dir)).mode & 0o777).toBe(0o700);
    const history = await readFile(join(dir, HISTORY_FILE), "utf8");
    expect(history).not.toContain("Keep replies short");
    expect(history).not.toContain("too long");
  });

  test("the model receives only safe lines and existing items, never personal lines", async () => {
    const dir = await temp.make();
    const infer = vi.fn<InferStance>(() => Promise.resolve([]));
    await runStanceUpdate({
      dir,
      infer,
      now: NOW,
      lines: [
        archive("owner", "that was too long"),
        archive("owner", "my doctor said rest"),
        archive("cos", "Done."),
      ],
    });
    const request = infer.mock.calls[0][0];
    expect(request.lines.map((l) => l.text)).toEqual(["that was too long", "Done."]);
    expect(request.existing).toEqual([]);
  });

  test("a corrupt stance aborts the run without rewriting it", async () => {
    const dir = await temp.make();
    await writeFile(join(dir, STANCE_FILE), "{ broken");
    const infer = vi.fn<InferStance>(() => Promise.resolve([]));
    await expect(
      runStanceUpdate({ dir, lines: week(["2026-11-25"]), infer, now: NOW }),
    ).rejects.toThrow(/Stance not updated/);
    expect(await readFile(join(dir, STANCE_FILE), "utf8")).toBe("{ broken");
    expect(infer).not.toHaveBeenCalled();
    expect(await readdir(dir)).toEqual([STANCE_FILE]);
  });

  test("a model returning unusable output changes nothing", async () => {
    const dir = await temp.make();
    await writeStance(dir, stanceWith([stanceItem("s-001", "Lead with the answer.")]));
    const before = await readFile(join(dir, STANCE_FILE), "utf8");
    const result = await runStanceUpdate({
      dir,
      lines: week(["2026-11-25"]),
      infer: () => Promise.resolve([{ nonsense: true }, "text", null]),
      now: NOW,
    });
    expect(result.events).toEqual([]);
    const after = JSON.parse(await readFile(join(dir, STANCE_FILE), "utf8")) as Stance;
    expect(after.core).toEqual((JSON.parse(before) as Stance).core);
  });
});
