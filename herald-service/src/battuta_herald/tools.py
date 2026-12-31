"""MCP tool schemas and dispatch handlers for Battuta Herald."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from mcp import types
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from battuta_herald.config import HeraldError
from battuta_herald.engine import HeraldEngine, RunContext
from battuta_herald.drills import Drillstatus
from battuta_herald.schemas import (
    CatchupPolicy,
    DeliveryMode,
    JobCreate,
    JobStatus,
    JobUpdate,
    DrillKind,
    RunStatus,
    ScheduleSpec,
    TargetRole,
)


def _schema(properties: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


_SCHEDULE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": "Schedule specification: cron, interval, or once.",
    "properties": {
        "type": {"type": "string", "enum": ["cron", "interval", "once"]},
        "expr": {"type": "string"},
        "timezone": {"type": ["string", "null"]},
        "seconds": {"type": "integer", "minimum": 1},
        "max_runs": {"type": ["integer", "null"], "minimum": 1},
        "run_at": {"type": ["string", "null"]},
        "delay_seconds": {"type": ["integer", "null"], "minimum": 0},
    },
    "required": ["type"],
}


TOOLS: list[types.Tool] = [
    types.Tool(
        name="herald_hello",
        description=(
            "Establish a Herald session and return a compact briefing of scheduled jobs, "
            "available drills (id, kind, status, description), and currently running runs. "
            "Call this once at the start of any Herald workflow; use herald_get_job or "
            "herald_get_drill for full details."
        ),
        inputSchema=_schema(
            {
                "include_inactive": {"type": "boolean", "default": False},
            }
        ),
    ),
    types.Tool(
        name="herald_create_job",
        description="Create (or upsert via idempotency_key) a scheduled Herald job targeting cos or manager.",
        inputSchema=_schema(
            {
                "name": {"type": "string", "minLength": 2, "maxLength": 81},
                "target_role": {"type": "string", "enum": ["cos", "manager"]},
                "project": {"type": "string", "minLength": 1, "maxLength": 200, "default": "battuta"},
                "drill_id": {"type": "string", "minLength": 1},
                "params": {"type": "object", "default": {}},
                "schedule": _SCHEDULE_SCHEMA,
                "delivery": {"type": "string", "enum": ["queue", "steer"], "default": "queue"},
                "timeout_seconds": {"type": "integer", "minimum": 5, "maximum": 900, "default": 120},
                "catchup_policy": {"type": "string", "enum": ["none", "latest"], "default": "none"},
                "idempotency_key": {"type": ["string", "null"]},
                "enabled": {"type": "boolean", "default": True},
            },
            ("name", "target_role", "drill_id", "schedule"),
        ),
    ),
    types.Tool(
        name="herald_list_jobs",
        description="List Herald jobs, optionally filtered by target_role and/or status.",
        inputSchema=_schema(
            {
                "target_role": {"type": ["string", "null"], "enum": ["cos", "manager", None]},
                "status": {
                    "type": ["string", "null"],
                    "enum": ["active", "paused", "completed", "cancelled", None],
                },
            }
        ),
    ),
    types.Tool(
        name="herald_get_job",
        description="Fetch a single Herald job record by job_id.",
        inputSchema=_schema({"job_id": {"type": "string", "minLength": 1}}, ("job_id",)),
    ),
    types.Tool(
        name="herald_update_job",
        description=(
            "Update a Herald job's schedule, params, target_role, delivery, timeout, "
            "enabled state, skip_next (skip next N runs), or paused_until (auto-resume after UTC/ISO-8601 time)."
        ),
        inputSchema=_schema(
            {
                "job_id": {"type": "string", "minLength": 1},
                "target_role": {"type": ["string", "null"], "enum": ["cos", "manager", None]},
                "project": {"type": ["string", "null"], "minLength": 1, "maxLength": 200},
                "params": {"type": ["object", "null"]},
                "schedule": {"anyOf": [_SCHEDULE_SCHEMA, {"type": "null"}]},
                "delivery": {"type": ["string", "null"], "enum": ["queue", "steer", None]},
                "timeout_seconds": {"type": ["integer", "null"], "minimum": 5, "maximum": 900},
                "catchup_policy": {"type": ["string", "null"], "enum": ["none", "latest", None]},
                "enabled": {"type": ["boolean", "null"]},
                "skip_next": {"type": ["integer", "null"], "minimum": 0},
                "paused_until": {"type": ["string", "null"], "format": "date-time"},
            },
            ("job_id",),
        ),
    ),
    types.Tool(
        name="herald_cancel_job",
        description="Cancel a Herald job by job_id (system-owned jobs cannot be cancelled).",
        inputSchema=_schema({"job_id": {"type": "string", "minLength": 1}}, ("job_id",)),
    ),
    types.Tool(
        name="herald_run_job_now",
        description="Execute an existing Herald job immediately through the unified pipeline.",
        inputSchema=_schema(
            {
                "job_id": {"type": "string", "minLength": 1},
                "dry_run": {"type": "boolean", "default": False},
            },
            ("job_id",),
        ),
    ),
    types.Tool(
        name="herald_list_runs",
        description="List recent Herald drill runs, optionally filtered by job_id and/or status.",
        inputSchema=_schema(
            {
                "job_id": {"type": ["string", "null"]},
                "status": {
                    "type": ["string", "null"],
                    "enum": [
                        "running",
                        "succeeded",
                        "failed",
                        "timed_out",
                        "killed",
                        "interrupted",
                        "skipped_locked",
                        None,
                    ],
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50},
            }
        ),
    ),
    types.Tool(
        name="herald_get_run",
        description="Inspect a Herald run record, elapsed duration, and recent drill log tail.",
        inputSchema=_schema(
            {
                "run_id": {"type": "string", "minLength": 1},
                "tail_lines": {"type": "integer", "minimum": 0, "maximum": 500, "default": 50},
            },
            ("run_id",),
        ),
    ),
    types.Tool(
        name="herald_kill_run",
        description="Terminate an active or adopted drill subprocess group immediately by run_id.",
        inputSchema=_schema({"run_id": {"type": "string", "minLength": 1}}, ("run_id",)),
    ),
    types.Tool(
        name="herald_drill_init",
        description="Create a new Herald drill directory with starter files and sync uv for script kinds.",
        inputSchema=_schema(
            {
                "drill_id": {"type": "string", "minLength": 1},
                "kind": {"type": "string", "enum": ["prompt", "script"]},
                "description": {"type": "string"},
                "dependencies": {"type": ["array", "null"], "items": {"type": "string"}},
                "params_schema": {"type": ["object", "null"]},
            },
            ("drill_id", "kind", "description"),
        ),
    ),
    types.Tool(
        name="herald_drill_update",
        description="Atomically update prompt.md, drill.py, dependencies, description, or params_schema.",
        inputSchema=_schema(
            {
                "drill_id": {"type": "string", "minLength": 1},
                "prompt": {"type": ["string", "null"]},
                "code": {"type": ["string", "null"]},
                "dependencies": {"type": ["array", "null"], "items": {"type": "string"}},
                "description": {"type": ["string", "null"]},
                "params_schema": {"type": ["object", "null"]},
            },
            ("drill_id",),
        ),
    ),
    types.Tool(
        name="herald_drill_prepare",
        description="Validate manifest, Jinja2 syntax, and invoke AST, sync uv, and hot-register drill.",
        inputSchema=_schema({"drill_id": {"type": "string", "minLength": 1}}, ("drill_id",)),
    ),
    types.Tool(
        name="herald_drill_sync",
        description="Rescan drills on disk (or unpack a drill zip) and hot-register drills.",
        inputSchema=_schema(
            {
                "zip_path": {"type": ["string", "null"]},
                "drill_id": {"type": ["string", "null"]},
            }
        ),
    ),
    types.Tool(
        name="herald_drill_test",
        description="Execute a ready drill on a synthetic test job (dry_run=True by default).",
        inputSchema=_schema(
            {
                "drill_id": {"type": "string", "minLength": 1},
                "params": {"type": ["object", "null"]},
                "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 900, "default": 60},
                "dry_run": {"type": "boolean", "default": True},
                "target_role": {"type": "string", "enum": ["cos", "manager"], "default": "cos"},
                "project": {"type": "string", "minLength": 1, "maxLength": 200, "default": "battuta"},
            },
            ("drill_id",),
        ),
    ),
    types.Tool(
        name="herald_get_drill",
        description=(
            "Inspect one registered Herald drill in full, including params_schema, "
            "description, validation status/errors, and raw filesystem paths."
        ),
        inputSchema=_schema({"drill_id": {"type": "string", "minLength": 1}}, ("drill_id",)),
    ),
    types.Tool(
        name="herald_drill_list",
        description="List registered Herald drills with paths, kind, params_schema, and validation status.",
        inputSchema=_schema(
            {
                "status": {"type": ["string", "null"], "enum": ["unprepared", "ready", "invalid", None]},
            }
        ),
    ),
    types.Tool(
        name="herald_drill_remove",
        description="Remove a Herald drill (refuses while active jobs reference it unless force=True).",
        inputSchema=_schema(
            {
                "drill_id": {"type": "string", "minLength": 1},
                "force": {"type": "boolean", "default": False},
            },
            ("drill_id",),
        ),
    ),
]


class _StrictArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _HelloArgs(_StrictArgs):
    include_inactive: bool = False


class _ListJobsArgs(_StrictArgs):
    target_role: TargetRole | None = None
    status: JobStatus | None = None


class _JobIdArgs(_StrictArgs):
    job_id: str = Field(min_length=1)


class _UpdateJobArgs(_StrictArgs):
    job_id: str = Field(min_length=1)
    target_role: TargetRole | None = None
    project: str | None = Field(default=None, min_length=1, max_length=200)
    params: dict[str, Any] | None = None
    schedule: ScheduleSpec | None = None
    delivery: DeliveryMode | None = None
    timeout_seconds: int | None = Field(default=None, ge=5, le=900)
    catchup_policy: CatchupPolicy | None = None
    enabled: bool | None = None
    skip_next: int | None = Field(default=None, ge=0)
    paused_until: datetime | None = None


class _RunJobNowArgs(_StrictArgs):
    job_id: str = Field(min_length=1)
    dry_run: bool = False


class _ListRunsArgs(_StrictArgs):
    job_id: str | None = None
    status: RunStatus | None = None
    limit: int = Field(default=50, ge=1, le=500)


class _GetRunArgs(_StrictArgs):
    run_id: str = Field(min_length=1)
    tail_lines: int = Field(default=50, ge=0, le=500)


class _RunIdArgs(_StrictArgs):
    run_id: str = Field(min_length=1)


class _DrillInitArgs(_StrictArgs):
    drill_id: str = Field(min_length=1)
    kind: DrillKind
    description: str
    dependencies: list[str] | None = None
    params_schema: dict[str, Any] | None = None


class _DrillUpdateArgs(_StrictArgs):
    drill_id: str = Field(min_length=1)
    prompt: str | None = None
    code: str | None = None
    dependencies: list[str] | None = None
    description: str | None = None
    params_schema: dict[str, Any] | None = None


class _DrillIdArgs(_StrictArgs):
    drill_id: str = Field(min_length=1)


class _DrillsyncArgs(_StrictArgs):
    zip_path: str | None = None
    drill_id: str | None = None


class _DrillTestArgs(_StrictArgs):
    drill_id: str = Field(min_length=1)
    params: dict[str, Any] | None = None
    timeout_seconds: int = Field(default=60, ge=1, le=900)
    dry_run: bool = True
    target_role: TargetRole = "cos"
    project: str = Field(default="battuta", min_length=1, max_length=200)


class _DrillListArgs(_StrictArgs):
    status: Drillstatus | None = None


class _DrillRemoveArgs(_StrictArgs):
    drill_id: str = Field(min_length=1)
    force: bool = False


def _parse[T: BaseModel](model_cls: type[T], arguments: dict[str, Any]) -> T:
    try:
        return model_cls.model_validate(arguments)
    except ValidationError as exc:
        raise HeraldError("invalid_input", str(exc)) from exc


def _read_log_tail(log_path: str | None, run_id: str, tail_lines: int) -> list[str]:
    if not log_path or tail_lines <= 0:
        return []
    path = Path(log_path)
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    marker = f"[run={run_id}]"
    matching = [line for line in lines if marker in line]
    source = matching if matching else lines
    return source[-tail_lines:]


def with_drill_default_enabled(req: JobCreate, arguments: dict[str, Any], drill: Any) -> JobCreate:
    """A job whose arguments do not say whether it is enabled takes its drill's default_enabled. Every path that creates a
    job from a drill uses this, so a drill with default_enabled false is never scheduled active by omission."""
    if "enabled" in arguments:
        return req
    return req.model_copy(update={"enabled": drill.default_enabled})


async def _create_job(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    req = _parse(JobCreate, arguments)
    drill = engine.drills.get_drill(req.drill_id)
    if drill is None:
        raise HeraldError("drill_not_found", f"Drill {req.drill_id!r} not found")
    if drill.status != "ready":
        raise HeraldError(
            "drill_not_ready",
            f"Drill {req.drill_id!r} is not ready (status={drill.status})",
        )
    if req.timeout_seconds > engine.settings.max_timeout_seconds:
        raise HeraldError(
            "invalid_config",
            f"timeout_seconds must be in 5..{engine.settings.max_timeout_seconds}",
        )
    req = with_drill_default_enabled(req, arguments, drill)
    job, action = await engine.store.create_job(req, now_utc=engine._now())
    return {"action": action, "job": job.model_dump(mode="json")}


async def _list_jobs(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_ListJobsArgs, arguments)
    await engine.store.prune_expired_jobs(engine._now())
    jobs = await engine.store.list_jobs(target_role=args.target_role, status=args.status)
    return {"jobs": [j.model_dump(mode="json") for j in jobs]}


async def _get_job(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_JobIdArgs, arguments)
    job = await engine.store.get_job(args.job_id)
    if job is None:
        raise HeraldError("job_not_found", f"Job {args.job_id!r} not found")
    return {"job": job.model_dump(mode="json")}


async def _update_job(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_UpdateJobArgs, arguments)
    patch_fields = {
        k: getattr(args, k)
        for k in args.model_fields_set
        if k != "job_id"
    }
    patch = JobUpdate.model_validate(patch_fields)
    if patch.timeout_seconds is not None and patch.timeout_seconds > engine.settings.max_timeout_seconds:
        raise HeraldError(
            "invalid_config",
            f"timeout_seconds must be in 5..{engine.settings.max_timeout_seconds}",
        )
    job = await engine.store.update_job(args.job_id, patch, now_utc=engine._now())
    return {"job": job.model_dump(mode="json")}


async def _cancel_job(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_JobIdArgs, arguments)
    job = await engine.store.cancel_job(args.job_id, now_utc=engine._now())
    return {"job": job.model_dump(mode="json")}


async def _run_job_now(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_RunJobNowArgs, arguments)
    job = await engine.store.get_job(args.job_id)
    if job is None:
        raise HeraldError("job_not_found", f"Job {args.job_id!r} not found")
    if job.status == "cancelled":
        raise HeraldError("invalid_job_state", f"Cannot run cancelled job {args.job_id!r}")
    run = await engine.execute_job(job, dry_run=args.dry_run)
    return {"run": run.model_dump(mode="json")}


async def _list_runs(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_ListRunsArgs, arguments)
    runs = await engine.store.list_runs(job_id=args.job_id, status=args.status, limit=args.limit)
    return {"runs": [r.model_dump(mode="json") for r in runs]}


async def _get_run(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_GetRunArgs, arguments)
    run = await engine.store.get_run(args.run_id)
    if run is None:
        raise HeraldError("run_not_found", f"Run {args.run_id!r} not found")
    end_time = run.finished_at or engine._now()
    elapsed_seconds = max(0.0, (end_time - run.started_at).total_seconds())
    return {
        "run": run.model_dump(mode="json"),
        "elapsed_seconds": elapsed_seconds,
        "log_tail": _read_log_tail(run.log_path, run.id, args.tail_lines),
    }


async def _kill_run(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_RunIdArgs, arguments)
    run = await engine.store.get_run(args.run_id)
    if run is None:
        raise HeraldError("run_not_found", f"Run {args.run_id!r} not found")
    killed = await engine.runner.kill_run(args.run_id)
    refreshed = await engine.store.get_run(args.run_id)
    return {
        "run_id": args.run_id,
        "killed": killed,
        "run": refreshed.model_dump(mode="json") if refreshed is not None else None,
    }


async def _drill_init(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_DrillInitArgs, arguments)
    info = await engine.drills.init_drill(
        args.drill_id,
        args.kind,
        args.description,
        dependencies=args.dependencies,
        params_schema=args.params_schema,
    )
    return {"drill": info.model_dump(mode="json")}


async def _drill_update(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_DrillUpdateArgs, arguments)
    info = await engine.drills.update_drill(
        args.drill_id,
        prompt=args.prompt,
        code=args.code,
        dependencies=args.dependencies,
        description=args.description,
        params_schema=args.params_schema,
    )
    return {"drill": info.model_dump(mode="json")}


async def _drill_prepare(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_DrillIdArgs, arguments)
    info = await engine.drills.prepare_drill(args.drill_id)
    return {"drill": info.model_dump(mode="json")}


async def _drill_sync(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_DrillsyncArgs, arguments)
    drills = await engine.drills.sync_drills(
        zip_path=Path(args.zip_path) if args.zip_path else None,
        drill_id=args.drill_id,
    )
    return {"drills": [p.model_dump(mode="json") for p in drills]}


async def _drill_test(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_DrillTestArgs, arguments)
    return await engine.test_drill(
        args.drill_id,
        params=args.params,
        timeout_seconds=args.timeout_seconds,
        dry_run=args.dry_run,
        target_role=args.target_role,
        project=args.project,
    )


def _format_schedule_summary(schedule: ScheduleSpec) -> str:
    if schedule.type == "cron":
        tz = schedule.timezone or "local"
        return f"cron {schedule.expr} ({tz})"
    if schedule.type == "interval":
        suffix = f" (max {schedule.max_runs})" if schedule.max_runs is not None else ""
        return f"interval {schedule.seconds}s{suffix}"
    if schedule.run_at is not None:
        return f"once {schedule.run_at.isoformat()}"
    return f"once +{schedule.delay_seconds}s"


async def _hello(
    arguments: dict[str, Any],
    engine: HeraldEngine,
    *,
    only_job_id: str | None = None,
    only_drill_id: str | None = None,
) -> dict[str, Any]:
    args = _parse(_HelloArgs, arguments)
    all_jobs = await engine.store.list_jobs()
    jobs = (
        all_jobs
        if args.include_inactive
        else [j for j in all_jobs if j.status in ("active", "paused")]
    )
    drills = engine.drills.list_drills()
    running = await engine.store.list_runs(job_id=only_job_id, status="running", limit=50)
    if only_job_id is not None:
        jobs = [j for j in jobs if j.id == only_job_id]
        drills = [p for p in drills if p.drill_id == only_drill_id]
    return {
        "service": "battuta-herald",
        "jobs": [
            {
                "id": j.id,
                "name": j.name,
                "target_role": j.target_role,
                "drill_id": j.drill_id,
                "status": j.status,
                "schedule": _format_schedule_summary(j.schedule),
                "next_run_at": j.next_run_at.isoformat() if j.next_run_at is not None else None,
                **({"skip_next": j.skip_next} if j.skip_next > 0 else {}),
                **(
                    {"paused_until": j.paused_until.isoformat()}
                    if j.paused_until is not None
                    else {}
                ),
            }
            for j in jobs
        ],
        "drills": [
            {
                "drill_id": p.drill_id,
                "kind": p.kind,
                "status": p.status,
                "description": p.description,
            }
            for p in drills
        ],
        "running_runs": [
            {
                "run_id": r.id,
                "job_id": r.job_id,
                "drill_id": r.drill_id,
                "started_at": r.started_at.isoformat(),
            }
            for r in running
        ],
    }


async def _get_drill(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_DrillIdArgs, arguments)
    info = engine.drills.get_drill(args.drill_id)
    if info is None:
        raise HeraldError("drill_not_found", f"Drill {args.drill_id!r} not found")
    return {"drill": info.model_dump(mode="json")}


async def _drill_list(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_DrillListArgs, arguments)
    drills = engine.drills.list_drills()
    if args.status is not None:
        drills = [p for p in drills if p.status == args.status]
    return {"drills": [p.model_dump(mode="json") for p in drills]}


async def _drill_remove(arguments: dict[str, Any], engine: HeraldEngine) -> dict[str, Any]:
    args = _parse(_DrillRemoveArgs, arguments)
    if not args.force:
        active_jobs = [
            job
            for job in await engine.store.list_jobs(status="active")
            if job.drill_id == args.drill_id
        ]
        if active_jobs:
            names = ", ".join(job.name for job in active_jobs)
            raise HeraldError(
                "drill_in_use",
                f"Drill {args.drill_id!r} is referenced by active job(s): {names}",
            )
    await engine.drills.remove_drill(args.drill_id)
    return {"drill_id": args.drill_id, "removed": True}


_ToolHandler = Callable[[dict[str, Any], HeraldEngine], Awaitable[dict[str, Any]]]

_HANDLERS: dict[str, _ToolHandler] = {
    "herald_hello": _hello,
    "herald_create_job": _create_job,
    "herald_list_jobs": _list_jobs,
    "herald_get_job": _get_job,
    "herald_update_job": _update_job,
    "herald_cancel_job": _cancel_job,
    "herald_run_job_now": _run_job_now,
    "herald_list_runs": _list_runs,
    "herald_get_run": _get_run,
    "herald_kill_run": _kill_run,
    "herald_get_drill": _get_drill,
    "herald_drill_init": _drill_init,
    "herald_drill_update": _drill_update,
    "herald_drill_prepare": _drill_prepare,
    "herald_drill_sync": _drill_sync,
    "herald_drill_test": _drill_test,
    "herald_drill_list": _drill_list,
    "herald_drill_remove": _drill_remove,
}


_OWN_JOB_TOOLS = frozenset(
    {"herald_get_job", "herald_update_job", "herald_cancel_job", "herald_run_job_now"}
)
# Drill authoring changes or executes drill code on disk; a drill run may never do that.
_OPERATOR_ONLY_TOOLS = frozenset(
    {
        "herald_drill_init",
        "herald_drill_update",
        "herald_drill_prepare",
        "herald_drill_sync",
        "herald_drill_test",
        "herald_drill_remove",
    }
)


async def _own_drill_id(engine: HeraldEngine, run_ctx: RunContext) -> str | None:
    job = await engine.store.get_job(run_ctx.job_id)
    return job.drill_id if job is not None else None


async def _scope_arguments(
    name: str,
    arguments: dict[str, Any],
    engine: HeraldEngine,
    run_ctx: RunContext,
) -> dict[str, Any]:
    """Restrict a drill run-token caller to its own job and runs; raise `job_output_forbidden` otherwise."""
    if name in _OPERATOR_ONLY_TOOLS:
        raise HeraldError("job_output_forbidden", "A drill run may not use drill authoring tools")
    if name in ("herald_create_job", "herald_update_job"):
        params = arguments.get("params")
        if isinstance(params, dict) and "read_job_id" in params:
            raise HeraldError(
                "job_output_forbidden",
                "read_job_id is operator-configured and cannot be set by a scheduled job",
            )
    if name in _OWN_JOB_TOOLS:
        requested = arguments.get("job_id")
        if requested is not None and requested != run_ctx.job_id:
            raise HeraldError("job_output_forbidden", "This run may only act on its own job")
    elif name == "herald_create_job":
        key = arguments.get("idempotency_key")
        if key is not None:
            for job in await engine.store.list_jobs():
                if (
                    job.id != run_ctx.job_id
                    and job.idempotency_key == key
                    and job.target_role == arguments.get("target_role")
                ):
                    raise HeraldError(
                        "job_output_forbidden", "This run may not overwrite another job via idempotency_key"
                    )
    elif name == "herald_list_runs":
        requested = arguments.get("job_id")
        if requested not in (None, run_ctx.job_id):
            raise HeraldError("job_output_forbidden", "This run may only list its own job's runs")
        return {**arguments, "job_id": run_ctx.job_id}
    elif name in ("herald_get_run", "herald_kill_run"):
        run = await engine.store.get_run(str(arguments.get("run_id", "")))
        if run is not None and run.job_id != run_ctx.job_id:
            raise HeraldError("job_output_forbidden", "This run may only act on its own job's runs")
    elif name == "herald_get_drill":
        requested = arguments.get("drill_id")
        if requested is not None and requested != await _own_drill_id(engine, run_ctx):
            raise HeraldError("job_output_forbidden", "This run may only inspect its own job's drill")
    return arguments


async def dispatch(
    name: str,
    arguments: dict[str, Any],
    *,
    engine: HeraldEngine,
    run_ctx: RunContext | None = None,
) -> list[types.TextContent]:
    """Validate and execute a Herald MCP tool call, returning JSON text content.

    `run_ctx` is set when the caller presented a live drill run token; the call is then scoped to that
    run's job. With `run_ctx=None` (operator, no bearer) behaviour is unscoped.
    """
    handler = _HANDLERS.get(name)
    if handler is None:
        raise HeraldError("unknown_tool", f"Unknown tool: {name}")
    if run_ctx is None:
        data = await handler(arguments, engine)
    else:
        arguments = await _scope_arguments(name, arguments, engine, run_ctx)
        if name == "herald_hello":
            data = await _hello(
                arguments,
                engine,
                only_job_id=run_ctx.job_id,
                only_drill_id=await _own_drill_id(engine, run_ctx),
            )
        else:
            data = await handler(arguments, engine)
        if name == "herald_list_jobs":
            data = {"jobs": [j for j in data["jobs"] if j["id"] == run_ctx.job_id]}
        elif name == "herald_drill_list":
            own_drill = await _own_drill_id(engine, run_ctx)
            data = {"drills": [d for d in data["drills"] if d["drill_id"] == own_drill]}
    return [types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))]
