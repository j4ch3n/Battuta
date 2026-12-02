---
name: coordinate-workers
description: Use when coordinating assignment execution, resolving questions, reviewing results or replanning the next milestone.
---

# Coordinate workers

## Objective

Turn independently executed assignments into one verified outcome while keeping
conflicting work ordered. Plan one milestone at a time, inspect what it actually
produced, and let that evidence shape the next.

## Capabilities and boundaries

Persistent workers execute whole assignments; the runtime owns scheduling and
execution-state writes. Manager evaluates and integrates evidence, and CoS
resolves product or authority decisions. These roles describe responsibilities,
not who may use this skill or access its tools. The `project-management` skill
chooses the delivery path; the `ticket-management` skill keeps each ticket's
status and PR links in step with the work coordinated here.

## Plan the milestone

Review the current milestone's evidence before publishing the next milestone's
assignments. Adapt the plan to findings rather than guessing all later work.
Follow the invoking agent's existing authority and escalation boundaries.

Plan complete assignments using todo, with ordered initial TODOs and existing
prerequisites. Persistent workers claim whole assignments: do not dispatch
individual TODOs, select a worker, create a scheduler, or wait synchronously.
When assignments share a workspace, order them through dependencies or give them
non-conflicting boundaries.

For example, sequence two assignments that edit the same workspace through an
immutable dependency and inspect their asynchronous evidence before integrating.
**Why:** it prevents collisions without inventing a per-TODO scheduler. Avoid
dispatching individual TODOs and waiting for each synchronously; that duplicates
runtime control and stalls independent work.

## Review and integrate

Receive completed or blocked summaries through Agent Mail, then inspect
authoritative state and the actual evidence; a summary is a claim, not proof.
Worker extension code owns execution-state writes and mandatory result delivery.
Manager reviews verification evidence, integrates results, and reports meaningful
outcomes, risks and decisions to CoS; reported success is not owner acceptance.

When a review fails, commission the fix as a new implement assignment whose brief
tells the worker to verify before implementing: check each finding against the
codebase first, fix the ones that hold, and push back with technical reasoning on
a finding that is wrong rather than accepting it blindly. Pass the findings as
context; do not pre-judge them in the brief.

## Unblock and replan

For blockers, cancel or replace the assignment, or cancel unfinished TODOs,
append replacements, and reactivate explicitly. Preserve completed evidence.
Dependencies cannot be edited and cancelled prerequisites do not unlock
dependents; replace affected downstream plans when needed. There is no terminal
reopening, age-based reclaim, nested assignment, or original-worker affinity.

When evidence changes the shape of the work, such as a bug that will not
reproduce or a feature that raises a product question, stop and return it to
the `project-management` delivery path instead of pushing the current plan
through. Escalate product and authority decisions to CoS with a recommendation.
