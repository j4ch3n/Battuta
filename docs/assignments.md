# Shared assignment runtime

Supabase owns assignments, immutable prerequisites, and ordered TODOs. The
`assignments` Edge Function exposes strict MCP tools over stateless Streamable
HTTP. CoS defines the problem/authority; Manager publishes complete plans and
judges results; [persistent workers](workers.md) execute assignments.
Workers may also share [assignment remote files](assignment-remote-files.md),
including after closure, independently of local note editing.

## Storage and identity

All targeted calls require exact `project` and eight-lowercase-hex `assignment_id`.
IDs are real short primary keys, with collision retries, not truncated aliases.
The server validates name/key shape and matching ownership, not local project
registration. Unknown or mismatched project/ID returns `not_found`.

| Table                     | Fields and constraints                                                                                                                                                               |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `assignments`             | ID, explicit project, nonblank goal, constraints, status, optional notes_path/blocker, created_at/updated_at/closed_at, claimed_by/claimed_at/lease_expired_at, worker_type, sources |
| `todos`                   | Composite key assignment_id + positive immutable position, nonblank description, status, outcome summary, evidence text array, optional blocker, created_at/updated_at               |
| `assignment_dependencies` | Unique assignment_id + prerequisite_assignment_id; existing assignments only, no self-edge, immutable after creation                                                                 |

Multiple assignments may be open in one project. Creation atomically saves a
nonempty initial TODO batch and deduplicated prerequisite IDs; the new row reaches
workers through the change stream. Missing IDs reject the entire plan and return all missing IDs.
Prerequisites may cross projects; only `done` satisfies them. Cancelling a
prerequisite does not unlock its dependents. Existing-only, creation-time edges
avoid cycles without a mutable dependency graph API.

TODOs stay in ascending position. Appending atomically allocates consecutive
positions. There is no renumbering, deletion, per-TODO ownership, or TODO graph.
Complete JSON aggregates avoid PostgREST row-limit truncation; assignment lists
order by creation time then ID, descending.

## State and execution

Assignment states are `active`, `in_process`, `blocked`, `done`, `cancelled`.
TODO states are `todo`, `in_progress`, `blocked`, `done`, `cancelled`.
An `in_progress` TODO with `held_for` set is held: the worker is waiting for
Manager on purpose. A later completed or blocked report clears the marker; a
runtime or lease block leaves it.

An atomic claim locks a ready active assignment and returns the full plan with
an exact `claimed_at` version and server-computed `lease_expired_at` one lease
duration later (see [lease lifecycle](#lease-lifecycle)). `lease_expired` is true
only for an `in_process` assignment past that time (UTC);
blocked, done, and other states always report false. Exactly one contender wins. Readiness requires satisfied prerequisites,
no blocked/in-progress TODO, and at least one `todo` item.

`claimed_by` records the configured bot ID, such as `worker-1` or `worker-2`, from
the launcher's `AGENT_ID`, so the claiming bot can be traced. It is not a
generated UUID, Pi session ID, or credential. The existing exact `claimed_at` token remains the
execution fence; writes verify both identity and token. Historical null owners
remain null and may finish with their original exact token. Terminal/blocked rows
retain the owner; explicit reactivation clears it with the old claim.

`worker_type` names the one worker type that may claim the assignment: `coder`,
`researcher` or `influencer`. The column is required text with no default; the
`assignments` Edge Function accepts only those three values, so unknown types are
refused before anything is written. A claim from another type is refused with
`worker_type_mismatch` and claims nothing. Rows from before the column existed were
filled once: phone work (`mobile-control`) became `influencer`, everything else
`coder`. The type routes work; it is not authorization. Manager keeps appended work
within the assignment's type or publishes a replacement assignment.

`sources` lists the pages, documents and files the work relies on, in agent mail's
sources shape (see [agent mail](agent-mail.md#sources)), so Manager hands on what it
received and the worker reads it on claim instead of reproducing it. The schema is
`supabase/functions/_shared/sources.ts`, shared with agent mail; the Edge Function
validates entries, and an `assignment_file` path must name its `assignment_id`. The
column is a JSON array defaulting to `[]`; it is set only at creation.

Keep claim and item-version strings unchanged: JavaScript Date conversion loses
PostgreSQL microseconds.

### Lease lifecycle

The lease is a liveness heartbeat. Durations and mail text live in
`config/assignment-lifecycle.yaml`; `scripts/supabase/sync-lifecycle-settings.mjs`
validates the file, converts durations to whole seconds, and stores it in the
single-row `assignment_settings` table through `assignment_settings_apply`, which
also (re)schedules the cron job. Claims refuse with `not_configured` until settings
are synced.

- **Claim** sets `lease_expired_at = now() + lease.duration` and records the
  worker's `claim_conversation_id`. Only `in_process` rows carry a lease; leaving
  `in_process` clears it.
- **Heartbeat.** The worker calls `renew_assignment` every `heartbeat.interval`
  with its exact claim. Renewal changes only `lease_expired_at`; it refuses
  (`stale_claim`) once the claim was replaced or the lease already lapsed, and the
  worker then stops its run and drops the binding.
- **Dependents notice.** Any change of an assignment into `blocked` (a worker block, a reported block, or lease expiry) mails the Manager the `dependents_blocked_notice` in the blocked claim's conversation, listing the direct dependents still `active` or `blocked`. Done and cancelled dependents are skipped, no notice is sent when none remain, and a failed mail never undoes the block. Dependents are not blocked.
- **Lifecycle scan.** pg_cron job `assignment-lifecycle-scan` runs every
  `expiry.check_interval`. It first blocks each `in_process` row whose lease has
  passed, with the `expiry_blocker` text, and mails the Manager the
  `manager_expiry_notice` in the claim's conversation. It then mails each worker
  that has sent nothing and received nothing for `progress.report_after` a
  `progress_request` steer, skipped while the worker's question to the Manager is
  unanswered. Each row runs in its own subtransaction, so one failure never stops
  the others.
- **Cron mail content** must satisfy agent-mail's strict content schema: only
  `project`, `ticket`, `objective`, `body`, `requirements`, `result` and
  `related_messages`. The assignment ID and claim version go in the objective and
  body text, never as extra keys; a row with unknown keys would stop the Manager's
  mail reader.
- **Delegated runs.** `delegate.inactivity_timeout` (whole seconds; `5m` in the
  YAML), `delegate.max_runs` (`5`), `delegate.effort` (mapping each assignment
  difficulty `easy`, `medium`, `hard`, `hail_mary` to `low`, `medium`, `high` or
  `xhigh`), and `delegate.models` (mapping `coder` and `researcher` modes to
  `{ harness, model }` with harness `claude` or `agy`) are required. See
  [harness model settings](delegation.md#model-and-effort-resolution) and
  [concurrent and stalled runs](delegation.md#concurrent-and-stalled-runs).

Workers read the same settings with `get_lifecycle_settings`.

| MCP tool                              | Authority and effect                                                                                                                           |
| ------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| `create_assignment`                   | Manager publishes goal, complete initial_todos, worker_type, optional constraints, depends_on_assignment_ids and sources                       |
| `list_assignments` / `get_assignment` | Inspect global/project/status work or scoped detail, including dependency status/readiness                                                     |
| `append_todos` / `update_todo`        | Manager appends or edits/cancels unfinished active/blocked work; exact expected_updated_at required for updates                                |
| `close_assignment`                    | Cancel nonterminal work without rewriting TODO results                                                                                         |
| `reactivate_assignment`               | Explicitly return blocked work to active after resolving/cancelling blocked/in-progress TODOs and leaving executable TODOs; clear former claim |
| `claim_assignment`                    | Worker-code-owned whole-assignment claim with claimed_by, the worker's type and conversation_id; a confirmed claim also returns `earlierNotes` |
| `renew_assignment`                    | Code-owned heartbeat: extends the current claim's lease; refuses a replaced claim or a lapsed lease                                            |
| `get_lifecycle_settings`              | Read the synced lease, heartbeat, progress, ask and message settings                                                                           |
| `start_todo`                          | Code-owned current-claim operation; exact item token, first unfinished position, no parallel TODO                                              |
| `record_todo_result`                  | Code-owned completed/blocked/held report; blocker required unless completed; blocked blocks assignment and TODO, held sets `held_for`          |
| `block_assignment`                    | Code-owned claim-bound runtime blocker, also blocking a running TODO                                                                           |
| `finish_assignment`                   | Code-owned current-claim completion only for a nonempty all-done/cancelled TODO set                                                            |
| `prepare_notes` / `locate_notes`      | Return actionable caller-local note guidance; project/assignment ID only                                                                       |

Mutations serialize on the parent assignment row. Claims fence execution; TODO
writes also compare exact `expected_updated_at`. Terminal work cannot reopen.
Repeated confirmed same-claim completion/blocking and same-state cancellation
are idempotent where supported; this is not blanket write-retry permission.
Completed evidence survives cancellation and blocked-work recovery. Manager must
replace an assignment to change immutable dependencies and inspect downstream plans.

## Permissions, availability, and uncertainty

Assignment/TODO/dependency writes are RPC-only even for the service role. RLS is
enabled, helpers are private, and security-definer functions use qualified names
with an empty search path. The shared backend secret is trusted same-owner
authority, not per-worker authentication or a tenant boundary.

`assignments` is the change stream: it is published through Realtime Postgres
Changes with its old row, and only service-role subscribers can read it.
Anonymous/authenticated users receive no rows; TODOs and dependencies are not
published. TODO-only changes to active work touch the assignment row so they
reach the stream. Events are hints, not ownership or queues:

- Idle workers wake on an active or done row (new, reactivated, or unlocking work)
  and on startup or reconnect, then read the board. There is no polling timer.
- The worker holding an assignment stops when its row is cancelled: its
  delegated runs and agent turn stop, and it mails Manager a cancelled report.
  Any other move away from `in_process` releases the claim. A refused lease
  renewal remains the fence when an event is missed.
- Manager's `assignment-watch` extension turns a new claim (the claimant set
  where the old row had none) into a one-line
  `[Assignment system notice, for information only]` notice for Manager's next
  turn. It never starts a turn. The model sees notices before the message that
  started the turn, which is labelled `[Message from <sender>]`; the stored
  session keeps its order. A notice missed while Manager is offline is not
  replayed. Done, blocked and cancelled outcomes reach Manager as worker mail;
  lease expiry as lifecycle-scan mail.

Expected refusals carry human-readable model-facing text, structured recovery
data and `isError`. Unknown worker types never partially save an assignment. Unexpected
errors are sanitized. After uncertain writes, inspect exact authoritative state
before repeating; never infer ownership from a lost claim response. Database
mutations do not send mail: worker extension code persists outcomes first, then
attempts mandatory Manager mail once. A mail failure never rolls back execution.

## Local working material

Note tools return `ok`, a failure `reason` when applicable, and actionable
`nextStep` guidance including the caller-local absolute path when available.
They take the project and assignment ID. Notes require no editor service or
project registration; missing commission inputs still require a blocker.
The database reference remains relative to the projects root:

```text
<project>/work/<assignment-id>/note.md
```

The launcher computes the existing `~/.battuta/projects` root and supplies its
percent-encoded absolute path in the `X-Battuta-Projects-Root` MCP header through
the code-owned `BATTUTA_PROJECTS_ROOT_HEADER` environment value. This is transport
metadata, never a model-facing argument or a configurable project-root override.
Deno decodes once, validates an absolute traversal-free path, and resolves the
canonical assignment reference per request; no caller root is cached or stored.
Missing/invalid roots refuse note operations before database writes; other tools
remain available. The server does not inspect the caller's filesystem or expand
the server's home. Preparation is idempotent and takes no root tool argument.
`assignment.notes_path` is not a local write destination; note metadata uses the
relative reference.

After a confirmed claim, worker code ensures the local directories and `note.md`
exist once before handoff, or once when restoring a fresh session. It does not repeat
preparation for each TODO or note edit. Existing bytes are preserved;
symlinks, traversal, wrong object types, and permission failures stop execution.
Preparation does not create project registration, summaries, repositories or missing
inputs. Failure retains the claim and follows the blocker/Manager notification
flow; an uncertain blocker pauses for inspection. The workspace assumes a trusted
single writer, not concurrent directory replacement. The server itself does no file I/O.

After a confirmed claim, `claim_assignment` also looks up notes from earlier
assignments in the dependency chain (`assignment_earlier_notes`). One recursive
query visits each earlier assignment once, passing through skipped links, and keeps
those that are `done` and have notes. They are returned newest first, which is
nearest first, as `earlierNotes` entries of `assignment_id`, `goal` and a relative
`folder` (`<project>/work/<id>`). The lookup is best effort: on any failure, and when
there are no earlier notes, the field is omitted and the claim still succeeds. The worker
drops an invalid entry rather than failing the claim. The worker joins each folder to the projects
root and renders the text once at claim time: one line per entry with the goal, the
absolute `note.md` path and the folder, plus a missing-file marker when the note is
absent. It stores the text as `earlier_notes` in the binding, so it survives a session
restore, and every `assignment-todo` message carries it as `earlier_notes`.

Long drafts may live beside the note. No synchronization or remote file delivery
is provided: local scratch paths alone are not portable evidence. Put the complete
handoff in persisted TODO outcomes/evidence, or report an inaccessible required
deliverable as blocked rather than claiming that another host can read it.

Only `done`/`cancelled` freezes notes/drafts; active/in_process/blocked remain
editable. Freezing is a team convention, not filesystem enforcement. Terminal
notes cannot initialize a new path. No file locks, history, or undo are promised.

The project CLI uses explicit project names and filesystem-owned identity; see
[project configuration](project-context.md). Assignment identity and ownership
checks remain independent of conversation context.
Assignment completion is execution state, not Manager verification or owner acceptance.

## Verification boundaries

Database tests cover atomic plans, prerequisite gating, competing claims,
ordered execution, token conflicts, parent-lock races, late results, recovery,
large reads, collision retries, and note paths. pgTAP tests privileges; authenticated
Realtime and real MCP tests cover transport/privacy. Actual Pi integration uses
loopback provider stubs and test-owned records, including real local mail.
These checks do not establish live-model compliance or product acceptance.
