---
name: herald
description: Use when creating or scheduling Herald jobs, including recurring checks, registering or repairing Herald drills, or supervising drill runs. For routine status and pause operations on existing jobs, use herald-ops.
---

# Herald

Herald is the host scheduler and drill runner. Use these tools to build the jobs and drills it runs, schedule recurring checks, and repair drills that fail.

## Start here

1. Call **`herald_hello`** once per Herald task for a briefing of jobs, drills and running runs.
2. Reuse an existing ready drill or job whenever one fits. Author a new drill only when none covers the need.
3. Inspect before changing: **`herald_get_drill`** for params, validation errors and raw paths; **`herald_get_job`** for a job's params, delivery and catch-up settings.

## Scheduling jobs

- `herald_create_job`: `name`, `target_role` (`cos` or `manager`), `drill_id` (must be `ready`), `schedule`, optional `params`, `project`, `delivery`, `timeout_seconds` (5–900), `catchup_policy` (`none` or `latest`), `idempotency_key`, `enabled`.
- Schedules: `{"type": "cron", "expr": ..., "timezone": ...}`, `{"type": "interval", "seconds": N, "max_runs": ...}`, or `{"type": "once", "run_at": "<ISO-8601>"}` / `{"type": "once", "delay_seconds": N}`.
- Pass `idempotency_key` for anything that may be retried or upserted.
- A `prompt` drill job chooses message or command per job with the reserved param `herald_completion`: `{"kind": "message", "message": "..."}` (the message is required and replaces the rendered prompt), or `{"kind": "command", "objective": "...", "context": ...}` (`context` is text or a JSON object, sent as compact JSON; keep it small). Leave it out for a plain prompt message. Use `command` only to hand the recipient an objective; it is not an approval.
- Recurring checks, such as a GitHub build status, are a cron or interval job on a prompt or script drill.
- `herald_update_job` changes schedule, params, delivery and other settings, and can pause, skip or snooze.
- `herald_cancel_job` cancels a job. System-owned jobs (`battuta-memory-dream`, `battuta-cos-stance-weekly`, `battuta-spark-*`) cannot be cancelled or edited; they can be paused, resumed, skipped or snoozed.

## Drill lifecycle

- **Simple `prompt` drills:** edit with `herald_drill_init` and `herald_drill_update`.
- **New or non-trivial `script` drills:** write the code first using the `herald-drill-authoring` skill, then register it here.
- **Short one-shot `script` drills** may be written directly and registered the same way; review their code like any other drill.
- **Publishing:** drills are implemented and installed directly on the host, not through a pull request, and are not published by default. A Herald-only PR is used only for a backbone feature a drill needs, and it contains nothing drill-specific. Owner decision, 13 Dec 2026; see `herald-drill-authoring`.

Activate any new or updated drill in this order:

1. `herald_drill_init` / `herald_drill_update`, or skip if the code is already on disk or in a zip.
2. `herald_drill_prepare` (or `herald_drill_sync` for a zip or disk rescan): validate the manifest, templates and `invoke`, sync `uv`, register as `ready`.
3. `herald_drill_test`: run on a synthetic job with `dry_run: true` by default. No mail is sent and cursors do not move.
4. `herald_create_job` or `herald_update_job`: schedule only once prepare and test succeed.

Remove an obsolete drill with `herald_drill_remove`. It refuses while active jobs reference it unless `force: true`.

## Repairing a drill

When a drill fails, from a failed run, an escalation or a failure notice:

1. Read the run with `herald_get_run` (status, `log_tail`) and the drill with `herald_get_drill` (validation errors).
2. For a small prompt or wording fix, update it with `herald_drill_update`, then prepare and test.
3. For a code fix, write the change using the `herald-drill-authoring` skill with the failing run's evidence. Re-register with `herald_drill_prepare` and `herald_drill_test` when the code lands.
4. Pause the job with `herald_update_job` (`enabled: false`) while the repair is open, so a broken drill does not keep failing. Resume it after the test passes.

## Process supervision

- `herald_list_runs`: inspect recent runs by `job_id`, `status` (`running`, `succeeded`, `failed`, `timed_out`, `killed`, `interrupted`, `skipped_locked`), and `limit`.
- `herald_get_run`: `elapsed_seconds` and `log_tail` for a `run_id`.
- `herald_kill_run`: terminate an active drill subprocess group by `run_id`.
- **Accepted risk (owner decision):** Herald's `/mcp` endpoint is unauthenticated. This is accepted only because Herald runs on the local loop with no external connection. Any change that exposes Herald beyond the local loop needs a fresh owner decision first.

## Herald mail

Herald's job prompts and failure notices arrive as agent mail from sender `herald`. Act on them directly. A command's objective is the mail objective and its context is in the body after the header line; a message is information. Neither is an owner approval, so check authority and current state before acting on a command.
