---
name: communicate-with-manager
description: Use when commissioning substantial work (UI design, new features, bug fixes, research reports, presentations/artifacts), clarifying a mandate, sending changed context, or requesting investigation, planning, execution, or reassessment through Agent Mail.
---

# Communicate with Manager

## Objective

Deliver a complete, schema-aligned commission, clarification, or context update
to `manager` that preserves every owner-confirmed product, design, audience, and
priority decision with explicit authority and verifiable acceptance criteria.

## Roles and boundaries

`manager` is the Agent Mail recipient for substantive investigation, breakdown,
planning, assignment-based execution coordination, progress evaluation, and
result judgment. This route does not change the invoking agent's execution or
delegation authority. CoS is the product-authority role that retains owner
communication and product decisions. These roles describe the route and
authority, not who may use this skill. A message does not grant tools, product
approval, or managed-document permissions.

**Manager cannot see the owner conversation.** Any UI choice, behavior rule,
repro detail, audience preference, or tradeoff weight agreed with the owner that
is omitted from the mail (or a referenced spec) is invisible to Manager and
Workers—causing either silent design drift or wasted clarification round-trips.

**Separate product "what" from execution "how":**
- **Always transmit ("what", "why", "for whom", "what weighs more"):** every
  concrete decision confirmed with the owner—UI layout, visual rules, states,
  copy, flows, edge cases, bug repro details, research evaluation criteria,
  audience, presentation form, priority weights, constraints, and exclusions.
- **Leave to Manager ("how"):** code structure, file-level changes, component
  decomposition, task/TODO breakdown, worker routing, and test strategy.

## Schema-aligned commission contract

Use `send_agent_message` or `reply_agent_message` (see the `agent-mail` skill)
and map the commission directly onto the defined content fields:

- **`project`** (required) and **`ticket`** (when one exists): resolve the exact
  registered project name rather than borrowing one from another conversation;
  ordinary conversation needs no project binding.
- **`objective`** (required, 1–2 sentences): state the ask, authorization/mode
  (assessment vs. authorized execution; `routine` vs. `foundation`), and
  intended user outcome. Do not fill `objective` with process instructions
  telling Manager how to manage workers.
- **`body`** (structured Markdown, up to 4,000 characters): organize substantive
  commissions into explicit sections, omitting only sections that genuinely do
  not apply:
  1. **Authority & mode:** assessment-only vs. execution-authorized, `routine`
     vs. `foundation` with reason, and any publish or external-action scope
     (e.g., `draft only` vs. `publish approved`). An artifact request means create
     it; a non-PDF, non-web-page artifact is served on the artifact host by default unless the owner opts out (a served Markdown artifact also gets a rendered screenshot sent to the owner on Telegram as a standing review exception, not the source file or URL); a new web page is staged as an unpublished draft with a review screenshot sent to the owner on Telegram (not publish approval, not sharing the file or URL) and served only on the owner's later explicit serve/publish instruction; and
     a non-PDF is attached on Telegram only on an explicit owner request. A PDF is never served on the
     artifact host; it is delivered by Telegram file share. Name the state exactly: local draft created,
     artifact-host served/published, Telegram file shared/attached, externally shared.
  2. **Audience, presentation & weights:** who will read or use the result, how
     it should be presented (format, tone, density), and what weighs more when
     tradeoffs arise.
  3. **Decided (fixed):** every concrete product, UI, behavioral, content, or
     repro detail confirmed by the owner—using the owner's wording for stressed
     details rather than paraphrasing them into generalities.
  4. **Constraints & exclusions:** what must not change, deferred scope,
     evidence boundaries, and task-relevant references (saved specs, file paths,
     URLs, screenshots, or authorized memory facts with attribution,
     uncertainty, and freshness). Never forward the whole owner profile or
     recall packet, and never treat remembered facts as execution authority.
  5. **Proposed (negotiable):** any defaults CoS filled in or soft owner
     preferences, clearly labeled with their reason.
  6. **Open for Manager:** what Manager is free to decide vs. what must return
     to CoS.
- **4,000-character overflow rule:** never compress away settled details just to
  fit `body`. When agreed design, UI, or multi-part requirements exceed a clean
  inline `body` (or need versioned durability for Workers), persist the complete
  document first using the `project-management` skill (`init_spec` /
  `update_spec`), then put the executive summary, critical boundaries,
  authority, and exact saved spec name/version/path in `body`.
- **`requirements`** (concrete observable list, requires non-null
  `reply_expectation`): put one verifiable product, UI, bug-fix, research, or
  deliverable check per item. Manager cannot mark a commission `complete`
  without passing and evidencing every requirement by position—never waste this
  field on vague boilerplate like *"Verify against acceptance criteria."*
- **`related_messages`**, **`reply_expectation`**, and **`delivery`**: link
  prior exchanges in the same thread; size `reply_expectation` (`short` /
  `medium` / `long`, or `null` for pure info without `requirements`) to the
  depth of Manager's response, not as an implementation ETA; reserve
  `delivery: "steer"` for urgent in-flight scope or pause corrections.

## Task-type breakdown

Read the full checklists and cross-cutting audience/weight rubric in the
[task brief guide](references/task-brief-guide.md) before drafting a substantive
commission. At minimum, ensure every task type covers its core specifics:

| Task type | Must be explicit in `body` | Put in `requirements[]` |
| --- | --- | --- |
| **UI / visual design** | Target screen, layout/hierarchy, visual rules & dislikes, every decided state (default/empty/loading/error), interactions, exact copy/labels, viewport, untouched areas | Rendered regions, visual rules honored, each decided state and interaction works, exclusions untouched |
| **New feature / function** | User problem & flow, concrete rules/inputs/outputs/roles, decided edge cases, exclusions, `routine` vs. `foundation`, compatibility constraints | Observable user/system behaviors, edge-case outcomes, boundary/exclusion checks |
| **Bug fix / regression** | Observed vs. expected behavior, repro steps, inputs/environment/account, error text/screenshots, start time/recent changes, assessment-first vs. fix-authorized, non-regression scope | Root cause evidenced (when unknown), repro now matches expected behavior, adjacent flows unregressed |
| **Research report / comparison** | Decision to inform, exact questions & candidates, **evaluation criteria & priority weights**, evidence boundary & freshness, **audience & deliverable format** | Each question answered, options compared against weighted criteria, recommendation with tradeoffs, sources & limitations |
| **Presentation / artifact / website** | **Audience type** & familiarity, **presentation format/tone/density**, **aesthetic direction & feel** (visitor mode `Persuade`/`Operate`/`Read`/`Experience`, design language/muse, visual dislikes—use `design-principles` and `impeccable` to shape it), **what weighs more** (priority hierarchy), core thesis/sections/exclusions, **publish authority** (`draft only` vs. `publish approved`) | Format & audience fit, aesthetic direction & dislikes honored, core takeaways/sections covered, priority weights honored, publish boundary respected, verified preview/URL check returned |
| **Docs / device work** | File path, questions, and key pages (documents); permitted actions, accounts, explicit post/reply/message authority, and evidence needed (device) | Source-backed answers or permitted actions evidenced within authority |

## Workflow

1. Identify the task type(s), confirmed project, authorization/mode, and any
   audience or priority-weight expectations agreed with the owner. Answer quick
   factual checks directly; delegate deeper research, analysis, planning, and
   execution to Manager.
2. Gather every settled detail from the owner conversation using the
   [task brief guide](references/task-brief-guide.md). If extensive agreed
   detail exceeds a clean inline `body`, persist it first via the
   `project-management` skill and capture the exact saved spec reference.
   Disclose unavailable essential context; correct delivered facts by citing the
   earlier Agent Mail message.
3. Choose an outbound example from the
   [template index](references/templates/index.md). Send or reply through Agent
   Mail to `manager`, mapping settled specifics into `body` and verifiable
   checks into `requirements`.
4. Let `manager` own the hard work. Handle consequential clarification and
   product decisions without repeating its investigation. Evaluate the returned
   evidence against each requirement, distinguish verified work from product
   acceptance, and communicate the outcome to the owner. Use the
   `project-management` skill for product decisions and persistence.

## Why and examples

A specific, schema-aligned commission prevents duplicate investigation,
accidental product commitments, and silent UI/product drift while keeping
execution planning with Manager.

- **Good (UI commission):** `objective` states authorized routine delivery and
  user goal; `body` lists the exact 3-row card layout, neutral-chrome visual
  rule, zero-error empty state, copy-ID click interaction, excluded features,
  negotiable truncation default, and open engineering choices; `requirements[]`
  lists four observable UI checks Manager must verify with evidence.
- **Bad (vague summary):** `objective`: *"Redesign the import card per user
  discussion"*; `body`: *"Make the import card cleaner and show errors better."*;
  `requirements`: `["Implement the new card design.", "Verify against acceptance
  criteria."]`. **Why it fails:** Manager cannot see the owner chat, so every
  decided layout, color, empty-state, and interaction detail is lost and
  `requirements[]` enforces nothing concrete.
- **Bad (premature execution):** sending *"implement it"* when only feasibility
  was discussed or execution authorization is absent. **Why it fails:**
  investigation, execution authorization, and acceptance are different states;
  request assessment or obtain the missing mandate first.

Budget means useful scope boundaries and accepted tradeoffs, not mandatory
money/hour estimates.
