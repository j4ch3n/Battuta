import { describe, expect, test } from "vitest";
import {
  MAX_BODY,
  PRECEDENCE_LINE,
  STANCE_HEADING,
  candidatesSchema,
  emptyCandidates,
  emptyStance,
  isStale,
  renderStance,
  stanceSchema,
} from "../cos-stance-schema.ts";
import { NOW, stanceItem, validStance } from "./cos-stance-fixtures.ts";

describe("stance schema", () => {
  test("a valid fixture parses, and the empty stance and candidates are valid", () => {
    expect(stanceSchema.safeParse(validStance()).success).toBe(true);
    expect(stanceSchema.safeParse(emptyStance(NOW)).success).toBe(true);
    expect(candidatesSchema.safeParse(emptyCandidates()).success).toBe(true);
  });

  const stance = validStance();
  const item = stance.core[0];
  test.each([
    ["top-level unknown key", { ...stance, extra: 1 }],
    ["item-level unknown key", { ...stance, core: [{ ...item, extra: 1 }] }],
    ["window unknown key", { ...stance, window: { ...stance.window, extra: 1 } }],
    ["missing schema", (({ schema: _schema, ...rest }) => rest)(stance)],
    ["wrong schema version", { ...stance, schema: "cos-stance/2" }],
    [
      "more than 8 core items",
      { ...stance, core: Array.from({ length: 9 }, (_, i) => ({ ...item, id: `s-${i}` })) },
    ],
    [
      "more than 8 evolving items",
      { ...stance, evolving: Array.from({ length: 9 }, (_, i) => ({ ...item, id: `s-${i}` })) },
    ],
    [
      "statement over 200 characters",
      { ...stance, core: [{ ...item, statement: "x".repeat(201) }] },
    ],
    ["reason over 200 characters", { ...stance, core: [{ ...item, reason: "y".repeat(201) }] }],
    ["empty statement", { ...stance, core: [{ ...item, statement: "  " }] }],
    ["bad date", { ...stance, core: [{ ...item, first_seen: "01/11/2026" }] }],
    ["bad status", { ...stance, core: [{ ...item, status: "pending" }] }],
    ["non-datetime updated_at", { ...stance, updated_at: "yesterday" }],
  ])("rejects %s", (_name, value) => {
    expect(stanceSchema.safeParse(value).success).toBe(false);
  });

  test("accepts exactly 8 items and exactly 200 characters", () => {
    const edge = {
      ...stance,
      core: Array.from({ length: 8 }, (_, i) => ({
        ...item,
        id: `s-${i}`,
        statement: "x".repeat(200),
        reason: "y".repeat(200),
      })),
    };
    expect(stanceSchema.safeParse(edge).success).toBe(true);
  });

  test("candidate files reject unknown keys and a wrong schema", () => {
    expect(candidatesSchema.safeParse({ ...emptyCandidates(), extra: 1 }).success).toBe(false);
    expect(candidatesSchema.safeParse({ ...emptyCandidates(), schema: "x" }).success).toBe(false);
  });
});

describe("renderStance", () => {
  const body = () => renderStance(stanceSchema.parse(validStance()), NOW);

  test("stays within the limit, states precedence and keeps the stance distinct from the owner card", () => {
    const text = body();
    expect(text.length).toBeLessThanOrEqual(MAX_BODY);
    expect(text.startsWith(STANCE_HEADING)).toBe(true);
    expect(text).toContain(PRECEDENCE_LINE);
    expect(text).not.toMatch(/^# Owner/m);
  });

  test("is deterministic and lists core before recent items in stored order", () => {
    expect(body()).toBe(body());
    const text = body();
    expect(text.indexOf("Core:")).toBeLessThan(text.indexOf("Recent (still forming):"));
    const two = stanceSchema.parse({
      ...validStance(),
      core: [stanceItem("s-001", "First habit."), stanceItem("s-003", "Second habit.")],
    });
    const rendered = renderStance(two, NOW);
    expect(rendered.indexOf("First habit.")).toBeLessThan(rendered.indexOf("Second habit."));
  });

  test("throws when the body exceeds the limit", () => {
    const big = stanceSchema.parse({
      ...validStance(),
      core: Array.from({ length: 8 }, (_, i) => ({
        ...stanceItem(`s-${i}`, "x".repeat(200)),
        reason: "y".repeat(200),
      })),
    });
    expect(() => renderStance(big, NOW)).toThrow(/limit/);
  });

  test("a stance with nothing to show renders empty", () => {
    expect(renderStance(emptyStance(NOW), NOW)).toBe("");
    expect(renderStance({ ...emptyStance(NOW), evolving: validStance().evolving }, NOW)).toContain(
      "Recent (still forming):",
    );
  });

  test("a stance older than 21 days shows core only with a dated note", () => {
    const stance = stanceSchema.parse(validStance());
    const later = new Date("2026-12-23T06:00:00Z");
    expect(isStale(stance, new Date("2026-12-22T05:45:00Z"))).toBe(false);
    expect(isStale(stance, later)).toBe(true);
    const text = renderStance(stance, later);
    expect(text).toContain("(last updated 2026-12-01)");
    expect(text).toContain("Core:");
    expect(text).not.toContain("Recent");
    expect(text).not.toContain("Offer two buttons");
  });

  test("a stale stance with no core renders nothing", () => {
    const stance = stanceSchema.parse({ ...validStance(), core: [] });
    expect(renderStance(stance, new Date("2027-01-30T00:00:00Z"))).toBe("");
  });
});
