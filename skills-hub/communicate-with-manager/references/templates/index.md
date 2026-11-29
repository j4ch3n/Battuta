# Messages to `manager`

Select the message that advances the commission. CoS is the product-authority
source of intent, settled product/design specifics, audience and priority
weights, constraints, acceptance, and the result needed; `manager` owns
commissioning substantive investigation, breakdown, dependency planning,
assignment coordination, and review of worker execution evidence. This route
description does not limit who may use the template. Read one template and the
matching section of the [task brief guide](../task-brief-guide.md); adapt its
JSON rather than sending fictional details unchanged.

| Situation | Template | Expected next step |
| --- | --- | --- |
| Feasibility, technical options, or scope is unresolved (no execution authority) | [Request assessment](request-assessment.md) | Evidence, alternatives, smallest useful milestone, and unknowns |
| Authorized UI design, new feature, or bug fix delivery | [Commission work](commission-work.md) | Manager plans and commissions worker execution, returning verified evidence against each requirement |
| Authorized research report, weighted comparison, or audience-facing presentation/artifact | [Commission report or artifact](commission-report-or-artifact.md) | Manager commissions research/production and review, returning weighted findings or verified artifact URL/status |
| Manager needs a product ambiguity resolved | [Clarify product scope](clarify-product-scope.md) | Assess or continue from the clarified requirement or saved spec |
| Changed scope affects active work or its next action | [Provide updated context](provide-updated-context.md) | Apply the boundary or pause the affected work |
| A changed requirement invalidates an assumption | [Request reassessment](request-reassessment.md) | Reassess only the affected technical question |

## Before sending

- Use the `project-management` skill when resolving current artifact locations
  or persisting extensive agreed design/UI specs that would be compressed to fit
  the 4,000-character `body` cap.
- Lead with the ask, authorization/mode, and user outcome in `objective`—never
  Manager process boilerplate.
- Structure `body` so every owner-confirmed choice survives intact (`Authority &
  mode`, `Audience, presentation & weights` when applicable, `Decided`,
  `Constraints & exclusions`, `Proposed`, `Open for Manager`). Omit optional
  fields you do not use.
- Put concrete, observable acceptance checks in `requirements[]` (requiring a
  non-null `reply_expectation`). The response window is not an implementation
  deadline. A `complete` result covers each request requirement by its position
  in a passed, evidence-backed check.
- For replies, copy the actual incoming `message_ref` into `parent`; sample
  UUIDs/IDs are illustrative. One direct reply is allowed per message. After a
  progress reply, later mail is a new send with `related_messages`.

CoS saves complete spec versions and records go/no-go with rationale using the
authoring and decision tools available to CoS. Use the `project-management`
skill for managed document authoring and product decisions. A recorded decision
alone does not require mail. Outstanding requests still need answers, and
affected active work needs actionable context.
