# Request an assessment

Use when a desired product outcome is clear but feasibility, technical options,
or the smallest useful milestone is unresolved. Supply the current spec or
decided product context, constraints, priority weights, and the decision the
assessment must support. This requests assessment, not implementation.

For confirmed execution authority (UI design, new features, bug fixes), use
[Commission work](commission-work.md). For weighted research reports or
presentations/artifacts, use
[Commission report or artifact](commission-report-or-artifact.md).

## Agent Mail example

Tool: `send_agent_message`. This fictional import feature illustrates the
message shape; replace its project, paths, and context with actual artifacts.

```json
{
  "recipient": "manager",
  "message_type": "chat",
  "content": {
    "project": "atlas",
    "objective": "Assess feasibility and recommend the smallest useful first milestone for project import. Assessment only; implementation is not authorized.",
    "body": "Authority & mode: Assessment only; do not implement or change code.\n\nDecided (fixed — desired outcome):\n- Core goal: import one project and show a clear final success or failure result.\n- Broader proposal under consideration: bulk import, automatic retries, and live progress streaming.\n\nConstraints & weights:\n- Budget means bounded scope and tradeoffs; shipping a reliable single-project flow quickly weighs more than covering bulk/live-progress edge cases up front.\n- Current spec: specs/project-import/spec-v1.md (illustrative; use the resolved real spec).\n\nOpen for Manager:\n- Technical feasibility, smallest credible milestone boundary, and key risks or unknowns.",
    "requirements": [
      "Compare a smaller milestone with the full proposal.",
      "Identify the achievement, deferred scope, and consequences of deferral.",
      "Separate evidence-backed findings from assumptions and unresolved feasibility questions."
    ]
  },
  "reply_expectation": { "window": "medium" }
}
```

## Adaptation and next step

Use concrete, observable items in `requirements[]`; Manager's `complete` reply
covers them by position with evidence. Choose the response window for the depth
of assessment, not as a delivery estimate. CoS evaluates Manager's findings and
records its product decision through `project-management`; a separate go/no-go
mail is unnecessary.
