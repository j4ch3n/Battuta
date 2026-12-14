"""Async SQLite persistence for Herald jobs, runs, drill state, and failure alerts."""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

import aiosqlite
from pydantic import TypeAdapter

from battuta_herald.config import HeraldError
from battuta_herald.schedule_math import compute_next_run_utc
from battuta_herald.schemas import (
    DecisionResult,
    JobCreate,
    JobRecord,
    JobStatus,
    JobUpdate,
    OnceSchedule,
    RunRecord,
    RunStatus,
    ScheduleSpec,
    TargetRole,
)

_SCHEDULE_ADAPTER: TypeAdapter[ScheduleSpec] = TypeAdapter(ScheduleSpec)

ONCE_COMPLETED_RETENTION_DAYS = 5
ONCE_CANCELLED_RETENTION_DAYS = 10
CRON_COMPLETED_RETENTION_DAYS = 5
CRON_CANCELLED_RETENTION_DAYS = 10
INTERVAL_COMPLETED_RETENTION_DAYS = 5
INTERVAL_CANCELLED_RETENTION_DAYS = 10

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    target_role TEXT NOT NULL,
    project TEXT NOT NULL,
    drill_id TEXT NOT NULL,
    params_json TEXT NOT NULL,
    schedule_json TEXT NOT NULL,
    delivery TEXT NOT NULL,
    timeout_seconds INTEGER NOT NULL,
    catchup_policy TEXT NOT NULL,
    idempotency_key TEXT,
    status TEXT NOT NULL,
    system_owned INTEGER NOT NULL DEFAULT 0,
    run_count INTEGER NOT NULL DEFAULT 0,
    skip_next INTEGER NOT NULL DEFAULT 0,
    paused_until TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    next_run_at TEXT,
    last_run_at TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_role_idempotency
    ON jobs(target_role, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_jobs_due
    ON jobs(status, next_run_at);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    drill_id TEXT NOT NULL,
    target_role TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    pid INTEGER,
    pgid INTEGER,
    dry_run INTEGER NOT NULL DEFAULT 0,
    notify INTEGER,
    objective TEXT,
    message TEXT,
    data_json TEXT,
    decision_json TEXT,
    error_code TEXT,
    error_message TEXT,
    log_path TEXT
);

CREATE INDEX IF NOT EXISTS idx_runs_job_started
    ON runs(job_id, started_at DESC);

CREATE INDEX IF NOT EXISTS idx_runs_status
    ON runs(status);

CREATE TABLE IF NOT EXISTS job_state (
    job_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (job_id, key)
);

CREATE TABLE IF NOT EXISTS failure_alerts (
    job_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    last_alerted_at TEXT NOT NULL,
    suppressed_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (job_id, fingerprint)
);

CREATE TRIGGER IF NOT EXISTS delete_job_records AFTER DELETE ON jobs
BEGIN
    DELETE FROM runs WHERE job_id = OLD.id;
    DELETE FROM job_state WHERE job_id = OLD.id;
    DELETE FROM failure_alerts WHERE job_id = OLD.id;
END;
"""


def _to_utc(dt: datetime, label: str = "timestamp") -> datetime:
    if dt.tzinfo is None:
        raise HeraldError("invalid_timestamp", f"{label} must be timezone-aware")
    return dt.astimezone(timezone.utc)


def _to_utc_iso(dt: datetime, label: str = "timestamp") -> str:
    # Fixed-width microseconds preserve exact lexicographical ordering in SQLite.
    return _to_utc(dt, label).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _from_utc_iso(raw: str | None) -> datetime | None:
    if raw is None:
        return None
    return datetime.fromisoformat(raw).astimezone(timezone.utc)


def _serialize_schedule(schedule: ScheduleSpec) -> str:
    normalized: ScheduleSpec = schedule
    if isinstance(schedule, OnceSchedule) and schedule.run_at is not None:
        normalized = OnceSchedule(type="once", run_at=schedule.run_at.astimezone(timezone.utc))
    return json.dumps(normalized.model_dump(mode="json"))


class HeraldStore:
    """Async SQLite repository for Herald state."""

    def __init__(self, db_path: Path, *, default_tz: str | None = None) -> None:
        self.db_path = db_path
        self.default_tz = default_tz
        self._conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()

    def _require_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise HeraldError("store_not_initialized", "HeraldStore.init() must be called before use")
        return self._conn

    def _chmod_db_files(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(f"{self.db_path}{suffix}")
            if candidate.exists():
                os.chmod(candidate, 0o600)

    async def init(self) -> None:
        """Open SQLite connection, enable WAL mode, create tables, and set 0600 permissions."""
        async with self._write_lock:
            if self._conn is not None:
                return
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            if not self.db_path.exists():
                fd = os.open(self.db_path, os.O_CREAT | os.O_RDWR, 0o600)
                os.close(fd)
            conn = await aiosqlite.connect(self.db_path)
            conn.row_factory = aiosqlite.Row
            try:
                await conn.execute("PRAGMA journal_mode=WAL")
                await conn.execute("PRAGMA synchronous=NORMAL")
                await conn.execute("PRAGMA busy_timeout=5000")
                await conn.executescript(_SCHEMA_SQL)
                async with conn.execute("PRAGMA table_info(jobs)") as cur:
                    cols = {row["name"] for row in await cur.fetchall()}
                if "skip_next" not in cols:
                    await conn.execute("ALTER TABLE jobs ADD COLUMN skip_next INTEGER NOT NULL DEFAULT 0")
                if "paused_until" not in cols:
                    await conn.execute("ALTER TABLE jobs ADD COLUMN paused_until TEXT")
                await conn.commit()
            except Exception:
                await conn.close()
                raise
            self._conn = conn
            self._chmod_db_files()

    async def close(self) -> None:
        """Close the SQLite connection if open."""
        async with self._write_lock:
            if self._conn is not None:
                await self._conn.close()
                self._conn = None

    @staticmethod
    def _row_to_job(row: aiosqlite.Row) -> JobRecord:
        schedule = _SCHEDULE_ADAPTER.validate_json(row["schedule_json"])
        created_at = _from_utc_iso(row["created_at"])
        updated_at = _from_utc_iso(row["updated_at"])
        assert created_at is not None and updated_at is not None
        return JobRecord(
            id=row["id"],
            name=row["name"],
            target_role=row["target_role"],
            project=row["project"],
            drill_id=row["drill_id"],
            params=json.loads(row["params_json"]),
            schedule=schedule,
            delivery=row["delivery"],
            timeout_seconds=row["timeout_seconds"],
            catchup_policy=row["catchup_policy"],
            idempotency_key=row["idempotency_key"],
            status=row["status"],
            system_owned=bool(row["system_owned"]),
            run_count=row["run_count"],
            skip_next=row["skip_next"],
            paused_until=_from_utc_iso(row["paused_until"]),
            created_at=created_at,
            updated_at=updated_at,
            next_run_at=_from_utc_iso(row["next_run_at"]),
            last_run_at=_from_utc_iso(row["last_run_at"]),
        )

    @staticmethod
    def _row_to_run(row: aiosqlite.Row) -> RunRecord:
        started_at = _from_utc_iso(row["started_at"])
        assert started_at is not None
        decision = (
            DecisionResult.model_validate_json(row["decision_json"])
            if row["decision_json"] is not None
            else None
        )
        data = json.loads(row["data_json"]) if row["data_json"] is not None else None
        notify = None if row["notify"] is None else bool(row["notify"])
        return RunRecord(
            id=row["id"],
            job_id=row["job_id"],
            drill_id=row["drill_id"],
            target_role=row["target_role"],
            status=row["status"],
            started_at=started_at,
            finished_at=_from_utc_iso(row["finished_at"]),
            pid=row["pid"],
            pgid=row["pgid"],
            dry_run=bool(row["dry_run"]),
            notify=notify,
            objective=row["objective"],
            message=row["message"],
            data=data,
            decision=decision,
            error_code=row["error_code"],
            error_message=row["error_message"],
            log_path=row["log_path"],
        )

    async def get_job(self, job_id: str) -> JobRecord | None:
        """Fetch a job by primary ID."""
        conn = self._require_conn()
        async with conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)) as cur:
            row = await cur.fetchone()
        return self._row_to_job(row) if row is not None else None

    async def get_job_by_name(self, name: str) -> JobRecord | None:
        """Fetch a job by unique name."""
        conn = self._require_conn()
        async with conn.execute("SELECT * FROM jobs WHERE name = ?", (name,)) as cur:
            row = await cur.fetchone()
        return self._row_to_job(row) if row is not None else None

    async def _get_job_by_idempotency(self, target_role: TargetRole, key: str) -> JobRecord | None:
        conn = self._require_conn()
        async with conn.execute(
            "SELECT * FROM jobs WHERE target_role = ? AND idempotency_key = ?",
            (target_role, key),
        ) as cur:
            row = await cur.fetchone()
        return self._row_to_job(row) if row is not None else None

    async def prune_expired_jobs(self, now_utc: datetime) -> None:
        """Remove terminal jobs and their dependent rows in one atomic statement."""
        now = _to_utc(now_utc)

        def cutoff(days: int) -> str:
            return _to_utc_iso(now - timedelta(days=days))

        async with self._write_lock:
            conn = self._require_conn()
            try:
                await conn.execute(
                    """
                    DELETE FROM jobs
                    WHERE status IN ('completed', 'cancelled')
                      AND updated_at <= CASE json_extract(schedule_json, '$.type') || '_' || status
                        WHEN 'once_completed' THEN :once_completed
                        WHEN 'once_cancelled' THEN :once_cancelled
                        WHEN 'cron_completed' THEN :cron_completed
                        WHEN 'cron_cancelled' THEN :cron_cancelled
                        WHEN 'interval_completed' THEN :interval_completed
                        WHEN 'interval_cancelled' THEN :interval_cancelled
                      END
                      AND NOT EXISTS (
                          SELECT 1 FROM runs WHERE job_id = jobs.id AND status = 'running'
                      )
                    """,
                    {
                        "once_completed": cutoff(ONCE_COMPLETED_RETENTION_DAYS),
                        "once_cancelled": cutoff(ONCE_CANCELLED_RETENTION_DAYS),
                        "cron_completed": cutoff(CRON_COMPLETED_RETENTION_DAYS),
                        "cron_cancelled": cutoff(CRON_CANCELLED_RETENTION_DAYS),
                        "interval_completed": cutoff(INTERVAL_COMPLETED_RETENTION_DAYS),
                        "interval_cancelled": cutoff(INTERVAL_CANCELLED_RETENTION_DAYS),
                    },
                )
                await conn.commit()
            except BaseException:
                await conn.rollback()
                raise

    async def list_jobs(
        self,
        target_role: TargetRole | None = None,
        status: JobStatus | None = None,
    ) -> list[JobRecord]:
        """List jobs optionally filtered by `target_role` and `status`."""
        conn = self._require_conn()
        clauses: list[str] = []
        params: list[Any] = []
        if target_role is not None:
            clauses.append("target_role = ?")
            params.append(target_role)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM jobs {where} ORDER BY created_at ASC, rowid ASC"
        async with conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
        return [self._row_to_job(r) for r in rows]

    async def create_job(
        self,
        req: JobCreate,
        *,
        now_utc: datetime,
        system_owned: bool = False,
        explicit_id: str | None = None,
    ) -> tuple[JobRecord, Literal["created", "updated", "skipped"]]:
        """Create a job, or upsert/skip when `(target_role, idempotency_key)` already exists."""
        async with self._write_lock:
            return await self._create_job_locked(
                req,
                now_utc=now_utc,
                system_owned=system_owned,
                explicit_id=explicit_id,
            )

    async def _create_job_locked(
        self,
        req: JobCreate,
        *,
        now_utc: datetime,
        system_owned: bool = False,
        explicit_id: str | None = None,
    ) -> tuple[JobRecord, Literal["created", "updated", "skipped"]]:
        conn = self._require_conn()
        now = _to_utc(now_utc, "now_utc")
        now_iso = _to_utc_iso(now)

        if req.idempotency_key is not None:
            existing = await self._get_job_by_idempotency(req.target_role, req.idempotency_key)
            if existing is not None:
                if existing.system_owned and not system_owned:
                    raise HeraldError(
                        "system_owned_protected",
                        f"Job {existing.name!r} is system-owned and cannot be overwritten",
                    )
                if existing.status in ("completed", "cancelled"):
                    return existing, "skipped"

                new_status: JobStatus = "active" if req.enabled else "paused"
                next_run = (
                    compute_next_run_utc(req.schedule, now, default_tz=self.default_tz)
                    if new_status == "active"
                    else None
                )
                try:
                    await conn.execute(
                        """
                        UPDATE jobs
                        SET name = ?, project = ?, drill_id = ?, params_json = ?,
                            schedule_json = ?, delivery = ?, timeout_seconds = ?,
                            catchup_policy = ?, status = ?, system_owned = ?,
                            updated_at = ?, next_run_at = ?
                        WHERE id = ?
                        """,
                        (
                            req.name,
                            req.project,
                            req.drill_id,
                            json.dumps(req.params),
                            _serialize_schedule(req.schedule),
                            req.delivery,
                            req.timeout_seconds,
                            req.catchup_policy,
                            new_status,
                            int(system_owned or existing.system_owned),
                            now_iso,
                            _to_utc_iso(next_run) if next_run is not None else None,
                            existing.id,
                        ),
                    )
                    await conn.commit()
                except aiosqlite.IntegrityError as exc:
                    raise HeraldError("job_conflict", f"Job name {req.name!r} conflicts with an existing job") from exc
                updated = await self.get_job(existing.id)
                assert updated is not None
                return updated, "updated"

        by_name = await self.get_job_by_name(req.name)
        if by_name is not None:
            if by_name.system_owned and not system_owned:
                raise HeraldError(
                    "system_owned_protected",
                    f"Job {req.name!r} is system-owned and cannot be overwritten",
                )
            raise HeraldError("job_exists", f"Job with name {req.name!r} already exists")

        job_id = explicit_id or uuid.uuid4().hex
        status: JobStatus = "active" if req.enabled else "paused"
        next_run = (
            compute_next_run_utc(req.schedule, now, default_tz=self.default_tz)
            if status == "active"
            else None
        )
        try:
            await conn.execute(
                """
                INSERT INTO jobs (
                    id, name, target_role, project, drill_id, params_json,
                    schedule_json, delivery, timeout_seconds, catchup_policy,
                    idempotency_key, status, system_owned, run_count,
                    created_at, updated_at, next_run_at, last_run_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, NULL)
                """,
                (
                    job_id,
                    req.name,
                    req.target_role,
                    req.project,
                    req.drill_id,
                    json.dumps(req.params),
                    _serialize_schedule(req.schedule),
                    req.delivery,
                    req.timeout_seconds,
                    req.catchup_policy,
                    req.idempotency_key,
                    status,
                    int(system_owned),
                    now_iso,
                    now_iso,
                    _to_utc_iso(next_run) if next_run is not None else None,
                ),
            )
            await conn.commit()
        except aiosqlite.IntegrityError as exc:
            raise HeraldError("job_exists", f"Job {job_id!r} ({req.name!r}) already exists") from exc

        created = await self.get_job(job_id)
        assert created is not None
        return created, "created"

    async def update_job(
        self,
        job_id: str,
        patch: JobUpdate,
        *,
        now_utc: datetime,
        allow_system: bool = False,
    ) -> JobRecord:
        """Apply partial updates to an active or paused job and recompute `next_run_at`."""
        async with self._write_lock:
            return await self._update_job_locked(
                job_id,
                patch,
                now_utc=now_utc,
                allow_system=allow_system,
            )

    async def _update_job_locked(
        self,
        job_id: str,
        patch: JobUpdate,
        *,
        now_utc: datetime,
        allow_system: bool = False,
    ) -> JobRecord:
        conn = self._require_conn()
        now = _to_utc(now_utc, "now_utc")
        existing = await self.get_job(job_id)
        if existing is None:
            raise HeraldError("job_not_found", f"Job {job_id!r} not found")
        if existing.status in ("completed", "cancelled"):
            raise HeraldError("invalid_job_state", f"Cannot update {existing.status} job {job_id!r}")
        if existing.system_owned and not allow_system:
            allowed_system_fields = {"enabled", "skip_next", "paused_until"}
            non_pause = {
                field_name
                for field_name in patch.model_fields_set
                if field_name not in allowed_system_fields and getattr(patch, field_name) is not None
            }
            if non_pause:
                raise HeraldError(
                    "system_owned_protected",
                    f"Job {existing.name!r} is system-owned and cannot be modified",
                )

        new_target_role = patch.target_role if patch.target_role is not None else existing.target_role
        new_project = patch.project if patch.project is not None else existing.project
        new_params = patch.params if patch.params is not None else existing.params
        new_schedule = patch.schedule if patch.schedule is not None else existing.schedule
        new_delivery = patch.delivery if patch.delivery is not None else existing.delivery
        new_timeout = patch.timeout_seconds if patch.timeout_seconds is not None else existing.timeout_seconds
        new_catchup = patch.catchup_policy if patch.catchup_policy is not None else existing.catchup_policy
        new_skip_next = (
            patch.skip_next
            if "skip_next" in patch.model_fields_set and patch.skip_next is not None
            else existing.skip_next
        )
        new_paused_until = (
            _to_utc(patch.paused_until, "paused_until")
            if "paused_until" in patch.model_fields_set and patch.paused_until is not None
            else (None if "paused_until" in patch.model_fields_set else existing.paused_until)
        )

        if patch.enabled is False:
            new_status: JobStatus = "paused"
            new_next_run: datetime | None = None
        elif patch.enabled is True:
            new_status = "active"
            new_next_run = compute_next_run_utc(new_schedule, now, default_tz=self.default_tz)
        else:
            new_status = existing.status
            if new_status == "active" and patch.schedule is not None:
                new_next_run = compute_next_run_utc(new_schedule, now, default_tz=self.default_tz)
            else:
                new_next_run = existing.next_run_at

        try:
            await conn.execute(
                """
                UPDATE jobs
                SET target_role = ?, project = ?, params_json = ?, schedule_json = ?,
                    delivery = ?, timeout_seconds = ?, catchup_policy = ?,
                    status = ?, skip_next = ?, paused_until = ?,
                    updated_at = ?, next_run_at = ?
                WHERE id = ?
                """,
                (
                    new_target_role,
                    new_project,
                    json.dumps(new_params),
                    _serialize_schedule(new_schedule),
                    new_delivery,
                    new_timeout,
                    new_catchup,
                    new_status,
                    new_skip_next,
                    _to_utc_iso(new_paused_until) if new_paused_until is not None else None,
                    _to_utc_iso(now),
                    _to_utc_iso(new_next_run) if new_next_run is not None else None,
                    job_id,
                ),
            )
            await conn.commit()
        except aiosqlite.IntegrityError as exc:
            raise HeraldError("job_conflict", "Job update conflicts with an existing idempotency key") from exc

        updated = await self.get_job(job_id)
        assert updated is not None
        return updated

    async def cancel_job(
        self,
        job_id: str,
        *,
        now_utc: datetime | None = None,
        allow_system: bool = False,
    ) -> JobRecord:
        """Cancel a job unless it is `system_owned` and `allow_system` is False."""
        async with self._write_lock:
            conn = self._require_conn()
            existing = await self.get_job(job_id)
            if existing is None:
                raise HeraldError("job_not_found", f"Job {job_id!r} not found")
            if existing.system_owned and not allow_system:
                raise HeraldError(
                    "system_owned_protected",
                    f"Job {existing.name!r} is system-owned and cannot be cancelled",
                )
            now = _to_utc(now_utc or datetime.now(timezone.utc), "now_utc")
            await conn.execute(
                "UPDATE jobs SET status = 'cancelled', next_run_at = NULL, updated_at = ? WHERE id = ?",
                (_to_utc_iso(now), job_id),
            )
            await conn.commit()
            updated = await self.get_job(job_id)
            assert updated is not None
            return updated

    async def mark_job_completed(
        self,
        job_id: str,
        *,
        now_utc: datetime | None = None,
    ) -> None:
        """Transition a job to `completed` and clear `next_run_at`."""
        async with self._write_lock:
            conn = self._require_conn()
            now = _to_utc(now_utc or datetime.now(timezone.utc), "now_utc")
            cur = await conn.execute(
                "UPDATE jobs SET status = 'completed', next_run_at = NULL, updated_at = ? WHERE id = ?",
                (_to_utc_iso(now), job_id),
            )
            await conn.commit()
            if cur.rowcount == 0:
                raise HeraldError("job_not_found", f"Job {job_id!r} not found")

    async def due_jobs(self, now_utc: datetime) -> list[JobRecord]:
        """Return active jobs whose `next_run_at` is at or before `now_utc`."""
        conn = self._require_conn()
        now_iso = _to_utc_iso(now_utc, "now_utc")
        async with conn.execute(
            """
            SELECT * FROM jobs
            WHERE status = 'active' AND next_run_at IS NOT NULL AND next_run_at <= ?
            ORDER BY next_run_at ASC, rowid ASC
            """,
            (now_iso,),
        ) as cur:
            rows = await cur.fetchall()
        return [self._row_to_job(r) for r in rows]

    async def advance_next_run(
        self,
        job_id: str,
        next_run_utc: datetime | None,
        run_count: int,
        *,
        last_run_at: datetime | None = None,
        now_utc: datetime | None = None,
        skip_next: int | None = None,
        clear_paused_until: bool = False,
    ) -> None:
        """Update `next_run_at`, `run_count`, and optional `last_run_at`/`skip_next`/`paused_until`."""
        async with self._write_lock:
            conn = self._require_conn()
            now_iso = _to_utc_iso(now_utc or datetime.now(timezone.utc), "now_utc")
            next_iso = _to_utc_iso(next_run_utc, "next_run_utc") if next_run_utc is not None else None
            last_iso = _to_utc_iso(last_run_at, "last_run_at") if last_run_at is not None else None

            sets = ["next_run_at = ?", "run_count = ?", "updated_at = ?"]
            params: list[Any] = [next_iso, run_count, now_iso]
            if last_iso is not None:
                sets.append("last_run_at = ?")
                params.append(last_iso)
            if skip_next is not None:
                sets.append("skip_next = ?")
                params.append(max(0, skip_next))
            if clear_paused_until:
                sets.append("paused_until = NULL")
            params.append(job_id)

            cur = await conn.execute(
                f"UPDATE jobs SET {', '.join(sets)} WHERE id = ?",
                tuple(params),
            )
            await conn.commit()
            if cur.rowcount == 0:
                raise HeraldError("job_not_found", f"Job {job_id!r} not found")

    async def create_run(
        self,
        job_id: str,
        drill_id: str,
        target_role: TargetRole,
        *,
        started_at: datetime | None = None,
        status: RunStatus = "running",
        dry_run: bool = False,
        pid: int | None = None,
        pgid: int | None = None,
        log_path: str | None = None,
        explicit_id: str | None = None,
        is_test: bool = False,
    ) -> RunRecord:
        """Persist a new drill run record."""
        async with self._write_lock:
            conn = self._require_conn()
            run_id = explicit_id or uuid.uuid4().hex
            started_iso = _to_utc_iso(started_at or datetime.now(timezone.utc), "started_at")
            try:
                cursor = await conn.execute(
                    """
                    INSERT INTO runs (
                        id, job_id, drill_id, target_role, status, started_at,
                        pid, pgid, dry_run, log_path
                    ) SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    WHERE ? OR EXISTS (SELECT 1 FROM jobs WHERE id = ?)
                    """,
                    (
                        run_id,
                        job_id,
                        drill_id,
                        target_role,
                        status,
                        started_iso,
                        pid,
                        pgid,
                        int(dry_run),
                        log_path,
                        is_test,
                        job_id,
                    ),
                )
                await conn.commit()
            except aiosqlite.IntegrityError as exc:
                raise HeraldError("run_exists", f"Run {run_id!r} already exists") from exc
            if cursor.rowcount == 0:
                raise HeraldError("job_not_found", f"Job {job_id!r} not found")
            created = await self.get_run(run_id)
            assert created is not None
            return created

    async def finish_run(
        self,
        run_id: str,
        *,
        status: RunStatus,
        finished_at: datetime | None = None,
        notify: bool | None = None,
        objective: str | None = None,
        message: str | None = None,
        data: dict[str, Any] | None = None,
        decision: DecisionResult | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        log_path: str | None = None,
        pid: int | None = None,
        pgid: int | None = None,
    ) -> RunRecord:
        """Finalize a run record with its terminal status, outputs, or error details."""
        async with self._write_lock:
            conn = self._require_conn()
            finished_iso = _to_utc_iso(finished_at or datetime.now(timezone.utc), "finished_at")
            notify_int = None if notify is None else int(notify)
            data_json = json.dumps(data) if data is not None else None
            decision_json = decision.model_dump_json() if decision is not None else None

            cur = await conn.execute(
                """
                UPDATE runs
                SET status = ?,
                    finished_at = ?,
                    notify = ?,
                    objective = ?,
                    message = ?,
                    data_json = ?,
                    decision_json = ?,
                    error_code = ?,
                    error_message = ?,
                    log_path = COALESCE(?, log_path),
                    pid = COALESCE(?, pid),
                    pgid = COALESCE(?, pgid)
                WHERE id = ?
                """,
                (
                    status,
                    finished_iso,
                    notify_int,
                    objective,
                    message,
                    data_json,
                    decision_json,
                    error_code,
                    error_message,
                    log_path,
                    pid,
                    pgid,
                    run_id,
                ),
            )
            await conn.commit()
            if cur.rowcount == 0:
                raise HeraldError("run_not_found", f"Run {run_id!r} not found")
            updated = await self.get_run(run_id)
            assert updated is not None
            return updated

    async def get_run(self, run_id: str) -> RunRecord | None:
        """Fetch a run by ID."""
        conn = self._require_conn()
        async with conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)) as cur:
            row = await cur.fetchone()
        return self._row_to_run(row) if row is not None else None

    async def list_runs(
        self,
        job_id: str | None = None,
        status: RunStatus | None = None,
        limit: int = 50,
    ) -> list[RunRecord]:
        """List recent runs ordered newest-first."""
        conn = self._require_conn()
        clauses: list[str] = []
        params: list[Any] = []
        if job_id is not None:
            clauses.append("job_id = ?")
            params.append(job_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        sql = f"SELECT * FROM runs {where} ORDER BY started_at DESC, rowid DESC LIMIT ?"
        async with conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
        return [self._row_to_run(r) for r in rows]

    async def state_get(self, job_id: str, key: str, default: Any = None) -> Any:
        """Read JSON state for `(job_id, key)`, returning `default` if absent."""
        conn = self._require_conn()
        async with conn.execute(
            "SELECT value_json FROM job_state WHERE job_id = ? AND key = ?",
            (job_id, key),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return default
        return json.loads(row["value_json"])

    async def state_set(
        self,
        job_id: str,
        key: str,
        value: Any,
        *,
        now_utc: datetime | None = None,
    ) -> None:
        """Upsert JSON-serializable state for `(job_id, key)`."""
        try:
            payload = json.dumps(value)
        except TypeError as exc:
            raise HeraldError("invalid_state", f"State value for {key!r} is not JSON-serializable") from exc
        now_iso = _to_utc_iso(now_utc or datetime.now(timezone.utc), "now_utc")
        async with self._write_lock:
            conn = self._require_conn()
            await conn.execute(
                """
                INSERT INTO job_state (job_id, key, value_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(job_id, key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (job_id, key, payload, now_iso),
            )
            await conn.commit()

    async def state_delete(self, job_id: str, key: str) -> bool:
        """Delete `(job_id, key)` from `job_state`, returning whether a row was removed."""
        async with self._write_lock:
            conn = self._require_conn()
            cur = await conn.execute(
                "DELETE FROM job_state WHERE job_id = ? AND key = ?",
                (job_id, key),
            )
            await conn.commit()
            return cur.rowcount > 0

    async def should_alert_failure(
        self,
        job_id: str,
        fingerprint: str,
        now_utc: datetime,
        cooldown_seconds: int,
    ) -> bool:
        """Return True and record alert timestamp if outside cooldown; otherwise throttle."""
        now = _to_utc(now_utc, "now_utc")
        now_iso = _to_utc_iso(now)
        async with self._write_lock:
            conn = self._require_conn()

            async with conn.execute(
                "SELECT last_alerted_at FROM failure_alerts WHERE job_id = ? AND fingerprint = ?",
                (job_id, fingerprint),
            ) as cur:
                row = await cur.fetchone()

            if row is None:
                cursor = await conn.execute(
                    """
                    INSERT INTO failure_alerts (job_id, fingerprint, last_alerted_at, suppressed_count)
                    SELECT id, ?, ?, 0 FROM jobs WHERE id = ?
                    """,
                    (fingerprint, now_iso, job_id),
                )
                await conn.commit()
                return cursor.rowcount == 1

            last_at = _from_utc_iso(row["last_alerted_at"])
            assert last_at is not None
            elapsed = (now - last_at).total_seconds()
            if cooldown_seconds <= 0 or elapsed >= cooldown_seconds:
                await conn.execute(
                    """
                    UPDATE failure_alerts
                    SET last_alerted_at = ?, suppressed_count = 0
                    WHERE job_id = ? AND fingerprint = ?
                    """,
                    (now_iso, job_id, fingerprint),
                )
                await conn.commit()
                return True

            await conn.execute(
                """
                UPDATE failure_alerts
                SET suppressed_count = suppressed_count + 1
                WHERE job_id = ? AND fingerprint = ?
                """,
                (job_id, fingerprint),
            )
            await conn.commit()
            return False

    async def clear_failure_alerts(self, job_id: str) -> None:
        """Clear all throttled failure alert records for `job_id` after a successful run."""
        async with self._write_lock:
            conn = self._require_conn()
            await conn.execute("DELETE FROM failure_alerts WHERE job_id = ?", (job_id,))
            await conn.commit()
