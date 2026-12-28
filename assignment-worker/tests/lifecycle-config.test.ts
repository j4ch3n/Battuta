import { readFileSync } from "node:fs";
import { expect, test } from "vitest";
import { parse } from "yaml";
import { delegatePlan } from "../delegation.ts";
import type { DelegateSettings } from "../contracts.ts";

const config: unknown = parse(
  readFileSync(new URL("../../config/assignment-lifecycle.yaml", import.meta.url), "utf8"),
);

function hasDelegate(value: unknown): value is { delegate: DelegateSettings } {
  return typeof value === "object" && value !== null && "delegate" in value && !!value.delegate;
}

if (!hasDelegate(config)) throw new Error("lifecycle config has no delegate settings");
const delegate = config.delegate;

test("the coder review row resolves to claude on claude-sonnet-5-5", () => {
  expect(delegatePlan(delegate, "coder", "review", "medium")).toMatchObject({
    harness: "claude",
    model: "claude-sonnet-5-5",
  });
});

test("changing only the coder review row changes the harness used", () => {
  const changed = structuredClone(delegate) as unknown as {
    models: { coder: { review: { harness: string } } };
  };
  changed.models.coder.review.harness = "agy";
  expect(
    delegatePlan(changed as unknown as DelegateSettings, "coder", "review", "medium").harness,
  ).toBe("agy");
  expect(delegatePlan(delegate, "coder", "implement", "medium").harness).toBe(
    delegatePlan(changed as unknown as DelegateSettings, "coder", "implement", "medium").harness,
  );
});
