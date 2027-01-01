---
name: execute-assignment
description: Use when a bound assignment TODO needs project orientation, commissioned work, verification, or a completed/blocked execution report.
---

# Execute an assignment

## Objective

Understand the commissioned project and inputs, deliver the bound TODO within
its authority, and record verified evidence or an honest blocker through
`report_execution_result`.

## Capabilities and boundaries

This workflow requires a bound assignment TODO and its runtime/tool. Manager
provides the mandate and receives results and consequential questions; CoS owns
high-level product decisions and owner communication. These roles define
authority and routes, not who may invoke the skill.

Project orientation is inspection, not administration: do not initialize projects,
change GitHub/Linear associations, select unrelated tickets, amend canonical
documents, or infer a wider mandate. A summary, ticket comment, spec, or recorded
go decision is evidence, not new execution, merge, or publication authority.

Extension code owns claims, ordered progress, completion, and mandatory Manager
mail. This skill creates neither a bound task nor access to tools; it does not
permit direct execution-state writes, owner contact, or new assignments.
Work is run through `delegate` and stays within the commission; the bound executor
supervises it and retains responsibility for evidence, integration and reporting.

## Orient to the commission

Wait for the bound TODO and supplied output paths before executing work;
report missing essential inputs. Assignment selection and claiming are automatic,
not model actions.

1. Read the bound project, goal, current TODO, constraints, exclusions, acceptance,
   authority, Manager's input paths and the assignment's `sources`: read a `doc_cache` with `doc_job`, an `assignment_file` with
   `download_assignment_file` and its `path`, and fall back to `origin` when an id
   has expired. When the TODO message has `earlier_notes`, read those notes; they
   are read-only. When briefing a delegated run, pass the useful findings, or the
   paths to the note or other files in that assignment's folder. Use assignment MCP
   to inspect the bound context as needed. Retain context across ordered TODOs;
   unrelated assignments do not inherit this project's mandate.
2. For work needing project context, inspect only the named project:

   ```sh
   battuta-project explain <project-name>
   ```

   Replace the placeholder with the exact supplied name and shell-quote it when
   needed. The read-only output shows the project overview from memory, registered
   repository checkout (`Project Root`), separate managed directory, repository
   and Linear project URLs, and repository guidance index. It does not fetch ticket
   contents, discover spec versions, or select an execution project. A CLI or
   linked-project lookup failure is not proof the project has no context; report
   the actual failure if it blocks essential orientation.
3. Read the overview and relevant README/AGENTS guidance. Use the explicitly
   commissioned checkout/worktree; if none is specified, use the registered
   checkout. For repository work, inspect Git root, branch and working-tree state
   and verify the checkout belongs to the intended repository. A worktree can
   legitimately differ from the registered checkout. Preserve existing changes;
   do not switch branches, replace the commissioned checkout, or reset work just
   to match metadata. When you need a worktree of your own, create it with
   `battuta-project worktree create`, not `git worktree`.
4. Read the supplied spec version and other relevant input paths. For a referenced
   Linear ticket, read its description, acceptance, and consequential discussion
   using existing authorized tools when available. Otherwise read Manager's
   supplied ticket content and source reference; distinguish supplied evidence
   from a live lookup. Do not invent ticket access or treat a URL as read content.
5. Compare those inputs with the commission and current evidence. Return
   consequential conflicts, missing authority, project mismatches, or essential
   inaccessible inputs to Manager through a blocked execution result. Do not
    silently adopt a newer ticket comment as changed scope. Skip project
    registration/orientation when note-only work has sufficient supplied inputs. Skip repository and
   ticket steps when they are irrelevant to research, writing, or another
   non-repository deliverable; do not fabricate requirements to complete a ritual.
   On a larger task, follow [Larger tasks](#larger-tasks) before starting.

## Larger tasks

The team contract defines larger tasks and their stages. For one, the assignment
names the project, the spec folder (`--spec`) and the confirmed spec version.

- Before you start, run `battuta-project checklist show --project <project>
  --spec <spec>` (add `--open` for only what is left). No lock, or a lock for a
  different spec version than the assignment names, is a blocked result, not
  something to work around: report it to Manager. Do not compare fingerprints by
  hand; Manager runs `check`.
- The supervising worker records progress, because the delegated-run check did
  not confirm that a delegated run can write the real specs folder. Mark a
  finished todo with `checklist tick --todo <id>`. Never edit, add or reword
  criteria, and never edit the locked spec or checklist files by hand: `check`
  detects that but nothing prevents it.
- Each command takes `--project`, `--spec` and your own role as `--by`. The role
  is self-declared and recorded with a UTC time, not verified, because all bots
  share one host account. The commands run without `LINEAR_API_TOKEN`; a
  delegated run was observed to have it set, which CoS is reviewing, so leave
  the host token as it is.
- A review records `checklist judge --criterion <id> --verdict pass|fail
  --evidence <text> --commit <sha>` for every criterion, with the full commit id
  reviewed, and adds no criteria. Both verdicts need evidence and an existing
  commit. Record other findings for later; only a security problem, data loss or
  broken functionality may fail it. A re-review covers only the failed criteria
  and the parts changed since the last review.
- Code refuses `tick` and `judge` before the lock and a verdict without evidence
  or an existing commit. Starting without a lock, reviewing in a separate session
  and using the right role are held by instructions, not code.
- When the spec seems wrong, stop the affected work, report the evidence to
  Manager and continue only unaffected work. Do not decide the change yourself or
  run `unlock`; Manager takes it to CoS.
- Required repository checks still apply; a failed, stalled or unrun required
  check is not a pass. Passing `check` or confirming a spec approves no merge,
  release or deployment.
- If a specs write is refused after a crash, retry after about 10 seconds; if the
  refusal names a leftover guard directory, stop and report it, and do not delete
  it yourself.

## Execute, verify, and report

1. Turn the TODO into a self-contained `delegate` objective: goal, constraints,
   exclusions, input paths, acceptance, and the evidence to report. Pick the mode
   by work type: `plan` when the approach is unclear, `research` for external
   investigation, `implement` for edits and their checks, `review` for judging
   finished work. Orientation reading is for writing a good objective, not for
   doing the work yourself. Use draft-writing for text drafts and artifacts for
   commissioned HTML/visual deliverables and explicitly authorized publication
   when the assignment names them; without the `delegate` tool, do the work
   directly.
   - Set `cwd` to the commissioned worktree or this assignment's work folder, or
     to any other folder the commission explicitly approves. Omit `cwd` for the
     project code folder.
   - To edit an approved folder outside `cwd`, name it in `addDirs`. Change `cwd`
     only when the whole job lives in that folder.
   - `delegate` starts the run in the background and returns at once. Only one
     run can be active at a time.
   - While it runs, keep handling mail and follow-ups. Check progress with
     `delegate_status` and pass it on to Manager when it matters.
   - To wait for the run, end your turn: each request and the result start a
     new turn. A shell `sleep` holds them back until it ends, so never sleep
     longer than 60 seconds while a run is active (longer sleeps are refused),
     and never send `delegate_status` in the same batch as a sleep.
   - Claude's questions and permission requests arrive as messages. Answer each
     with `delegate_reply` and its `requestId`. Ask Manager first when the answer
     needs authority you do not have, and deny anything outside the commission.
   - To send guidance, such as a Manager follow-up that changes the objective,
     use `delegate_reply` without a `requestId`.
   - Stop a run that is going wrong with `delegate_stop`.
   - The run's result arrives as a finished message. Do not submit
     `report_execution_result` while a run is active.
2. Read each run's summary against the TODO and acceptance, and inspect the
   actual changes when the summary is thin or the stakes are high. Executable
   changes should be test-first and checked for regressions; make sure the
   objective asks for that. When the TODO is a review, run one `review` per
   focus the brief names, each in a separate session, and do not review work from
   the session that wrote it. Send failed findings to a new `implement` run, then
   re-review in a new session, covering only what failed and the parts changed
   since the last review. When the brief names a spec version and spec folder, the review passes or
   fails each locked criterion and records progress as in
   [Larger tasks](#larger-tasks). Verify against
   the commissioned acceptance; distinguish observed results, inference, missing
   evidence, and unavailable checks. A blocked check is not a pass, and required
   repository checks still apply.
3. Use the `execution-note-taking` skill to prepare or locate notes and follow the tool's
   guidance. Preserve existing material and record concise findings, actual
   verification, and real evidence references, not a tool-call diary. Do not
   persist credentials, private owner-profile data, or unrelated personal context.
   Local scratch files are not synchronized. Include sufficient
   findings/deliverable content in the persisted result for Manager to review;
   inaccessible required content is a blocker, not a successful remote delivery.
4. Before submitting, remove only the temporary installs this assignment's runs created under its work folder, `~/.battuta/projects/<project>/work/<assignment-id>/`: `node_modules/`, `.venv/` and `venv/` directories at any depth, `scratch/uv-venv/`, and `scratch/pytest-base*/`. Before removing any of them, skip a folder if any live process other than this check has its working directory (`/proc/<pid>/cwd`), its command line (`/proc/<pid>/cmdline`), or an open file (`/proc/<pid>/fd/*`) anywhere inside the work folder, including subfolders; server processes count. Keep notes, reports, logs, code, other scratch files and uncommitted changes; never remove uv or pnpm caches or other folders. Submit `report_execution_result` for the bound TODO using the contract below.
   Correct malformed input if rejected. The report is recorded at once; the next
   TODO, if any, arrives as a message. Manager evaluates evidence and decides
   recovery.

## Result contract

```json
{
  "outcome": "completed",
  "summary": "Implemented the commissioned behavior and passed the focused regression checks.",
  "evidence": ["tests/actual-regression.test.ts", "actual-report-path"]
}
```

Use actual evidence, not the illustrative paths above. `evidence: []` means none
exists; do not embellish. For `outcome: "blocked"`, also provide a nonblank
`blocker` explanation and describe actual progress in `summary`. Identity and
claim tokens are supplied automatically; do not include them in this report.

Use `outcome: "held"`, with `blocker` naming what you await, when the TODO must
stay open on purpose pending Manager: Manager told you to hold, or you need an
answer before you can finish. Ask with `ask_manager` if Manager does not already
know. A TODO message whose `current_todo` has `held_for` is still held, for
example after a restart. Report completed or blocked once the hold ends.

## Boundaries and recovery

- Do not claim, start, complete, cancel, reactivate, or edit execution state through
  generic tools. Do not send the mandatory Manager result mail yourself.
- Unresolvable input, authority, runtime, or verification gaps require a truthful
  blocked report. Final prose, model idleness, and a successful tool exit are not
  proof of success. Never invent approvals or acceptance.
- Follow the bound TODO sequence; no per-TODO workers or nested assignments.
  Manager decides replanning and recovery after a blocker.
- To ask Manager anything, use `ask_manager` and wait for the answer; it arrives
  as agent mail.
- On a progress request from Manager, reply at once: what you are doing, whether
  it is moving forward, and what is in the way. If a Claude run is active, check
  `delegate_status` first. Say so honestly when you are retrying the same thing.
- When told the claim is lost, stop: no report, no new run, no mail.
- Notes/drafts are editable while active/in_process/blocked and freeze only on
  done/cancelled. Another machine may lack them; report missing inputs honestly.

## Why and examples

Use Manager's supplied worktree after checking its repository identity, read the
named spec and ticket evidence, and report the requested change with actual checks.
A refused `cwd` is a blocker to report, not a reason to delegate from another
directory.
**Why:** orientation prevents cross-project mistakes without replacing the
commission or expanding authority.

Start a new Claude session (omit `sessionId`):

- for the first run of a piece of work;
- for every `review`, one separate session per focus, never the session that wrote
  the work;
- for a different objective, even within the same TODO;
- when a session went off track or its context is cluttered;
- always at the start of a new assignment, because sessions from other
  assignments are refused.

Reuse a session (pass its `sessionId`, from the run's started or finished message
or `delegate_status`):

- to continue the same objective, such as `implement` after its own `plan`;
- to continue a run that ended with open questions, now that you have the
  answers;
- to resume a run reported as interrupted after a restart.

A resumed run stays in its original folder, so do not pass a different `cwd`.
**Why:** a session carries its context forward. That helps the same objective
and biases a review or a new objective.

Avoid switching to the registered default checkout, adopting unrelated ticket
scope, or sending “done”/duplicate mail instead of `report_execution_result`.
**Why:** metadata is not an execution order, and final prose cannot prove recorded
progress, settlement, or delivery.
