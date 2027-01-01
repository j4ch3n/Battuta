import { expect, test } from "vitest";
import { Value } from "typebox/value";
import {
  ClaimedSchema,
  DetailSchema,
  LifecycleSettingsSchema,
  fill,
  messageText,
  parseBinding,
  parseExecutionResult,
  parseValue,
  declaresDelegation,
  parseWorkerType,
  validEarlierNotes,
} from "../contracts.ts";
import { detail, settings } from "./fixtures.ts";

test("a claimed assignment carries its sources to the worker", () => {
  const sources = [
    { kind: "doc_cache", id: "0123456789abcdef", origin: "/home/o/spec.pdf" },
    {
      kind: "assignment_file",
      id: "assignment-files/assignments/0a1b2c3d/report.pdf",
      assignment_id: "0a1b2c3d",
    },
  ];
  const d = detail();
  expect(
    parseValue(DetailSchema, { ...d, assignment: { ...d.assignment, sources } }).assignment.sources,
  ).toEqual(sources);
  expect(() =>
    parseValue(DetailSchema, { ...d, assignment: { ...d.assignment, sources: [{ kind: "ftp" }] } }),
  ).toThrow();
});

test.each(["completed", "blocked"] as const)(
  "accepts truthful %s with exact nonblank evidence",
  (outcome) => {
    const value = {
      outcome,
      summary: "Verified result",
      evidence: ["tests/proof.ts"],
      ...(outcome === "blocked" ? { blocker: "Missing input" } : {}),
    };
    expect(parseExecutionResult(value)).toEqual(value);
    expect(parseExecutionResult({ ...value, evidence: [] })).toEqual({ ...value, evidence: [] });
  },
);
test.each([
  { summary: "\u00a0" },
  { summary: "bad\0value" },
  { outcome: "blocked" },
  { evidence: [" "] },
  { evidence: [null] },
  { evidence: [["nested"]] },
  { assignment_id: "12345678" },
  { claimed_at: "token" },
  { blocker: "Unexpected" },
])("rejects malformed or identity-bearing reports: %j", (patch) => {
  expect(() =>
    parseExecutionResult({ outcome: "completed", summary: "Done", evidence: [], ...patch }),
  ).toThrow();
});

test("saved bindings preserve exact ownership tokens but use the current session file", () => {
  const saved = {
    project: "Atlas",
    assignment_id: "1234abcd",
    claimed_at: "2026-11-04T12:00:00.123456+00:00",
    claimed_by: "worker-a",
    difficulty: "hard",
    session_file: "/old",
  };
  expect(parseBinding(saved, "/current")).toEqual({ ...saved, session_file: "/current" });
  const legacy = {
    project: saved.project,
    assignment_id: saved.assignment_id,
    claimed_at: saved.claimed_at,
    difficulty: saved.difficulty,
  };
  expect(parseBinding(legacy, "/current").claimed_by).toBeNull();
  for (const value of [
    null,
    {},
    { ...saved, claimed_at: "not-time" },
    { ...saved, claimed_by: {} },
    { ...saved, difficulty: undefined },
    { ...saved, difficulty: "trivial" },
  ])
    expect(() => parseBinding(value, "/current")).toThrow();
});
test("the configured worker type is one of the known types", () => {
  for (const type of ["coder", "researcher", "influencer"])
    expect(parseWorkerType(type)).toBe(type);
  for (const value of [undefined, "", "general", "Coder", "constructor", ["coder"], null])
    expect(() => parseWorkerType(value)).toThrow(/coder, researcher, influencer/);
});

test("a completed report needs outcome, summary and evidence and nothing else", () => {
  expect(
    parseExecutionResult({
      outcome: "completed",
      summary: "Verified",
      evidence: ["pnpm test: 180 passed"],
    }),
  ).toEqual({ outcome: "completed", summary: "Verified", evidence: ["pnpm test: 180 passed"] });
});

test("a blocked report with a blocker is accepted", () => {
  expect(
    parseExecutionResult({
      outcome: "blocked",
      summary: "Cannot reach the API",
      evidence: [],
      blocker: "Missing API key",
    }),
  ).toEqual({
    outcome: "blocked",
    summary: "Cannot reach the API",
    evidence: [],
    blocker: "Missing API key",
  });
});

test.each([
  [
    "blocked without blocker",
    { outcome: "blocked", summary: "Stopped", evidence: [] },
    /blocker is required when outcome is "blocked"/,
  ],
  ["missing summary", { outcome: "completed", evidence: [] }, /summary is required/],
  [
    "wrong outcome",
    { outcome: "done", summary: "Done", evidence: [] },
    /outcome must be "completed" or "blocked"; got "done"/,
  ],
  ["missing outcome", { summary: "Done", evidence: [] }, /outcome is required/],
  [
    "blocker on a completed report",
    { outcome: "completed", summary: "Done", evidence: [], blocker: "none" },
    /blocker is only allowed when outcome is "blocked"/,
  ],
  [
    "unknown field",
    { outcome: "completed", summary: "Done", evidence: [], assignment_id: "1234abcd" },
    /Unknown report field "assignment_id"/,
  ],
  [
    "evidence not an array",
    { outcome: "completed", summary: "Done", evidence: "proof" },
    /evidence is required/,
  ],
])("%s is rejected with a field-specific message", (_name, value, message) => {
  expect(() => parseExecutionResult(value)).toThrow(message);
});

test.each([
  ["assignment_id", "1234abcd"],
  ["worker", "worker-1"],
  ["claimed_at", "2026-11-04T12:00:00.123456+00:00"],
  ["position", "3"],
] as const)("fill substitutes {%s} in objective and body", (name, value) => {
  const filled = fill(
    { objective: `A {${name}} B`, body: `{${name}}{${name}}` },
    { [name]: value },
  );
  expect(filled).toEqual({ objective: `A ${value} B`, body: `${value}${value}` });
});
test("messageText puts a blank line between objective and body", () => {
  expect(messageText({ objective: "Stop", body: "Reason" })).toBe("Stop\n\nReason");
});

test("lifecycle settings require the delegate effort table and strict model rows", () => {
  const valid = settings();
  expect(Value.Check(LifecycleSettingsSchema, valid)).toBe(true);
  const rest: Record<string, unknown> = { ...valid.delegate };
  delete rest.effort;
  expect(Value.Check(LifecycleSettingsSchema, { ...valid, delegate: rest })).toBe(false);
  const row = { harness: "codex", model: "x" };
  expect(
    Value.Check(LifecycleSettingsSchema, {
      ...valid,
      delegate: { ...valid.delegate, models: { coder: { plan: row } } },
    }),
  ).toBe(false);
});

test.each([
  ["a traversing folder", { assignment_id: "aaaaaaaa", goal: "g", folder: "p/work/../aaaaaaaa" }],
  ["a mismatched id", { assignment_id: "aaaaaaaa", goal: "g", folder: "p/work/bbbbbbbb" }],
  ["a dotted project", { assignment_id: "aaaaaaaa", goal: "g", folder: "../work/aaaaaaaa" }],
  ["an absolute folder", { assignment_id: "aaaaaaaa", goal: "g", folder: "/p/work/aaaaaaaa" }],
])("a claim drops an earlier note with %s and keeps the good one", (_name, note) => {
  const good = { assignment_id: "cccccccc", goal: "g", folder: "p/work/cccccccc" };
  const claim = parseValue(ClaimedSchema, { ...detail(), earlierNotes: [note, 7, good] });
  expect(validEarlierNotes(claim.earlierNotes)).toEqual([good]);
});

test("a claim accepts earlier notes in any project, or none", () => {
  const note = { assignment_id: "aaaaaaaa", goal: "g", folder: "other/work/aaaaaaaa" };
  expect(
    validEarlierNotes(
      parseValue(ClaimedSchema, { ...detail(), earlierNotes: [note] }).earlierNotes,
    ),
  ).toEqual([note]);
  expect(parseValue(ClaimedSchema, detail()).earlierNotes).toBeUndefined();
  expect(() => parseValue(DetailSchema, { ...detail(), earlierNotes: [note] })).toThrow();
});

test("saved bindings keep earlier notes", () => {
  const saved = {
    project: "Atlas",
    assignment_id: "1234abcd",
    claimed_at: "2026-11-04T12:00:00Z",
    claimed_by: "worker-a",
    difficulty: "hard",
    earlier_notes: "text",
  };
  expect(parseBinding(saved, "/current").earlier_notes).toBe("text");
});

test("only coder, researcher and ml declare delegation; unknown worker types declare nothing", () => {
  expect(declaresDelegation("coder")).toBe(true);
  expect(declaresDelegation("researcher")).toBe(true);
  expect(declaresDelegation("ml")).toBe(true);
  expect(declaresDelegation("marketer")).toBe(false);
  expect(declaresDelegation("influencer")).toBe(false);
  expect(declaresDelegation(undefined)).toBeUndefined();
  expect(declaresDelegation("unknown")).toBeUndefined();
});
