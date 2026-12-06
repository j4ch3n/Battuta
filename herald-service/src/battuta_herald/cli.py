"""Click CLI for Battuta Herald (`serve`, `sync-plugin`, `reconcile-system-jobs`)."""

from __future__ import annotations

import asyncio
import dataclasses
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import click
import httpx
import uvicorn

from battuta_herald.config import HeraldError, Settings
from battuta_herald.plugins import PluginInfo, PluginRegistry
from battuta_herald.schemas import CronSchedule, JobCreate, JobRecord, TargetRole
from battuta_herald.server import build_app
from battuta_herald.store import HeraldStore


@dataclass(frozen=True)
class _SystemJobSpec:
    id: str
    name: str
    target_role: TargetRole
    plugin_id: str
    cron_expr: str
    project: str = "battuta"


SYSTEM_JOBS: tuple[_SystemJobSpec, ...] = (
    _SystemJobSpec(
        id="battuta-memory-dream",
        name="battuta-memory-dream",
        target_role="cos",
        plugin_id="nightly-memory-dream",
        cron_expr="30 5 * * *",
    ),
    _SystemJobSpec(
        id="battuta-cos-stance-weekly",
        name="battuta-cos-stance-weekly",
        target_role="cos",
        plugin_id="weekly-cos-stance",
        cron_expr="15 6 * * 1",
    ),
)


def _matches_system_spec(job: JobRecord, spec: _SystemJobSpec) -> bool:
    return (
        job.id == spec.id
        and job.name == spec.name
        and job.system_owned is True
        and job.target_role == spec.target_role
        and job.project == spec.project
        and job.plugin_id == spec.plugin_id
        and job.params == {}
        and isinstance(job.schedule, CronSchedule)
        and job.schedule.expr == spec.cron_expr
        and job.schedule.timezone is None
        and job.delivery == "queue"
        and job.catchup_policy == "none"
        and job.status in ("active", "paused")
    )


async def reconcile_system_jobs(
    store: HeraldStore,
    *,
    now_utc: datetime | None = None,
) -> list[tuple[str, str]]:
    """Idempotently create system-owned jobs and raise on ownership conflicts."""
    now = now_utc or datetime.now(timezone.utc)
    outcomes: list[tuple[str, str]] = []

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
                plugin_id=spec.plugin_id,
                schedule=CronSchedule(type="cron", expr=spec.cron_expr),
            )
            await store.create_job(
                req,
                now_utc=now,
                system_owned=True,
                explicit_id=spec.id,
            )
            outcomes.append((spec.id, "created"))
            continue

        if not _matches_system_spec(by_id, spec):
            raise HeraldError(
                "ownership_conflict",
                f"System job {spec.id!r} ownership conflict: existing job does not match system spec",
            )
        outcomes.append((spec.id, "unchanged"))

    return outcomes


async def _sync_local_plugins(
    settings: Settings,
    zip_paths: tuple[Path, ...],
    plugin_id: str | None,
) -> list[PluginInfo]:
    registry = PluginRegistry(settings.plugins_dir, uv_bin=settings.uv_bin)
    collected: dict[str, PluginInfo] = {}
    if zip_paths:
        for zip_path in zip_paths:
            for info in await registry.sync_plugins(zip_path=zip_path, plugin_id=plugin_id):
                collected[info.plugin_id] = info
    else:
        for info in await registry.sync_plugins(plugin_id=plugin_id):
            collected[info.plugin_id] = info
    return [collected[key] for key in sorted(collected)]


def _notify_running_daemon(settings: Settings, plugin_id: str | None) -> bool:
    url = f"http://{settings.host}:{settings.port}/internal/plugins/sync"
    payload = {"plugin_id": plugin_id} if plugin_id is not None else {}
    try:
        with httpx.Client(trust_env=False, timeout=30.0) as client:
            response = client.post(url, json=payload)
    except httpx.ConnectError:
        return False
    except httpx.HTTPError as exc:
        raise click.ClickException(f"Failed to contact Herald daemon: {exc}") from exc

    if response.status_code >= 400:
        raise click.ClickException(
            f"Herald daemon returned HTTP {response.status_code} on plugin sync: {response.text}"
        )
    return True


@click.group()
def main() -> None:
    """Battuta Herald host-local scheduler and plugin daemon CLI."""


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


@main.command("sync-plugin")
@click.option(
    "--zip",
    "zip_paths",
    multiple=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Plugin zip archive to unpack and prepare (repeatable).",
)
@click.option("--plugin-id", default=None, help="Optional single plugin_id to prepare/sync.")
def sync_plugin_cmd(zip_paths: tuple[Path, ...], plugin_id: str | None) -> None:
    """Unpack/prepare plugins on disk and hot-register them if the daemon is running."""
    try:
        settings = Settings.from_env()
        synced = asyncio.run(_sync_local_plugins(settings, zip_paths, plugin_id))
    except HeraldError as exc:
        raise click.ClickException(f"{exc.code}: {exc.message}") from exc

    invalid = [p for p in synced if p.status == "invalid"]
    for info in synced:
        detail = f" ({'; '.join(info.errors)})" if info.errors else ""
        click.echo(f"{info.plugin_id}: {info.status}{detail}")

    if invalid:
        names = ", ".join(p.plugin_id for p in invalid)
        raise click.ClickException(f"Plugin preparation failed for: {names}")

    if _notify_running_daemon(settings, plugin_id):
        click.echo("Hot-registered plugins with running Herald daemon.")
    else:
        click.echo("Herald daemon is not running; plugins prepared on disk.")


@main.command("reconcile-system-jobs")
def reconcile_system_jobs_cmd() -> None:
    """Idempotently reconcile system-owned Herald jobs with ownership checks."""
    async def _run() -> list[tuple[str, str]]:
        settings = Settings.from_env()
        store = HeraldStore(settings.db_path)
        await store.init()
        try:
            return await reconcile_system_jobs(store)
        finally:
            await store.close()

    try:
        outcomes = asyncio.run(_run())
    except HeraldError as exc:
        raise click.ClickException(f"{exc.code}: {exc.message}") from exc

    for job_id, action in outcomes:
        click.echo(f"{job_id}: {action}")
