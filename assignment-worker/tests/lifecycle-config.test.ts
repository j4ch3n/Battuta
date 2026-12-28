import { expect, test } from "vitest";
import { delegatePlan } from "../delegation.ts";
import type { DelegateSettings } from "../contracts.ts";

function table(review: { harness: string; model: string }): DelegateSettings {
  return {
    inactivity_timeout: "5m",
    max_runs: 5,
    effort: { easy: "low", medium: "medium", hard: "high", hail_mary: "xhigh" },
    models: {
      coder: {
        plan: { harness: "claude", model: "plan-model" },
        implement: { harness: "claude", model: "implement-model" },
        review,
      },
    },
  } as unknown as DelegateSettings;
}

test("changing only the coder review row changes the harness used", () => {
  const before = table({ harness: "claude", model: "review-model" });
  const after = table({ harness: "agy", model: "review-model" });
  expect(delegatePlan(before, "coder", "review", "medium").harness).toBe("claude");
  expect(delegatePlan(after, "coder", "review", "medium").harness).toBe("agy");
  expect(delegatePlan(before, "coder", "implement", "medium").harness).toBe(
    delegatePlan(after, "coder", "implement", "medium").harness,
  );
});
