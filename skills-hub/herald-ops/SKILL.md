---
name: herald-ops
description: Use when checking, pausing, resuming, skipping, snoozing, running or stopping existing Herald jobs and runs, or when a Herald mail arrives on cos. Not for creating or changing jobs or drills; those go to Manager.
---

# Herald Operations

Herald is the host scheduler and drill runner. CoS operates it; Manager builds and repairs what runs on it. Herald is a service, not a team member: nobody replies to it.

## Start here

1. Call **`herald_hello`** once per Herald task for a short briefing of jobs, drills and running runs.
2. Drill down only when needed: **`herald_get_job`** for a job's params and schedule, **`herald_get_run`** for a run's status and log tail.

## What CoS does

- **Status:** `herald_list_jobs` (filter by `target_role` or `status`), `herald_list_runs` (filter by `job_id`, `status`, `limit`), `herald_get_drill` to see a drill's status and errors.
- **Pause and resume:** `herald_update_job` with `enabled: false` or `true`.
- **Skip or snooze:** `herald_update_job` with `skip_next` (skip the next N triggers) or `paused_until` (an ISO-8601 time with offset).
- **Run now:** `herald_run_job_now`. Use `dry_run: true` when the owner asks for a check without sending mail.
- **Stop a run:** `herald_kill_run` by `run_id`, only when the owner asks to stop it.
- **Spark check-ins:** drop them with `drop_spark_check_in`, not Herald. Spark's own drill jobs are also ended with `drop_spark_check_in`.

## What CoS does not do

- Do not create, schedule, reschedule, cancel or remove jobs, and do not init, update, prepare, test or remove drills. Hand those to Manager with the intent: the outcome, how often or when, the owner's authority, and the job or drill involved.
- Do not edit drill code. Quick wording changes to an existing prompt drill are the only drill edit CoS makes.
- System-owned jobs (memory dream, weekly stance, Spark triage and explore) can be paused, resumed, skipped or snoozed, but not cancelled or edited.

## Herald mail on cos

Herald delivers job prompts, script alerts and failure notices to `cos` through agent mail, sender `herald`.

- Never reply to `herald`; nothing reads its mailbox.
- Act on the delivered prompt or alert. For a failed run, check it with `herald_get_run`. If the drill itself needs repair, hand it to Manager.
- Surface owner-relevant results on Telegram without internal prompt text.
- A drill failure that Spark reports to CoS is also handed to Manager, not repaired by CoS.

## Recovery

- If a call fails, report the tool name and error, and stop. Do not retry writes or create a replacement job.
- A paused or snoozed job that the owner wants to restore is resumed with `enabled: true`, not recreated.
