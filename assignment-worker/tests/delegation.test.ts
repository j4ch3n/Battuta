import { expect, test } from "vitest";
import { delegatePlan, delegationPromptSection } from "../delegation.ts";
import type { DelegateSettings, Difficulty, Effort, WorkerType } from "../contracts.ts";
import { settings } from "./fixtures.ts";

// A test-local table: the behaviour is the lookup, not the configured models.
const effort: Record<Difficulty, Effort> = {
  easy: "xhigh",
  medium: "low",
  hard: "medium",
  hail_mary: "high",
};
const models = {
  coder: {
    first: { harness: "claude", model: "model-a" },
    second: { harness: "agy", model: "model-b" },
  },
  researcher: { third: { harness: "agy", model: "model-c" } },
} as const;
const delegate: DelegateSettings = { ...settings().delegate, effort, models };

const rows = Object.entries(models).flatMap(([type, modes]) =>
  Object.entries(modes).map(([mode, row]) => [type as WorkerType, mode, row] as const),
);

test.each(
  rows.flatMap(([type, mode, row]) =>
    (Object.keys(effort) as Difficulty[]).map(
      (difficulty) => [type, mode, difficulty, { ...row, effort: effort[difficulty] }] as const,
    ),
  ),
)("%s %s at %s difficulty runs on its table row", (type, mode, difficulty, plan) => {
  expect(delegatePlan(delegate, type, mode, difficulty)).toEqual(plan);
});

test.each(["third", "toString", "danger"])("a coder has no %s mode", (mode) => {
  expect(() => delegatePlan(delegate, "coder", mode, "easy")).toThrow(
    new RegExp(`no "${mode}" mode.*first, second`),
  );
});

test("an influencer does not delegate", () => {
  expect(() => delegatePlan(delegate, "influencer", "first", "easy")).toThrow(/do not delegate/);
});

test("the prompt section needs the delegate tool and rows for the worker type", () => {
  const tools = ["read", "delegate", "delegate_modes"];
  const section = delegationPromptSection(tools, delegate, "researcher");
  expect(section).toContain("- third: agy model-c");
  expect(section).not.toContain("model-a");
  expect(delegationPromptSection(["read", "delegate_modes"], delegate, "coder")).toBeUndefined();
  expect(delegationPromptSection(tools, delegate, "influencer")).toBeUndefined();
  expect(delegationPromptSection(tools, undefined, "coder")).toBeUndefined();
});
