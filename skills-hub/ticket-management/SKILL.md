---
name: ticket-management
description: Use when creating, rewriting or organising a Linear ticket, moving its status as delivery progresses, linking or titling its PRs, or using the Linear tools.
---

# Ticket management

## Objective and boundaries

A ticket is the shared record of one outcome: what should change, why, how
anyone will know it changed, and where that work stands right now. Keep each
ticket understandable, correctly placed, and truthful about its status.

This skill owns the ticket as a record: its wording, its place among other
work, its status and its linked PRs. The `project-management` skill decides
what kind of work it is and which delivery path it follows; the
`coordinate-workers` skill gets the work done. A saved ticket is not product
approval, execution authorization or delivery acceptance. Follow the authority
and communication rules in AGENTS.md.

## Inspect existing work

Read the relevant project and cited issues before drafting. Search for
overlapping or completed work; update the ticket that already owns an outcome
rather than creating a duplicate. Establish the intended user, desired change,
scope and material constraints from the request and current evidence. Ask only
about gaps that change the outcome or its organisation, not routine fields.

## Write the ticket

A good ticket is small enough to finish, clear enough to verify, and written for
the person who picks it up without the conversation that produced it. Use the
smallest structure that does that; add headings only when they help.

- **Title:** name the change and its outcome, not a topic.
  - Bad: “Export improvements.”
  - Good: “Let owners export the filtered transaction list.”
  - Why: the second names a bounded capability instead of an open-ended theme.
- **Opening:** state the need, its impact and the requested change without
  sending the reader to another document.
  - Bad: “We investigated several logs and discussed possible retry strategies. See the thread.”
  - Good: “A failed export loses the owner's selected filters. Preserve those filters so they can retry without rebuilding the selection.”
  - Why: the problem and the intended correction are visible at once.
- **Acceptance:** describe observable outcomes a reviewer can pass or fail. Use
  an “Acceptance criteria” section when it helps; Given/When/Then and user
  stories are optional.
  - Bad: “Exports are reliable and well tested.”
  - Good: “After a failed export, retry uses the same filters and date range.”
  - Why: it says what behaviour to check without inventing a test result.
- **Evidence and uncertainty:** separate what was observed from an unconfirmed
  cause.
  - Bad: “The worker leaks memory and crashes.”
  - Good: “The export stopped before producing a file. The cause is unconfirmed; investigate the worker failure and report the finding.”
  - Why: the observation survives without presenting a guess as fact.

The examples are illustrative fragments, not facts to copy. Shape the content to
the work type that `project-management` selected:

| Work type | The ticket must carry |
| --- | --- |
| Epic | The shared outcome and success measure, a link to the PRD version, and sub-issues for each independently acceptable part |
| Feature | Who gains what capability, its boundaries, acceptance, and a link to or summary of the short plan |
| Bug | Observed versus expected behaviour, reproduction steps, affected conditions and severity. No proposed fix until the bug is reproduced. |
| Chore | The change and how to confirm nothing else changed |
| Spike | The question to answer, the time budget, and the decision that waits on the answer |

An ordinary ticket fits in 150–250 words with 3–5 acceptance checks; these are
guides, not limits. Keep essential uncertainty, safety and privacy restrictions
in the description. Link investigation, logs and plans instead of copying their
history; put detail meant only for agents in a collapsible “Agent notes” section
at the end. Leave routine implementation choices to engineering unless a
technical constraint is established and consequential. Add exclusions,
dependencies or open questions only when they change the work. Never invent
approval, cause or successful verification.

## Organise the work

Place the ticket in its project and record relationships natively; a link in the
description is context, not a relationship.

| Relationship | Use when | Avoid |
| --- | --- | --- |
| Parent/sub-issue | The child delivers a bounded part of the parent's outcome. | Making every contextual reference a parent. |
| Related | Separate work has a meaningful connection but neither is a prerequisite. | Treating shared subject matter as a dependency. |
| Blocking/blocked by | One outcome genuinely cannot proceed without another. State which depends on which. | Inferring a blocker from mention order or preferred sequencing. |
| Duplicate | An existing ticket already owns the same underlying work. | Treating similar symptoms as proof of the same cause or scope. |

**Bad:** “See the export redesign ticket; blocked by it.”
**Good:** Relate an independently deliverable export fix to the redesign; make
the redesign a blocker only if the fix needs its outcome.
**Why:** connection is not dependency.

Split work when the parts can be accepted independently, and keep the shared
objective on a parent. Slice by outcome, not by layer: do not split a small task
into front-end, back-end and test chores. Ask when a relationship is materially
ambiguous; do not link every mentioned issue.

Apply a work-type label only when the team already has one; do not create labels
or workflows. Preserve existing metadata and unrelated relationships during
rewrites. Set labels, assignee, priority, dates or cycle membership only when the
request or established authority supports it. Do not replace a parent casually,
create duplicate links on repeated updates, or bulk-change historical tickets
without approval.

## Ticket lifecycle

Keep each ticket's status truthful as delivery progresses, in both foundation and
routine work. Status reports where the outcome stands, not activity: assignment
state belongs to the runtime, and a worker report is evidence, not a transition.
Manager makes the routine transitions below itself, silently, without asking
permission, as part of its own work.

| Observed event | Ticket action |
| --- | --- |
| Work authorized but not started | Keep the planned or ready state. Creating an assignment does not prove work started. |
| Implementation actually starts | Move to the team's active-work state. |
| A PR opens, including a Draft PR opened for review | Attach the PR URL and move to the team's review state. An open PR is not done. |
| Review requests changes or verification fails | Reflect the ongoing correction or the actual blocker; never imply ready to merge or complete. |
| Foundation change awaits owner approval | Keep the ticket non-complete and make the pending approval visible through a status or a short comment. |
| A PR merges | Check the whole ticket's scope and acceptance. Move to the completed state only when required work, reviews, verification, integration and any applicable approval are satisfied. |
| A PR closes unmerged, work blocks, or work resumes | Reconcile status with the remaining work. A closed PR neither completes nor cancels its ticket. |

- Read the team's statuses first and use its actual names and completion policy;
  never hard-code names or add a workflow. The owner's defaults are In Progress,
  In Review and Done when the team has them. With no review or blocked state, use
  the closest truthful state and record the checkpoint in a comment.
- Done means accepted, not merged. One ticket can span several assignments or
  PRs; one merged PR does not complete it while required scope remains. A ticket
  that needs release or product acceptance stays open until that holds; routine
  tickets do not wait for an owner gate that does not apply.
- PR titles start with the ticket ID and `: `, as `<LINEAR-ID>: <summary>`.
- When GitHub or Linear automation already made the correct transition, verify
  it instead of repeating it. A premature automated close, such as a foundation
  ticket closed before owner approval, is a discrepancy to reverse or annotate and
  report to CoS, not proof of delivery.
- Do not report routine transitions to CoS. Report only discrepancies, failed or
  uncertain updates, unresolved tracker mismatches, and foundation approval
  gating.

## Linear tools

Use the Linear tools through codemode: discover with
`await searchTools('linear', { namespace: 'mcp__linear' })` and
`await describeTool('mcp__linear__<name>')`; call
`await tools.mcp__linear__<name>(args)` and parse with
`JSON.parse(res.content[0].text)`.

- `list_issue_statuses`: the team's states.
- `list_issues({ project, query })`: search for duplicates and related work.
- `get_issue({ id })`: status, description and attachments.
- `save_issue({ id, ... })`: create (omit `id`) or update. Change status with
  `state`; attach PR URLs through append-only `links: [{ url, title }]`. Do not
  use `create_attachment` for PR URLs.
- `save_comment({ issueId, body })`: an optional checkpoint note.

## Save and verify

Make the narrowest authorized change and apply an existing mandate without asking
again for the same approval; keep proposed drafts distinct from saved work. Read
back the saved description, parent, relationships, status and any changed
metadata before reporting success. If a save times out or its result is
uncertain, inspect current state before retrying; never blindly create another
ticket or repeat an additive update. Report failed or unverified changes
separately from confirmed ones, with the issue identifier or link.

## Final checklist

- Do the title and opening explain the outcome and impact without a research diary?
- Does the content fit the work type, with observable acceptance and honest evidence?
- Have overlap, project placement and relationship direction been checked?
- Does the update preserve unrelated metadata and relationships?
- Does the status match the evidence, and does every PR carry the ticket ID and link?
