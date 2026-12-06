# Herald service operations

Host-local Streamable HTTP MCP server, cron/interval/one-shot scheduler, and plugin daemon (`battuta-herald serve`, systemd unit `battuta-herald.service`, main bundle only). CoS and Manager connect to it as the `battuta-herald` MCP server; workers have no Herald connection.

## Endpoints and port allocation

Default endpoint: `http://127.0.0.1:8905/mcp`. `HERALD_HOST` and `HERALD_PORT` override the daemon bind address; `BATTUTA_HERALD_URL` sets the client endpoint in `.env`/`.env.prod`.

- `/mcp`: Streamable HTTP MCP endpoint for `cos` and `manager`.
- `/health`: `GET` returning `{"status":"ok"}`.
- `/internal/runs/{run_id}/*`: loopback-only callback API (`/decide`, `/state/{key}`, `/schedule`, `/cancel`) authenticated with per-run bearer tokens (`HERALD_RUN_TOKEN`).
- `/internal/plugins/sync`: loopback-only endpoint used by `battuta-herald sync-plugin` to hot-register plugins into a running daemon.

Requests to `/mcp`, `/health`, and `/internal/*` refuse `Host` headers outside `127.0.0.1`, `localhost`, and `[::1]` to block DNS-rebinding attacks.

**Local port allocation rule:** long-running host-local services run on fixed `8xxx` ports (`battuta-artifacts` `8000`, `battuta-memory` `8901`, `battuta-speech` `8902`, `battuta-doc` `8903`, `battuta-location` `8904`, `battuta-herald` `8905`). Temporary, demo, or test servers (such as artifact demos or temporary end-to-end verification servers) must detect and claim a free port in the `9xxx` range so they never collide with long-running `8xxx` services.

## Storage and configuration

Default paths live under `~/.battuta/` with `0700`/`0600` private permissions (`umask 077`):

| Path / Env override                                 | Purpose                                                                                                               |
| --------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `~/.battuta/herald.db` (`HERALD_DB_PATH`)           | SQLite WAL database (`jobs`, `runs`, `job_state`, `failure_alerts`)                                                   |
| `~/.battuta/herald-plugins/` (`HERALD_PLUGINS_DIR`) | Plugin directories (`<plugin_id>/`), daemon log (`_logs/herald.log`), per-plugin logs (`<plugin_id>/logs/plugin.log`) |
| `~/.battuta/herald-locks/` (`HERALD_LOCKS_DIR`)     | Per-job PID/create-time lockfiles for subprocess supervision                                                          |

Additional environment variables:

- `GEMINI_API_KEY`: required for `script_prompt` decision triage (`decision_unavailable` when absent).
- `HERALD_DECISION_MODEL`: Gemini model override for decision calls (default `gemini-2.5-flash`).
- `SUPABASE_URL`, `SUPABASE_SECRET_KEY`: required for delivering notifications via `agent-mail`.
- `HERALD_FAILURE_COOLDOWN_SECONDS` (default `21600`), `HERALD_MAX_TIMEOUT_SECONDS` (default `900`), `HERALD_UV_BIN` (default `uv`).

Logs rotate daily in UTC with 30-day retention.

## Plugins and execution pipeline

Each plugin lives under `HERALD_PLUGINS_DIR/<plugin_id>/` with a `manifest.toml` declaring `kind` (`prompt`, `script`, or `script_prompt`), `description`, and `params_schema`:

- `prompt`: renders Jinja2 `prompt.md` (`StrictUndefined`) with job `params` and delivers to `target_role`.
- `script`: executes `plugin.py` (`async def invoke(ctx, params)`) in `<plugin_id>/.venv/bin/python` (or the daemon Python) inside its own process group (`start_new_session=True`), returning `InvokeResult`.
- `script_prompt`: runs `plugin.py`; when `notify` is not `false`, renders `prompt.md` and evaluates it with `DecisionClient` (`Gemini`) before deciding whether to mail.

Script subprocesses receive `HeraldContext` (`ctx.job_id`, `ctx.run_id`, `ctx.plugin_id`, `ctx.plugin_dir`, `ctx.dry_run`, `ctx.state`, `ctx.decide`, `ctx.schedule`, `ctx.cancel_job`, `ctx.run_cmd`). On daemon startup, Herald inspects existing lockfiles, terminates expired process groups, adopts live subprocesses, and marks orphaned `running` rows `interrupted`.

Built-in plugins shipped in `herald-plugins.zip` (`herald-service/plugins/`):

- `nightly-memory-dream` (`prompt`)
- `weekly-cos-stance` (`prompt`)
- `timed-nudge` (`prompt`)
- `email-watch` (`script_prompt`, uses `gog` + Gemini decision)
- `calendar-planner` (`script`, uses `gog` + `ctx.schedule` for `timed-nudge`)
- `pr-watch` (`script`, uses `gh` CLI)

## CLI and system-owned jobs

- `battuta-herald serve [--host HOST] [--port PORT]`: start the Streamable HTTP MCP server and scheduler loop.
- `battuta-herald sync-plugin [--zip PATH ...] [--plugin-id ID]`: safely unpack plugin zip archives (rejecting symlinks and path traversal), validate manifests, Jinja2 templates, and `invoke` ASTs, run `uv sync` for `script`/`script_prompt` plugins, and hot-register into a running daemon.
- `battuta-herald reconcile-system-jobs`: idempotently create system-owned jobs in `herald.db`, raising `ownership_conflict` if an existing record conflicts:
  - `battuta-memory-dream` (`30 5 * * *`, `cos`, `nightly-memory-dream`)
  - `battuta-cos-stance-weekly` (`15 6 * * 1`, `cos`, `weekly-cos-stance`)

System-owned jobs can only be paused, resumed, skipped, or snoozed (`herald_update_job` with `enabled`, `skip_next`, or `paused_until`); other edits and `herald_cancel_job` are rejected with `system_owned_protected`.

Both source setup (`battuta-bot-setup configure`) and release setup (`battuta-bot-setup configure-release --deployment main`) invoke `battuta-herald reconcile-system-jobs`.

## MCP tools and mail delivery

- **Session briefing:** `herald_hello` (compact list of active/paused jobs, available plugins, and currently running runs).
- **Jobs:** `herald_create_job` (supports `cron`, `interval`, `once`, and `idempotency_key` upsert), `herald_list_jobs`, `herald_get_job`, `herald_update_job` (supports `skip_next` and `paused_until`), `herald_cancel_job`, `herald_run_job_now`.
- **Runs:** `herald_list_runs`, `herald_get_run` (includes `elapsed_seconds` and `log_tail`), `herald_kill_run`.
- **Plugins:** `herald_get_plugin` (full metadata including `params_schema` and raw paths), `herald_plugin_init`, `herald_plugin_update`, `herald_plugin_prepare`, `herald_plugin_sync`, `herald_plugin_test` (`dry_run: true` by default), `herald_plugin_list`, `herald_plugin_remove`.

Notifications and failure alerts (subject to `HERALD_FAILURE_COOLDOWN_SECONDS`) are sent via `agent-mail` with `sender_role: "herald"` to `cos` or `manager` using `queue` or `steer` delivery.

## Diagnostics and checks

```sh
curl -fsS http://127.0.0.1:8905/health
systemctl --user status battuta-herald.service
journalctl --user -u battuta-herald.service -n 50
```

Logs live at `~/.battuta/herald-plugins/_logs/herald.log` and `~/.battuta/herald-plugins/<plugin_id>/logs/plugin.log`.
