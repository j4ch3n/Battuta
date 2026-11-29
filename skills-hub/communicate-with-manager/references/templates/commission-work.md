# Commission authorized work (UI design, feature, or bug fix)

Use only with confirmed execution authority. CoS does not produce Manager's
engineering breakdown or worker TODO plan, **and** CoS must pass every
owner-confirmed product, UI, behavioral, repro, audience, and priority-weight
decision explicitly because `manager` cannot see the owner conversation.

Choose the example closest to the task type and adapt it with real project
context. See the [task brief guide](../task-brief-guide.md) for full checklists.

## UI design and frontend work example (conversation-driven, inline)

Tool: `send_agent_message`. All project names, tickets, and UI details below are
illustrative.

```json
{
  "recipient": "manager",
  "message_type": "chat",
  "content": {
    "project": "atlas",
    "ticket": "ATL-24",
    "objective": "Authorized routine delivery: redesign the project-import summary card on the dashboard so the owner can verify import outcomes at a glance without opening raw logs.",
    "body": "Authority & mode: Execution authorized by owner for this UI update only; routine work (existing dashboard card component, no API/schema/contract changes). Do not deploy or publish.\n\nAudience, presentation & weights:\n- Audience: internal owner checking import runs on desktop and phone.\n- Weights: instant scannability and calm neutral chrome weigh most; visual density and extra controls are secondary.\n\nDecided (fixed — confirmed with owner):\n- Layout: compact 3-row card pinned above the import history table (Row 1: status badge + project name + timestamp; Row 2: 3 inline counters for Imported / Skipped / Failed; Row 3: single 'View errors' expandable drawer, collapsed by default).\n- Visual rules: match existing neutral card chrome; green/amber/red color only on the status pill and a non-zero Failed counter (owner explicitly wants no full-card colored backgrounds).\n- Empty/zero state: hide the 'View errors' drawer trigger when Failed is 0.\n- Interaction: clicking a failed row inside the drawer copies its error ID and shows an inline 'Copied' confirmation.\n\nConstraints & exclusions:\n- Keep existing import API payload unchanged; no new backend endpoints.\n- Exclude CSV export, retry buttons, and live progress polling (all deferred).\n\nProposed (negotiable):\n- Truncate project names over 40 chars with a tooltip so mobile rows do not wrap.\n\nOpen for Manager:\n- Component decomposition, CSS tokens, drawer transition, and verification strategy.",
    "requirements": [
      "Dashboard renders the 3-row summary card above the import history table with status badge, project name, timestamp, and Imported/Skipped/Failed counters.",
      "Green/amber/red status color appears only on the status pill and a non-zero Failed counter; card background stays neutral.",
      "The 'View errors' drawer is collapsed by default, hidden when Failed is 0, and clicking a failed item copies its error ID with inline 'Copied' feedback.",
      "No backend API changes, retry buttons, CSV export, or live polling are introduced."
    ]
  },
  "reply_expectation": { "window": "long" }
}
```

## Bug fix / regression example

Tool: `send_agent_message`. Illustrative bug context; replace with actual
observed symptoms, repro steps, and links.

```json
{
  "recipient": "manager",
  "message_type": "chat",
  "content": {
    "project": "atlas",
    "ticket": "ATL-31",
    "objective": "Authorized routine bug fix: resolve duplicate webhook imports when a retry arrives within 5 seconds of the first delivery.",
    "body": "Authority & mode: Owner authorized diagnosis, fix, and verification; routine work (repairing existing idempotency behavior without changing external webhook contracts). Do not deploy.\n\nWeights:\n- Surgical fix and backward compatibility with existing import records weigh most over broader queue refactoring.\n\nDecided (fixed — observed vs. expected):\n- Observed: two identical project records appear in the dashboard when the webhook sender retries a slow request within 5 seconds (seen twice on 2026-11-28 on staging; error log shows second request passes dedup check before first commit finishes).\n- Expected: repeated deliveries with the same delivery ID result in exactly one imported project and a 200 idempotent response.\n- Repro: POST the same signed webhook payload twice 2 seconds apart against a repo with >50 files.\n\nConstraints & exclusions:\n- Keep existing webhook request/response payload unchanged.\n- Do not redesign the background job runner or add manual dedup UI.\n\nOpen for Manager:\n- Root-cause confirmation, locking/idempotency implementation, and regression test design.",
    "requirements": [
      "Confirm root cause of the 5-second duplicate-import race with evidence.",
      "Replaying the same signed webhook payload 2 seconds apart produces exactly one project record and a 200 idempotent response.",
      "Existing webhook contract and normal single-delivery imports remain unregressed."
    ]
  },
  "reply_expectation": { "window": "long" }
}
```

## New feature backed by a saved spec (when detail exceeds inline `body`)

When an owner conversation produces extensive multi-screen UI or feature
specifications that would be compressed to fit the 4,000-character `body` cap,
persist the full document first through the `project-management` skill
(`init_spec` / `update_spec`), then reference the exact saved version in `body`
while still keeping authority, boundaries, and verifiable `requirements[]`
explicit.

Tool: `send_agent_message`. Illustrative spec path and milestone.

```json
{
  "recipient": "manager",
  "message_type": "chat",
  "content": {
    "project": "atlas",
    "ticket": "ATL-12",
    "objective": "Authorized routine delivery: implement milestone 1 of single-project import per the confirmed v2 spec.",
    "body": "Authority & mode: Owner authorized implementation and verification of milestone 1 only; routine work (uses existing import service boundary, no new external dependencies or schema ownership changes).\n\nAuthoritative spec:\n- Full decided flows, field rules, error states, and copy are saved at specs/project-import/spec-v2.md (illustrative; use the exact saved spec name/version returned by project-spec).\n\nConstraints & exclusions:\n- Milestone 1 covers single-project import with a final success/failure summary and manual retry only.\n- Bulk import, automatic retries, and live progress streaming remain excluded.\n\nWeights:\n- Clear failure diagnostics and clean rollback on partial import weigh more than import speed.\n\nOpen for Manager:\n- Implementation plan, assignment breakdown, and verification checks inside the spec boundaries.",
    "requirements": [
      "Single valid project imports cleanly and reports a final success or failure summary matching specs/project-import/spec-v2.md.",
      "Failed imports roll back partial state cleanly and require explicit user action to retry.",
      "Bulk import, automatic retries, and live progress streaming are not introduced."
    ]
  },
  "reply_expectation": { "window": "long" }
}
```

## Adaptation and next step

Use concrete, observable items in `requirements[]`—Manager's `complete` reply
must cover each requirement by 1-based position with real evidence. If work is
`foundation` (changes baseline architecture, contracts, roles/permissions,
quality/security bar, or shared runtimes), state that in `Authority & mode` and
note that Manager must return a foundation change summary for owner approval
before merge.
