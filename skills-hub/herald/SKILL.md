---
name: herald
description: Use when scheduling recurring or one-shot jobs, authoring or testing Herald plugins, supervising running plugin subprocesses, or handling incoming mail from herald.
---

# Herald

The `battuta-herald` MCP server manages scheduled jobs, host-local plugins, and active subprocess runs for `cos` and `manager`.

## Start here (establish session)

1. Call **`herald_hello`** once at the start of any Herald workflow to get a compact briefing of active/paused jobs (id, name, schedule, `next_run_at`, `skip_next`, `paused_until`), available plugins (`plugin_id`, `kind`, `status`, `description`), and currently running runs.
2. Drill down only when you need specifics:
   - **`herald_get_plugin(plugin_id)`** to inspect a plugin's `params_schema`, validation errors, and raw filesystem paths before scheduling or editing.
   - **`herald_get_job(job_id)`** to inspect a job's full `params`, delivery mode, timeout, and catchup settings.
3. Reuse or update an existing job or ready plugin whenever one fits; only author a new plugin when none covers the need.

## Managing jobs

- `herald_create_job`: register a job with `name`, `target_role` (`"cos"` or `"manager"`), `plugin_id` (must be `ready`), `schedule`, optional `params`, `project`, `delivery` (`"queue"` or `"steer"`), `timeout_seconds` (5–900), `catchup_policy` (`"none"` or `"latest"`), `idempotency_key`, and `enabled`.
  - `schedule` supports `{"type": "cron", "expr": "...", "timezone": ...}`, `{"type": "interval", "seconds": N, "max_runs": ...}`, or `{"type": "once", "run_at": "<ISO-8601>"}` / `{"type": "once", "delay_seconds": N}`.
  - Pass `idempotency_key` when creating a job that may be retried or upserted.
- `herald_list_jobs` / `herald_get_job`: inspect existing jobs (filter by `target_role` or `status`).
- `herald_update_job`: change `schedule`, `params`, `target_role`, `project`, `delivery`, `timeout_seconds`, `catchup_policy`, `enabled` (`false` pauses indefinitely, `true` resumes), `skip_next` (skip the next *N* scheduled triggers), or `paused_until` (ISO-8601 timestamp with offset; suppresses triggers until that time and auto-resumes).
- `herald_run_job_now`: trigger an existing non-cancelled job immediately (`dry_run: true` skips mail delivery and cursor writes).
- `herald_cancel_job`: cancel a job by `job_id`. System-owned jobs (`battuta-memory-dream`, `battuta-cos-stance-weekly`) cannot be cancelled, but can be paused, resumed, skipped (`skip_next`), or snoozed (`paused_until`).

## Plugin authoring workflow

Follow this sequence strictly when creating or modifying a plugin:

1. `herald_plugin_init`: scaffold `plugin_id` (`kind`: `"prompt"`, `"script"`, or `"script_prompt"`, plus `description`, optional `dependencies`, `params_schema`).
2. Edit: use `herald_plugin_update` (`prompt`, `code`, `dependencies`, `description`, `params_schema`) or edit the plugin files on disk.
   - `script` and `script_prompt` plugins must define top-level `async def invoke(ctx, params)`.
3. `herald_plugin_prepare`: validate the manifest, Jinja2 template syntax, and `invoke` AST, sync `uv` dependencies, and hot-register the plugin as `ready` (use `herald_plugin_sync` to unpack a zip or rescan disk).
4. `herald_plugin_test`: run the ready plugin on a synthetic test job (`dry_run: true` by default so no mail is sent and cursors are not advanced).
5. `herald_create_job` / `herald_update_job`: schedule the job once `herald_plugin_prepare` and `herald_plugin_test` succeed.

Use `herald_plugin_remove` to delete an obsolete plugin (refuses while active jobs reference it unless `force: true`).

## Process supervision

- `herald_list_runs`: inspect recent runs, filtered by `job_id`, `status` (`running`, `succeeded`, `failed`, `timed_out`, `killed`, `interrupted`, `skipped_locked`), and `limit`.
- `herald_get_run`: inspect `elapsed_seconds` and `log_tail` for a `run_id`.
- `herald_kill_run`: terminate an active or adopted plugin subprocess group immediately by `run_id`.

## Handling incoming `herald` mail

Herald delivers job prompts, script alerts, and failure notices via `agent-mail` with sender `herald`.

- **Never call `reply_agent_message` to `herald`** — nothing reads `herald`'s mailbox.
- Act directly on the delivered prompt or alert (for example, call `memory_dream` or `cos_stance_update`, coordinate follow-ups through assignments or the `agent-mail` skill, or inspect failed runs with `herald_get_run`).
- On `cos`, surface owner-relevant updates and outcomes on Telegram without exposing internal system prompts.
