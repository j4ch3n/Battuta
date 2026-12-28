# Acceptance criteria for larger tasks

Delivery acceptance criteria are the checklist a larger task is reviewed against once it is built. They are separate from the [requirement-wording checklist prompt](checklist/prompt.md), which tests how well the spec is written, not whether the work meets it.

## When to use

Use only for a larger task: one that is foundational, crosses components, or needs more than one implementation assignment. Everything else skips this process.

## Write the criteria

Manager writes 5 to 8 criteria from the confirmed spec, as the canonical checklist.

- **Traced.** Each criterion names the spec requirement it checks. A criterion with no requirement behind it does not belong; a requirement with none is a gap to resolve before the lock.
- **Observable evidence.** Each names what a separate reviewer can check: a command and its expected output, a file or record, a test, a screen. A reviewer must not need the author to explain it.
- **Pass or fail.** Each can only pass or fail. Avoid vague quality words such as "good", "clean", "robust" or "user-friendly"; state the measurable condition.

Example: `C3 (spec: "Orders over the limit are rejected"): posting an order above the limit returns status 422 and writes no order record. Evidence: the integration test output and an empty orders query.`

## Lock and change

CoS confirms the criteria match the spec, then locks them by confirming the checklist SHA-256 by mail. After the lock, Manager and workers cannot change the criteria. They change only through a new confirmed spec version, after which the affected criteria are updated and locked again.

This is detection, not prevention: the checklist tool can still overwrite the file. A mismatch shows when the spec version and checklist SHA-256 an assignment names differ from the current ones.

## Review

The reviewer works in a separate session from the implementer and receives the same spec version and checklist SHA-256. The first review gives pass or fail for each criterion with its evidence and adds no criteria. Other findings are recorded for later, not as criteria. A re-review covers only the failed criteria and what changed since.
