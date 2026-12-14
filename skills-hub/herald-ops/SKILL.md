---
name: herald-ops
description: Use when checking the status of Herald jobs, runs or drills, or pausing, resuming, skipping, snoozing, running now or stopping existing Herald jobs and runs. For creating or changing jobs and drills, use the herald skill.
---

# Herald Operations

Herald is the host scheduler and drill runner. Use these tools to see and control jobs and runs that already exist.

## Start here

1. Call **`herald_hello`** once per Herald task for a short briefing of jobs, drills and running runs.
2. Drill down only when needed: **`herald_get_job`** for a job's params and schedule, **`herald_get_run`** for a run's status and log tail, **`herald_get_drill`** for a drill's status and errors.

## Operations

- **Status:** `herald_list_jobs` (filter by `target_role` or `status`), `herald_list_runs` (filter by `job_id`, `status`, `limit`).
  Listing jobs first removes expired jobs and their history across all roles, even with filters: 3 days after completion or 10 days after cancellation.
- **Pause and resume:** `herald_update_job` with `enabled: false` or `true`.
- **Skip or snooze:** `herald_update_job` with `skip_next` (skip the next N triggers) or `paused_until` (an ISO-8601 time with offset).
- **Run now:** `herald_run_job_now`. Use `dry_run: true` when a check is wanted without sending mail.
- **Stop a run:** `herald_kill_run` by `run_id`, only when the requester asks to stop it.

## Limits

- Creating, rescheduling, cancelling or removing jobs, and initialising, updating, preparing, testing or removing drills, are done with the `herald` skill.
- System-owned jobs (memory dream, weekly stance, Spark triage and explore) can be paused, resumed, skipped or snoozed, but not cancelled or edited.

## Recovery

- If a call fails, report the tool name and error, and stop. Do not retry writes or create a replacement job.
- A paused or snoozed job that should run again is resumed with `enabled: true`, not recreated.
