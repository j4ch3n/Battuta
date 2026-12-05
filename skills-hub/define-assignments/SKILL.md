---
name: define-assignments
description: Use when translating an authorized commission into bounded assignments for discovery, production, implementation or verification.
---

# Define assignments

## Objective

Turn approved scope into complete, verifiable assignments with safe integration
boundaries and prerequisites.

## Capabilities and boundaries

Read the approved ticket or commission and relevant evidence/code. Workers claim
whole assignments. This skill defines assignment content, not a new scheduler,
per-TODO ownership graph, or execution authority.

## Choose a worker type

Every assignment names the one worker type that may claim it. Identify the
outcome, the tools it actually needs, and the authority for any external action.
The type routes work; it does not grant permission to publish, interact, or
access an account or device.

| Mission | `worker_type` | What that worker does |
| --- | --- | --- |
| Build, fix, test or review code | `coder` | Delegates planning, implementation, testing and review runs in a project checkout, and can use a browser. |
| Investigate a question and report cited findings | `researcher` | Delegates source gathering, analysis and review runs, and writes the integrated findings. |
| Work on an authorized Android device | `influencer` | Controls the phone and accesses the web. Use it to browse apps, prepare content, or, only when explicitly authorized, post or reply. |

Choose the best candidate: code changes go to a coder even when they need some
research, and findings go to a researcher even when they need a small script.
Split work that needs two types into separate assignments with prerequisites and
handoff evidence. Specify the authorized device, accounts, permitted actions,
inputs, and expected evidence for phone work. If the needed worker type, device,
access, or authority is unavailable, surface the blocker rather than routing to
another type or expanding permission.

## Choose a difficulty

Set `difficulty` on every assignment; it is your advice on how demanding the work
is, and the worker decides which model to use. Omitting it means `easy`. Judge by how much uncertainty and judgment the work needs, not by
its topic or size. A stronger model costs more, so use the lowest level that can
finish the work reliably.

- `easy`: the path is known and the result is easy to check. Examples: bulk data
  curation, a simple single-module feature, a bug with a known cause, a
  reproducing test and a single-module fix.
- `medium`: the worker must investigate or decide before acting. Examples: a bug
  whose cause is not yet identified, multi-step research.
- `hard`: the work spans boundaries or fails in non-obvious ways. Examples:
  cross-module or schema changes, failures a medium attempt could not explain.
- `hail_mary`: a last resort after a `hard` attempt failed.

When a worker is blocked or unable, replan one level up with the blocker as
context; do not skip levels. Reviews of diffs, tests and results are
assignments too, and use the same reasoning.

## State the work type and review focus

Every assignment names one work type: plan, research, implement or review. The
worker runs it through its own tools and does not execute it directly. Write the
objective and acceptance so a separate reviewer can pass or fail each one.

A review assignment names exactly one focus and its pass condition. Other focuses
are separate assignments, and the author never reviews its own work.

| Focus | Question | Reviewer needs |
| --- | --- | --- |
| Spec compliance | Does it do what the brief and PRD asked, nothing missing or extra? | Brief, PRD, acceptance, diff |
| Correctness and quality | Is it correct, tested and maintainable? | Diff and tests |
| Verification | Does it run and pass the stated checks? | The checks to run and expected results |
| Risk and integration | Does the whole milestone fit the system and break nothing else? | Full milestone, neighbouring code |

Scale review to risk: verification alone for trivial work; spec compliance plus
correctness for normal work; add risk and integration for hard or cross-boundary
work. End each milestone with its reviews as assignments that depend on the work
they judge. Read the returned evidence yourself; do not repeat the review.

A spike is a bounded research or implement assignment to learn something. Label
it a throwaway spike in its goal. Its output stays labeled throwaway, and keeping
what it produced is a new request: a normal implement assignment, its reviews,
and the foundation or routine checkpoint that applies. Never merge spike code.
What a spike taught goes back to the decision that needed it.

An implement assignment for a bug reproduces it first: the brief asks for a
failing test that shows the reported behaviour, a confirmed root cause, then the
fix that makes the test pass. If the bug will not reproduce, the worker reports
what it tried and found instead of guessing a fix.

A failed review becomes a new implement assignment, one difficulty level up with
the findings as context, then a fresh review of the same focus. Do not reopen the
old assignment. Its brief carries the verify-before-implementing
instruction described in the `coordinate-workers` skill. After a few cycles
without progress, return it to the requester with a recommendation.

## How and why

Plan the next useful milestone from current evidence. When discovery is needed,
make it a bounded assignment first, then use its findings to shape later work.
A complete assignment is not a complete prediction of the whole project.

Determine the milestone's outcome, integration boundaries, acceptance
checks, and existing assignment prerequisites. Use todo to create each assignment
with its complete initial TODO batch atomically, not create-then-append initial
planning. Include explicit project, authority, inputs, expected deliverables,
verification, and decisions workers must raise.

Make the brief self-contained: specify what must change, what must not change,
and how success is checked. Include exact checkout and input document paths,
especially the relevant PRD/version, with enough context to interpret them. Resolve
consequential product gaps with the requester before handing affected execution
to a worker.
Do not require workers to discover project context or infer the requested outcome.

If any deliverable is an artifact (an HTML page, report, deck, website, or anything
to be published or shared), use the `impeccable` skill to translate the
commission's aesthetic direction, design language, and visitor mode into concrete visual-system
rules plus experience flow, information architecture, and key states in the brief.
The brief must name the `artifacts`, `frontend-design`, and `emil-design-eng`
skills and the artifact lifecycle steps: init with a vendor, author in the
returned draft, artifact-review, then verify local_url. For a non-PDF, non-web-page artifact, the default authority is artifact-host
serve/publish unless the owner opted out, and for served Markdown the brief also requires a rendered screenshot of the served artifact sent to the owner on Telegram as a standing review/visibility exception (not an attachment of the source, not an external share; no source file or URL unless explicitly asked); for a web page the brief must say it is staged as an unpublished draft, a screenshot of the staged draft goes to the owner on Telegram for review (not publish approval, not sharing the file or URL), and serving needs the owner's later explicit serve/publish instruction. The brief must say so. Creating a draft does not authorize Telegram
attachment, which needs an explicit owner request for that file, nor external sharing; a PDF is never served
on the artifact host and is delivered by Telegram file share. The brief must say which of local draft created,
artifact-host served/published, Telegram file shared/attached or externally shared is authorised. These artifact create/serve/screenshot/delivery rules do not apply to the Influencer worker, which never creates or delivers artifacts; route such work to another worker type. It must not ask for a standalone or
self-contained HTML file as the deliverable, and must not copy a file over a
generated index.html. Verification items must say: verify local_url; report the
public URL only when the artifact is served/published. For an unpublished staged
web-page draft, report local_url and the review-screenshot status instead.

Allow multiple open assignments, but sequence conflicting workspace changes through immutable dependencies. Workers claim whole assignments and execute their TODOs sequentially; do not plan per-TODO ownership or a TODO graph. Stay available for asynchronous results and evidence assessment. Return product scope and authority decisions to the requester; use explicit blocked-work recovery rather than routine execution-status edits.

For example, assign “add validated import retry with focused checks” with the
affected boundary and integration verification. Avoid “edit parser.ts” as a
standalone task. **Why:** outcome-based acceptance makes independent work
reviewable and dependencies prevent conflicting changes.
