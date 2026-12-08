"""Click CLI for Battuta Herald (`serve`, `sync-drill`, `reconcile-system-jobs`)."""

from __future__ import annotations

import asyncio
import dataclasses
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import click
import httpx
import uvicorn

from battuta_herald.config import DEFAULT_OWNER_TIMEZONE, HeraldError, Settings
from battuta_herald.drills import DrillInfo, DrillRegistry
from battuta_herald.schemas import CronSchedule, JobCreate, JobRecord, TargetRole
from battuta_herald.server import build_app
from battuta_herald.store import HeraldStore


@dataclass(frozen=True)
class _SystemJobSpec:
    id: str
    name: str
    target_role: TargetRole
    drill_id: str
    cron_expr: str
    project: str = "battuta"
    owner_timezone: bool = False


SYSTEM_JOBS: tuple[_SystemJobSpec, ...] = (
    _SystemJobSpec(
        id="battuta-memory-dream",
        name="battuta-memory-dream",
        target_role="cos",
        drill_id="nightly-memory-dream",
        cron_expr="30 5 * * *",
    ),
    _SystemJobSpec(
        id="battuta-cos-stance-weekly",
        name="battuta-cos-stance-weekly",
        target_role="cos",
        drill_id="weekly-cos-stance",
        cron_expr="15 6 * * 1",
    ),
    _SystemJobSpec("battuta-spark-triage", "battuta-spark-triage", "cos", "spark-triage", "*/15 * * * *", owner_timezone=True),
    _SystemJobSpec("battuta-spark-explore-morning", "battuta-spark-explore-morning", "cos", "spark-explore", "0 10 * * *", owner_timezone=True),
    _SystemJobSpec("battuta-spark-explore-evening", "battuta-spark-explore-evening", "cos", "spark-explore", "30 18 * * *", owner_timezone=True),
)


def _matches_system_spec(job: JobRecord, spec: _SystemJobSpec, owner_timezone: str) -> bool:
    return (
        job.id == spec.id
        and job.name == spec.name
        and job.system_owned is True
        and job.target_role == spec.target_role
        and job.project == spec.project
        and job.drill_id == spec.drill_id
        and job.params == {}
        and isinstance(job.schedule, CronSchedule)
        and job.schedule.expr == spec.cron_expr
        and job.schedule.timezone == (owner_timezone if spec.owner_timezone else None)
        and job.delivery == "queue"
        and job.catchup_policy == "none"
        and job.status in ("active", "paused")
    )


async def reconcile_system_jobs(
    store: HeraldStore,
    *,
    now_utc: datetime | None = None,
    owner_timezone: str | None = None,
) -> list[tuple[str, str]]:
    """Idempotently create system-owned jobs and raise on ownership conflicts."""
    now = now_utc or datetime.now(timezone.utc)
    outcomes: list[tuple[str, str]] = []
    owner_timezone = owner_timezone or os.environ.get("HERALD_OWNER_TIMEZONE") or DEFAULT_OWNER_TIMEZONE
    try:
        ZoneInfo(owner_timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise HeraldError("invalid_config", "HERALD_OWNER_TIMEZONE must be a valid IANA timezone") from None

    for spec in SYSTEM_JOBS:
        by_id = await store.get_job(spec.id)
        by_name = await store.get_job_by_name(spec.name)

        if (by_id is None) != (by_name is None) or (
            by_id is not None and by_name is not None and by_id.id != by_name.id
        ):
            raise HeraldError(
                "ownership_conflict",
                f"System job {spec.id!r} ownership conflict: existing record uses conflicting id/name",
            )

        if by_id is None:
            req = JobCreate(
                name=spec.name,
                target_role=spec.target_role,
                project=spec.project,
                drill_id=spec.drill_id,
                schedule=CronSchedule(type="cron", expr=spec.cron_expr, timezone=owner_timezone if spec.owner_timezone else None),
            )
            await store.create_job(
                req,
                now_utc=now,
                system_owned=True,
                explicit_id=spec.id,
            )
            outcomes.append((spec.id, "created"))
            continue

        if not _matches_system_spec(by_id, spec, owner_timezone):
            raise HeraldError(
                "ownership_conflict",
                f"System job {spec.id!r} ownership conflict: existing job does not match system spec",
            )
        outcomes.append((spec.id, "unchanged"))

    return outcomes


async def _sync_local_drills(
    settings: Settings,
    zip_paths: tuple[Path, ...],
    drill_id: str | None,
    preserve_existing: bool = False,
) -> list[DrillInfo]:
    registry = DrillRegistry(settings.drills_dir, uv_bin=settings.uv_bin)
    collected: dict[str, DrillInfo] = {}
    if zip_paths:
        for zip_path in zip_paths:
            for info in await registry.sync_drills(
                zip_path=zip_path, drill_id=drill_id, preserve_existing=preserve_existing
            ):
                collected[info.drill_id] = info
    else:
        for info in await registry.sync_drills(drill_id=drill_id):
            collected[info.drill_id] = info
    return [collected[key] for key in sorted(collected)]


def _notify_running_daemon(settings: Settings, drill_id: str | None) -> bool:
    url = f"http://{settings.host}:{settings.port}/internal/drills/sync"
    payload = {"drill_id": drill_id} if drill_id is not None else {}
    try:
        with httpx.Client(trust_env=False, timeout=30.0) as client:
            response = client.post(url, json=payload)
    except httpx.ConnectError:
        return False
    except httpx.HTTPError as exc:
        raise click.ClickException(f"Failed to contact Herald daemon: {exc}") from exc

    if response.status_code >= 400:
        raise click.ClickException(
            f"Herald daemon returned HTTP {response.status_code} on drill sync: {response.text}"
        )
    return True


@click.group()
def main() -> None:
    """Battuta Herald host-local scheduler and drill daemon CLI."""


@main.command()
@click.option("--host", default=None, help="Bind host (defaults to HERALD_HOST / 127.0.0.1)")
@click.option("--port", type=int, default=None, help="Bind port (defaults to HERALD_PORT / 8905)")
def serve(host: str | None, port: int | None) -> None:
    """Run the local Herald Streamable HTTP MCP server and scheduler daemon."""
    os.umask(0o077)
    try:
        settings = Settings.from_env()
    except HeraldError as exc:
        raise click.ClickException(f"{exc.code}: {exc.message}") from exc
    if host is not None:
        settings = dataclasses.replace(settings, host=host)
    if port is not None:
        settings = dataclasses.replace(settings, port=port)
    uvicorn.run(build_app(settings), host=settings.host, port=settings.port, access_log=False)


@main.command("sync-drill")
@click.option(
    "--zip",
    "zip_paths",
    multiple=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Drill zip archive to unpack and prepare (repeatable).",
)
@click.option("--drill-id", default=None, help="Optional single drill_id to prepare/sync.")
@click.option(
    "--preserve-existing",
    is_flag=True,
    default=False,
    help="Release install: skip archive drills whose directory already exists, without touching them.",
)
def sync_drill_cmd(zip_paths: tuple[Path, ...], drill_id: str | None, preserve_existing: bool) -> None:
    """Unpack/prepare drills on disk and hot-register them if the daemon is running."""
    try:
        settings = Settings.from_env()
        synced = asyncio.run(_sync_local_drills(settings, zip_paths, drill_id, preserve_existing))
    except HeraldError as exc:
        raise click.ClickException(f"{exc.code}: {exc.message}") from exc

    invalid = [p for p in synced if p.status == "invalid"]
    for info in synced:
        detail = f" ({'; '.join(info.errors)})" if info.errors else ""
        click.echo(f"{info.drill_id}: {info.status}{detail}")

    if invalid:
        names = ", ".join(p.drill_id for p in invalid)
        raise click.ClickException(f"Drill preparation failed for: {names}")

    if preserve_existing:
        # A full daemon sync would re-prepare preserved drills, so notify only what was installed.
        notified = [_notify_running_daemon(settings, info.drill_id) for info in synced]
        if any(notified):
            click.echo("Hot-registered drills with running Herald daemon.")
        else:
            click.echo("Herald daemon is not running; drills prepared on disk.")
    elif _notify_running_daemon(settings, drill_id):
        click.echo("Hot-registered drills with running Herald daemon.")
    else:
        click.echo("Herald daemon is not running; drills prepared on disk.")


@main.command("reconcile-system-jobs")
def reconcile_system_jobs_cmd() -> None:
    """Idempotently reconcile system-owned Herald jobs with ownership checks."""
    async def _run() -> list[tuple[str, str]]:
        settings = Settings.from_env()
        store = HeraldStore(settings.db_path)
        await store.init()
        try:
            return await reconcile_system_jobs(store, owner_timezone=settings.owner_timezone)
        finally:
            await store.close()

    try:
        outcomes = asyncio.run(_run())
    except HeraldError as exc:
        raise click.ClickException(f"{exc.code}: {exc.message}") from exc

    for job_id, action in outcomes:
        click.echo(f"{job_id}: {action}")
