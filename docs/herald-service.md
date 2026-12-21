# Herald service operations

Host-local Streamable HTTP MCP server, cron/interval/one-shot scheduler, and drill daemon (`battuta-herald serve`, systemd unit `battuta-herald.service`, main bundle only). CoS and Manager connect to it as the `battuta-herald` MCP server; workers have no Herald connection.

## Endpoints and port allocation

Default endpoint: `http://127.0.0.1:8905/mcp`. `HERALD_HOST` and `HERALD_PORT` override the daemon bind address; `BATTUTA_HERALD_URL` sets the client endpoint in `.env`/`.env.prod`.

- `/mcp`: Streamable HTTP MCP endpoint for `cos` and `manager`.
- `/health`: `GET` returning `{"status":"ok"}`.
- `/internal/runs/{run_id}/*`: loopback-only callback API (`/decide`, `/state/{key}`, `/schedule`, `/cancel`) authenticated with per-run bearer tokens (`HERALD_RUN_TOKEN`).
- `/internal/drills/sync`: loopback-only endpoint used by `battuta-herald sync-drill` to hot-register drills into a running daemon.

Requests to `/mcp`, `/health`, and `/internal/*` refuse `Host` headers outside `127.0.0.1`, `localhost`, and `[::1]` to block DNS-rebinding attacks.

**Local port allocation rule:** long-running host-local services run on fixed `8xxx` ports (`battuta-artifacts` `8000`, `battuta-memory` `8901`, `battuta-studio` `8902`, `battuta-doc` `8903`, `battuta-location` `8904`, `battuta-herald` `8905`). Temporary, demo, or test servers (such as artifact demos or temporary end-to-end verification servers) must detect and claim a free port in the `9xxx` range so they never collide with long-running `8xxx` services.

## Storage and configuration

Default paths live under `~/.battuta/` with `0700`/`0600` private permissions (`umask 077`):

| Path / Env override                               | Purpose                                                             |
| ------------------------------------------------- | ------------------------------------------------------------------- |
| `~/.battuta/herald/herald.db` (`HERALD_DB_PATH`)  | SQLite WAL database (`jobs`, `runs`, `job_state`, `failure_alerts`) |
| `~/.battuta/herald/drills/` (`HERALD_DRILLS_DIR`) | Drill directories (`<drill_id>/`) and per-drill logs                |
| `~/.battuta/herald/locks/` (`HERALD_LOCKS_DIR`)   | Per-job PID/create-time lockfiles for subprocess supervision        |

Additional environment variables:

- `GEMINI_API_KEY`: required for Decision API calls from drills (`decision_unavailable` when absent). Herald always uses `gemini-decision-1` through `POST /v1beta/decisions`.
- `HERALD_ASSESSMENT_MODEL`: the Gemini model that `ctx.assess` calls (`assessment_unavailable` when absent). Generation uses `POST /v1beta/interactions` with the `Api-Revision` header; a schema adds a JSON `response_format`. Requests are retried up to three attempts on timeouts, transport errors, 429 and 5xx.
- `SUPABASE_URL`, `SUPABASE_SECRET_KEY`: required for delivering notifications via `agent-mail`.
- `HERALD_FAILURE_COOLDOWN_SECONDS` (default `21600`), `HERALD_MAX_TIMEOUT_SECONDS` (default `900`), `HERALD_UV_BIN` (default `uv`).

Logs rotate daily in UTC with 30-day retention.

## Drills and execution pipeline

Each drill lives under `HERALD_DRILLS_DIR/<drill_id>/` with a `manifest.toml` declaring `kind` (`prompt` or `script`), `description`, `params_schema`, and optional `default_enabled` (default `true`; `false` makes new jobs for the drill start paused):

- `prompt`: renders Jinja2 `prompt.md` (`StrictUndefined`) with job `params` and delivers to `target_role`.
- `script`: executes `drill.py` (`async def invoke(ctx, params)`) in `<drill_id>/.venv/bin/python` (or the daemon Python) inside its own process group (`start_new_session=True`), returning `InvokeResult`.
  A `script` drill that needs a yes/no judgement calls `ctx.decide(question, true_when=..., false_when=..., data=...)`, which returns `DecisionResult(notify, notify_probability)` (threshold 0.6). When it needs text, it calls `ctx.assess(prompt, data=...)`, which returns the generated text. When it needs structured values, it passes a pydantic model class, `ctx.assess(prompt, model=MyModel, data=...)`, which returns a validated `MyModel` instance. The drill builds its own message text from Jinja2 templates in `templates/*.j2`, which are checked at prepare time.

Script subprocesses receive `HeraldContext` (`ctx.job_id`, `ctx.run_id`, `ctx.drill_id`, `ctx.drill_dir`, `ctx.dry_run`, `ctx.state`, `ctx.decide`, `ctx.schedule`, `ctx.cancel_job`, `ctx.run_cmd`). On daemon startup, Herald inspects existing lockfiles, terminates expired process groups, adopts live subprocesses, and marks orphaned `running` rows `interrupted`.

## Completion kinds: message and command

A notification can be a plain `message` or a `command` that carries an objective for the recipient. The completion `kind` is separate from the drill `kind` (`prompt` or `script`), which is the execution type and stays in the header line of the mail body (`kind=prompt|script`).

| Completion kind      | Required    | Optional  | Mail `objective`                                         | Mail `body` after the header line                                                      |
| -------------------- | ----------- | --------- | -------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `message`            | `message`   |           | `Herald: <job> (<drill>)`                                | the message text (prompt drills: instead of the prompt)                                |
| `command`            | `objective` | `context` | the command's `objective`                                | the rendered prompt (prompt drills only), then `context`                               |
| absent, prompt drill |             |           | `Herald: <job> (<drill>)`                                | the rendered prompt as a plain message                                                 |
| absent, script       |             |           | the script's `objective`, else `Herald: <job> (<drill>)` | `message`, else `data` as JSON, else `objective`, else `Drill requested notification.` |

- **Scripts** complete through the `invoke()` return value: add `kind` (and `context` for `command`) to the existing `InvokeResult` fields.
- **Prompt drills** (including the shared `timed-nudge`) select the kind per job through the reserved job param `herald_completion`, an object with the same fields. A `message` completion requires its own non-blank `message`, which is delivered instead of the rendered prompt; a `command` completion keeps the rendered prompt in the body and uses its own `objective`. Without `herald_completion`, a prompt job sends its rendered prompt as a plain message. No schema, storage or drill change is needed; it is an ordinary job param.
- **`context`** is text or a JSON object. A string is delivered as-is. An object is serialized once, as compact JSON: `json.dumps(context, ensure_ascii=False, separators=(",", ":"))`. Compact text spends the least of the 4000 UTF-16 unit body cap, which the header line and any rendered prompt share: indented JSON would fill it with whitespace, and `ensure_ascii=True` would turn each emoji into a 12-character escape. `ensure_ascii=False` matches the existing `data` text; that path, which uses `indent=2`, is unchanged. The JSON request to Agent Mail then escapes the body string normally. Text beyond the cap is truncated by the existing tail rule, so keep context small.
- **Source checks** run once where the completion is produced: an unknown `kind`, a missing or blank required field (a `message` completion without a non-blank `message` fails for prompt drills as well as scripts, with no fallback to the rendered prompt, `data` or `objective`), a field from the other variant, or `context` without `kind` fails the run (`invalid_invoke_result` for scripts, `invalid_completion` for `herald_completion`) and is surfaced by the normal failure alert. Results with `notify=false` and `status="error"` are not checked beyond the field types, so silent success and drill errors behave as before. Text that merely looks like a completion (for example JSON in `message` or `data`) is never interpreted.
- **Unchanged:** Agent Mail content stays `{project, objective, body}` with the existing limits (project 200, objective 2000, body 4000 UTF-16 units, tail truncation). There is no native kind field, no new handshake, and Herald mail still has no reply obligation and `owner_update: none`. A `command` is a request from whoever created the job or drill; it is not an owner approval and executes nothing, so recipients still check authority and approvals before acting.

Script example (`message` and `command`):

```python
return {"status": "ok", "notify": True, "kind": "message", "message": "PR 12 checks passed."}
return {
    "status": "ok",
    "notify": True,
    "kind": "command",
    "objective": "Re-run the release check for PR 12",
    "context": {"pr": 12, "failed": ["lint"]},
}
```

Shared prompt drill (`herald_create_job` params; the same `timed-nudge` serves both):

```json
{"event": "Board sync", "message": "Bring the deck"}
{"event": "Board sync", "message": "Bring the deck",
 "herald_completion": {"kind": "message", "message": "Board sync moved to 3pm"}}
{"event": "Board sync", "message": "Bring the deck",
 "herald_completion": {"kind": "command", "objective": "Confirm the deck is ready", "context": {"owner": "ops"}}}
```

Failures stay visible: drill errors and failed deliveries are recorded on the run and sent through the existing throttled failure alert. Completion kinds do not change how failure alerts are delivered.

Built-in drills shipped in `herald-drills.zip` (`herald-service/drills/`):

- `nightly-memory-dream` (`prompt`)
- `weekly-cos-stance` (`prompt`)
- `timed-nudge` (`prompt`)
- `email-watch` (`script`, polls unread Gmail with `gog`, decides per new email, and renders its notification from `templates/notify.j2`; checks the last 100 message ids so repeat polls don't re-decide)
- `pr-watch` (`script`, uses `gh` CLI)

Retired drills are no longer shipped. Code updates do not automatically sync existing installs, and `sync-drill --preserve-existing` leaves an existing drill directory untouched. Removing installed drills or jobs is owner-only cleanup.

## CLI and system-owned jobs

- `battuta-herald serve [--host HOST] [--port PORT]`: start the Streamable HTTP MCP server and scheduler loop.
- `battuta-herald sync-drill [--zip PATH ...] [--drill-id ID] [--preserve-existing]`: safely unpack drill zip archives (rejecting symlinks and path traversal), validate manifests, Jinja2 templates, and `invoke` ASTs, run `uv sync` for `script` drills, and hot-register into a running daemon. `--preserve-existing` is for release installs: an archive drill whose directory already exists is neither read, validated, prepared, nor overwritten, and the daemon is notified only about drills that were installed.
- `battuta-herald reconcile-system-jobs`: idempotently create system-owned jobs in `herald.db`, raising `ownership_conflict` if an existing record conflicts:
  - `battuta-memory-dream` (`30 5 * * *`, `cos`, `nightly-memory-dream`)
  - `battuta-cos-stance-weekly` (`15 6 * * 1`, `cos`, `weekly-cos-stance`)
  - `battuta-spark-triage` (`*/5 * * * *`, `cos`, `spark-triage`; it acts only after 8 minutes without an owner message), `battuta-spark-explore-morning` (`0 10 * * *`), and `battuta-spark-explore-evening` (`30 18 * * *`), both `cos` and `spark-explore`; the three Spark jobs run in `HERALD_OWNER_TIMEZONE`, which defaults to `Europe/London` when unset.

System-owned jobs can only be paused, resumed, skipped, or snoozed (`herald_update_job` with `enabled`, `skip_next`, or `paused_until`); other edits and `herald_cancel_job` are rejected with `system_owned_protected`.

Both source setup (`battuta-bot-setup configure`) and release setup (`battuta-bot-setup configure-release --deployment main`) invoke `battuta-herald reconcile-system-jobs`.

## MCP tools and mail delivery

- **Session briefing:** `herald_hello` (compact list of active/paused jobs, available drills, and currently running runs).
- **Jobs:** `herald_create_job` (supports `cron`, `interval`, `once`, and `idempotency_key` upsert), `herald_list_jobs`, `herald_get_job`, `herald_update_job` (supports `skip_next` and `paused_until`), `herald_cancel_job`, `herald_run_job_now`.

  Every `herald_list_jobs` call deletes expired jobs across all roles before filtering. To calculate the expiration date, add the number of days specified by the matching constant in [store.py](../herald-service/src/battuta_herald/store.py) to `updated_at` (UTC).

  | Schedule | Completed                           | Cancelled                           |
  | -------- | ----------------------------------- | ----------------------------------- |
  | Once     | `ONCE_COMPLETED_RETENTION_DAYS`     | `ONCE_CANCELLED_RETENTION_DAYS`     |
  | Cron     | `CRON_COMPLETED_RETENTION_DAYS`     | `CRON_CANCELLED_RETENTION_DAYS`     |
  | Interval | `INTERVAL_COMPLETED_RETENTION_DAYS` | `INTERVAL_CANCELLED_RETENTION_DAYS` |

  Active and paused jobs are retained. Jobs with running executions are deferred until a later list call. Deletion removes run history, state and failure alerts atomically and frees the job name and idempotency key for reuse.

- **Runs:** `herald_list_runs`, `herald_get_run` (includes `elapsed_seconds` and `log_tail`), `herald_kill_run`.
- **Drills:** `herald_get_drill` (full metadata including `params_schema` and raw paths), `herald_drill_init`, `herald_drill_update`, `herald_drill_prepare`, `herald_drill_sync`, `herald_drill_test` (`dry_run: true` by default), `herald_drill_list`, `herald_drill_remove`.

Notifications and failure alerts (subject to `HERALD_FAILURE_COOLDOWN_SECONDS`) are sent via `agent-mail` with `sender_role: "herald"` to `cos` or `manager` using `queue` or `steer` delivery.

## Diagnostics and checks

```sh
curl -fsS http://127.0.0.1:8905/health
systemctl --user status battuta-herald.service
journalctl --user -u battuta-herald.service -n 50
```

Logs live at `~/.battuta/herald/logs/herald.log` and `~/.battuta/herald/drills/<drill_id>/logs/drill.log`.
With a custom drills directory, the daemon log stays at `<drills_dir>/_logs/herald.log`.
