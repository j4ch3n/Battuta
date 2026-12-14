from __future__ import annotations

import asyncio
import sqlite3
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from battuta_herald.config import HeraldError
from battuta_herald.schedule_math import compute_next_run_utc
from battuta_herald.schemas import (
    CronSchedule,
    DecisionResult,
    IntervalSchedule,
    JobCreate,
    JobUpdate,
    OnceSchedule,
    ScheduleSpec,
)
from battuta_herald.store import HeraldStore
from battuta_herald.tools import _list_jobs


@pytest.mark.parametrize(
    "schedule",
    [OnceSchedule(delay_seconds=60), CronSchedule(expr="0 9 * * *", timezone="UTC"), IntervalSchedule(seconds=60)],
    ids=["once", "cron", "interval"],
)
@pytest.mark.parametrize(("status", "days"), [("completed", 5), ("cancelled", 10)])
async def test_list_jobs_retention_cutoff(
    tmp_path: Path, schedule: ScheduleSpec, status: str, days: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = HeraldStore(tmp_path / "herald.db")
    await store.init()
    try:
        engine = MagicMock(store=store)
        ended = datetime(2026, 12, 1, 12, 30, tzinfo=timezone.utc)
        job, _ = await store.create_job(
            JobCreate(name="reminder", target_role="cos", drill_id="timed-nudge", schedule=schedule),
            now_utc=ended - timedelta(days=30),
        )
        if status == "completed":
            await store.mark_job_completed(job.id, now_utc=ended)
        else:
            await store.cancel_job(job.id, now_utc=ended)

        cutoff = ended + timedelta(days=days)
        engine._now.return_value = cutoff - timedelta(microseconds=1)
        assert len((await _list_jobs({}, engine))["jobs"]) == 1
        engine._now.return_value = cutoff
        setting = f"{schedule.type}_{status}_retention_days".upper()
        with monkeypatch.context() as patch:
            patch.setattr(f"battuta_herald.store.{setting}", days + 1)
            assert len((await _list_jobs({}, engine))["jobs"]) == 1
        assert (await _list_jobs({}, engine))["jobs"] == []
        assert await store.get_job(job.id) is None
    finally:
        await store.close()


@pytest.mark.parametrize("operation", ["run", "alert"])
async def test_retention_rejects_late_writes_after_pruning(tmp_path: Path, operation: str) -> None:
    store = HeraldStore(tmp_path / "herald.db")
    await store.init()
    try:
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        job, _ = await store.create_job(
            JobCreate(name="reminder", target_role="cos", drill_id="timed-nudge", schedule=OnceSchedule(delay_seconds=1)),
            now_utc=now,
        )
        await store.mark_job_completed(job.id, now_utc=now)
        await store.prune_expired_jobs(now + timedelta(days=5))
        if operation == "run":
            with pytest.raises(HeraldError) as exc:
                await store.create_run(job.id, job.drill_id, job.target_role)
            assert exc.value.code == "job_not_found"
        else:
            assert not await store.should_alert_failure(job.id, "late", now, 60)
    finally:
        await store.close()


async def test_filtered_retention_protects_live_jobs_and_removes_related_rows(tmp_path: Path) -> None:
    store = HeraldStore(tmp_path / "herald.db")
    await store.init()
    try:
        engine = MagicMock(store=store)
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        engine._now.return_value = now
        old = now - timedelta(days=15)
        for name in ("active", "paused", "expired"):
            job, _ = await store.create_job(
                JobCreate(
                    name=name,
                    target_role="cos",
                    drill_id="pr-watch",
                    schedule=IntervalSchedule(seconds=60),
                    enabled=name != "paused",
                ),
                now_utc=old,
            )
        run = await store.create_run(job.id, job.drill_id, job.target_role, started_at=old)
        await store.cancel_job(job.id, now_utc=old)
        await store.state_set(job.id, "cursor", 42)
        await store.should_alert_failure(job.id, "failure", now, 60)
        filters = {"target_role": "manager", "status": "active"}
        assert (await _list_jobs(filters, engine))["jobs"] == []
        assert await store.get_job(job.id) is not None
        await store.finish_run(run.id, status="failed")
        await _list_jobs(filters, engine)
        assert await store.get_job(job.id) is None
        assert await store.get_run(run.id) is None
        assert await store.state_get(job.id, "cursor") is None
        with sqlite3.connect(store.db_path) as conn:
            assert conn.execute("SELECT count(*) FROM failure_alerts").fetchone()[0] == 0
        assert [j["name"] for j in (await _list_jobs({}, engine))["jobs"]] == ["active", "paused"]
    finally:
        await store.close()


def test_cron_respects_dst_spring_forward_and_fall_back() -> None:
    # Europe/London springs forward 2026-03-29 01:00 UTC -> 02:00 BST
    sched = CronSchedule(type="cron", expr="30 5 * * *", timezone="Europe/London")
    before_dst = datetime(2026, 3, 28, 6, 0, tzinfo=timezone.utc)
    next_utc = compute_next_run_utc(sched, before_dst)
    assert next_utc == datetime(2026, 3, 29, 4, 30, tzinfo=timezone.utc)

    # Europe/London falls back 2026-10-25 01:00 UTC (02:00 BST -> 01:00 GMT)
    before_fall = datetime(2026, 10, 24, 6, 0, tzinfo=timezone.utc)
    next_fall_utc = compute_next_run_utc(sched, before_fall)
    assert next_fall_utc == datetime(2026, 10, 25, 5, 30, tzinfo=timezone.utc)

    # Ambiguous 01:30 local on fall-back day occurs in BST (00:30 UTC) first, then GMT (01:30 UTC)
    ambig_sched = CronSchedule(type="cron", expr="30 1 * * *", timezone="Europe/London")
    first_ambig = compute_next_run_utc(ambig_sched, datetime(2026, 10, 25, 0, 0, tzinfo=timezone.utc))
    assert first_ambig == datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc)
    second_ambig = compute_next_run_utc(ambig_sched, first_ambig)
    assert second_ambig == datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc)

    # Nonexistent 01:30 local on spring-forward day (2026-03-29) advances to 02:00 BST (01:00 UTC)
    gap_next = compute_next_run_utc(ambig_sched, datetime(2026, 3, 29, 0, 30, tzinfo=timezone.utc))
    assert gap_next == datetime(2026, 3, 29, 1, 0, tzinfo=timezone.utc)


def test_cron_uses_host_iana_timezone_when_timezone_and_default_tz_are_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TZ", "Europe/London")
    sched = CronSchedule(type="cron", expr="30 5 * * *")
    before_dst = datetime(2026, 3, 28, 6, 0, tzinfo=timezone.utc)
    assert compute_next_run_utc(sched, before_dst) == datetime(2026, 3, 29, 4, 30, tzinfo=timezone.utc)


def test_compute_next_run_utc_supports_default_tz_interval_and_once() -> None:
    cron_no_tz = CronSchedule(type="cron", expr="0 9 * * *")
    ny_next = compute_next_run_utc(
        cron_no_tz,
        datetime(2026, 1, 15, 13, 0, tzinfo=timezone.utc),
        default_tz="America/New_York",
    )
    assert ny_next == datetime(2026, 1, 15, 14, 0, tzinfo=timezone.utc)

    interval = IntervalSchedule(type="interval", seconds=90)
    t0 = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
    assert compute_next_run_utc(interval, t0) == t0 + timedelta(seconds=90)

    once_at = OnceSchedule(type="once", run_at="2026-12-06T15:30:00+02:00")  # type: ignore[arg-type]
    assert compute_next_run_utc(once_at, t0) == datetime(2026, 12, 6, 13, 30, tzinfo=timezone.utc)

    once_delay = OnceSchedule(type="once", delay_seconds=0)
    assert compute_next_run_utc(once_delay, t0) == t0


def test_compute_next_run_utc_rejects_naive_datetime_and_bad_default_tz() -> None:
    sched = IntervalSchedule(type="interval", seconds=60)
    with pytest.raises(HeraldError) as exc:
        compute_next_run_utc(sched, datetime(2026, 12, 6, 10, 0))
    assert exc.value.code == "invalid_timestamp"

    cron_sched = CronSchedule(type="cron", expr="0 * * * *")
    with pytest.raises(HeraldError) as tz_exc:
        compute_next_run_utc(
            cron_sched,
            datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc),
            default_tz="Mars/Olympus",
        )
    assert tz_exc.value.code == "invalid_timezone"


async def test_store_init_enforces_wal_mode_and_private_permissions(tmp_path: Path) -> None:
    db_path = tmp_path / "nested" / "herald.db"
    store = HeraldStore(db_path)
    await store.init()
    try:
        mode = stat.S_IMODE(db_path.stat().st_mode)
        assert mode == 0o600

        with sqlite3.connect(db_path) as raw:
            journal_mode = raw.execute("PRAGMA journal_mode").fetchone()[0]
            assert str(journal_mode).lower() == "wal"
    finally:
        await store.close()


async def test_store_persists_utc_iso_timestamps_and_handles_job_lifecycle(tmp_path: Path) -> None:
    db_path = tmp_path / "herald.db"
    store = HeraldStore(db_path)
    await store.init()
    try:
        t0 = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
        job, action = await store.create_job(
            JobCreate(
                name="pr-poll",
                target_role="manager",
                drill_id="pr-watch",
                params={"pr": 12},
                schedule={"type": "interval", "seconds": 60},  # type: ignore[arg-type]
            ),
            now_utc=t0,
        )
        assert action == "created"
        assert job.status == "active"
        assert job.next_run_at == t0 + timedelta(seconds=60)
        assert (await store.get_job(job.id)) == job
        assert (await store.get_job_by_name("pr-poll")) == job

        assert await store.due_jobs(t0 + timedelta(seconds=59)) == []
        due = await store.due_jobs(t0 + timedelta(seconds=60))
        assert [j.id for j in due] == [job.id]

        t1 = t0 + timedelta(seconds=61)
        await store.advance_next_run(job.id, t1 + timedelta(seconds=60), run_count=1, last_run_at=t1, now_utc=t1)
        advanced = await store.get_job(job.id)
        assert advanced is not None
        assert advanced.run_count == 1
        assert advanced.last_run_at == t1
        assert advanced.next_run_at == t1 + timedelta(seconds=60)

        paused = await store.update_job(job.id, JobUpdate(enabled=False, delivery="steer"), now_utc=t1)
        assert paused.status == "paused"
        assert paused.next_run_at is None
        assert paused.delivery == "steer"
        assert await store.list_jobs(target_role="manager", status="paused") == [paused]
        assert await store.list_jobs(target_role="cos") == []

        t2 = t1 + timedelta(minutes=5)
        resumed = await store.update_job(
            job.id,
            JobUpdate(enabled=True, schedule={"type": "interval", "seconds": 30}),  # type: ignore[arg-type]
            now_utc=t2,
        )
        assert resumed.status == "active"
        assert resumed.next_run_at == t2 + timedelta(seconds=30)

        await store.mark_job_completed(job.id, now_utc=t2 + timedelta(seconds=31))
        completed = await store.get_job(job.id)
        assert completed is not None
        assert completed.status == "completed"
        assert completed.next_run_at is None

        with sqlite3.connect(db_path) as raw:
            row = raw.execute(
                "SELECT created_at, updated_at, last_run_at FROM jobs WHERE id = ?",
                (job.id,),
            ).fetchone()
            assert row is not None
            for col in row:
                assert col.endswith("Z")
    finally:
        await store.close()


async def test_idempotency_key_upserts_active_and_skips_cancelled(tmp_path: Path) -> None:
    store = HeraldStore(tmp_path / "herald.db")
    await store.init()
    try:
        now = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
        j1, action1 = await store.create_job(
            JobCreate(
                name="nudge-1",
                target_role="cos",
                drill_id="timed-nudge",
                idempotency_key="evt-42",
                schedule={"type": "once", "run_at": "2026-12-06T13:45:00Z"},  # type: ignore[arg-type]
            ),
            now_utc=now,
        )
        assert action1 == "created"

        # Same idempotency_key on a different target_role creates an independent job.
        other_role, other_action = await store.create_job(
            JobCreate(
                name="nudge-mgr",
                target_role="manager",
                drill_id="timed-nudge",
                idempotency_key="evt-42",
                schedule={"type": "once", "run_at": "2026-12-06T13:45:00Z"},  # type: ignore[arg-type]
            ),
            now_utc=now,
        )
        assert other_action == "created"
        assert other_role.id != j1.id

        j2, action2 = await store.create_job(
            JobCreate(
                name="nudge-1",
                target_role="cos",
                drill_id="timed-nudge",
                idempotency_key="evt-42",
                params={"note": "moved"},
                schedule={"type": "once", "run_at": "2026-12-06T14:45:00Z"},  # type: ignore[arg-type]
            ),
            now_utc=now,
        )
        assert action2 == "updated" and j2.id == j1.id
        assert j2.params == {"note": "moved"}
        assert j2.next_run_at == datetime(2026, 12, 6, 14, 45, tzinfo=timezone.utc)

        await store.cancel_job(j1.id)
        j3, action3 = await store.create_job(
            JobCreate(
                name="nudge-1",
                target_role="cos",
                drill_id="timed-nudge",
                idempotency_key="evt-42",
                schedule={"type": "once", "run_at": "2026-12-06T15:45:00Z"},  # type: ignore[arg-type]
            ),
            now_utc=now,
        )
        assert action3 == "skipped" and j3.status == "cancelled"

        # Paused jobs are upserted; completed jobs are skipped.
        paused_job, paused_action = await store.create_job(
            JobCreate(
                name="nudge-paused",
                target_role="cos",
                drill_id="timed-nudge",
                idempotency_key="evt-paused",
                enabled=False,
                schedule={"type": "once", "run_at": "2026-12-06T16:00:00Z"},  # type: ignore[arg-type]
            ),
            now_utc=now,
        )
        assert paused_action == "created" and paused_job.status == "paused"

        upserted_paused, paused_upsert_action = await store.create_job(
            JobCreate(
                name="nudge-paused",
                target_role="cos",
                drill_id="timed-nudge",
                idempotency_key="evt-paused",
                params={"note": "rescheduled"},
                schedule={"type": "once", "run_at": "2026-12-06T17:00:00Z"},  # type: ignore[arg-type]
            ),
            now_utc=now,
        )
        assert paused_upsert_action == "updated"
        assert upserted_paused.id == paused_job.id
        assert upserted_paused.params == {"note": "rescheduled"}

        await store.mark_job_completed(paused_job.id, now_utc=now)
        skipped_completed, completed_action = await store.create_job(
            JobCreate(
                name="nudge-paused",
                target_role="cos",
                drill_id="timed-nudge",
                idempotency_key="evt-paused",
                schedule={"type": "once", "run_at": "2026-12-06T18:00:00Z"},  # type: ignore[arg-type]
            ),
            now_utc=now,
        )
        assert completed_action == "skipped" and skipped_completed.status == "completed"
    finally:
        await store.close()


async def test_system_owned_jobs_are_protected_from_non_system_mutations(tmp_path: Path) -> None:
    store = HeraldStore(tmp_path / "herald.db")
    await store.init()
    try:
        now = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
        sys_job, action = await store.create_job(
            JobCreate(
                name="battuta-memory-dream",
                target_role="cos",
                drill_id="nightly-memory-dream",
                idempotency_key="sys:dream",
                schedule={"type": "cron", "expr": "30 5 * * *"},  # type: ignore[arg-type]
            ),
            now_utc=now,
            system_owned=True,
            explicit_id="battuta-memory-dream",
        )
        assert action == "created"
        assert sys_job.id == "battuta-memory-dream"
        assert sys_job.system_owned is True

        with pytest.raises(HeraldError) as cancel_exc:
            await store.cancel_job(sys_job.id)
        assert cancel_exc.value.code == "system_owned_protected"

        with pytest.raises(HeraldError) as upsert_exc:
            await store.create_job(
                JobCreate(
                    name="battuta-memory-dream",
                    target_role="cos",
                    drill_id="nightly-memory-dream",
                    idempotency_key="sys:dream",
                    schedule={"type": "interval", "seconds": 60},  # type: ignore[arg-type]
                ),
                now_utc=now,
                system_owned=False,
            )
        assert upsert_exc.value.code == "system_owned_protected"

        with pytest.raises(HeraldError) as update_exc:
            await store.update_job(
                sys_job.id,
                JobUpdate(schedule={"type": "interval", "seconds": 60}),  # type: ignore[arg-type]
                now_utc=now,
            )
        assert update_exc.value.code == "system_owned_protected"

        # Operators may pause and resume system-owned jobs.
        paused = await store.update_job(sys_job.id, JobUpdate(enabled=False), now_utc=now)
        assert paused.status == "paused"
    finally:
        await store.close()


async def test_runs_and_job_state_crud(tmp_path: Path) -> None:
    store = HeraldStore(tmp_path / "herald.db")
    await store.init()
    try:
        t0 = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
        job, _ = await store.create_job(
            JobCreate(name="email", target_role="cos", drill_id="email-watch", schedule=IntervalSchedule(seconds=60)),
            now_utc=t0,
        )
        run1 = await store.create_run(
            job.id,
            "email-watch",
            "cos",
            started_at=t0,
            pid=1234,
            pgid=1234,
            log_path="/tmp/drill.log",
        )
        assert run1.status == "running"
        assert (await store.get_run(run1.id)) == run1

        decision = DecisionResult(notify=True, notify_probability=0.95)
        finished = await store.finish_run(
            run1.id,
            status="succeeded",
            finished_at=t0 + timedelta(seconds=2),
            notify=True,
            objective="Email alert",
            message="Urgent invoice",
            data={"count": 1},
            decision=decision,
        )
        assert finished.status == "succeeded"
        assert finished.decision == decision
        assert finished.data == {"count": 1}
        assert finished.pid == 1234

        run2 = await store.create_run(job.id, "email-watch", "cos", started_at=t0 + timedelta(minutes=5))
        assert [r.id for r in await store.list_runs(job_id=job.id)] == [run2.id, run1.id]
        assert [r.id for r in await store.list_runs(status="running")] == [run2.id]
        assert len(await store.list_runs(limit=1)) == 1

        assert await store.state_get("job-1", "missing", default="fallback") == "fallback"
        await store.state_set("job-1", "cursor", {"uid": 99})
        assert await store.state_get("job-1", "cursor") == {"uid": 99}
        await store.state_set("job-1", "nullable", None)
        assert await store.state_get("job-1", "nullable", default="fallback") is None
        await store.state_delete("job-1", "cursor")
        assert await store.state_get("job-1", "cursor", default="gone") == "gone"
    finally:
        await store.close()


async def test_failure_throttle_cooldown_and_reset_on_success(tmp_path: Path) -> None:
    store = HeraldStore(tmp_path / "herald.db")
    await store.init()
    try:
        t0 = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
        job, _ = await store.create_job(
            JobCreate(name="pr", target_role="cos", drill_id="pr-watch", schedule=IntervalSchedule(seconds=60)),
            now_utc=t0,
        )
        assert await store.should_alert_failure(job.id, "auth_expired", t0, cooldown_seconds=3600) is True
        assert await store.should_alert_failure(job.id, "auth_expired", t0 + timedelta(minutes=30), cooldown_seconds=3600) is False
        # Independent fingerprint alerts immediately.
        assert await store.should_alert_failure(job.id, "timeout", t0 + timedelta(minutes=31), cooldown_seconds=3600) is True
        assert await store.should_alert_failure(job.id, "auth_expired", t0 + timedelta(hours=2), cooldown_seconds=3600) is True
        await store.clear_failure_alerts(job.id)
        assert await store.should_alert_failure(job.id, "auth_expired", t0 + timedelta(hours=2, minutes=1), cooldown_seconds=3600) is True

        # Concurrent writes serialize cleanly under the store write lock.
        results = await asyncio.gather(
            *(store.should_alert_failure(job.id, "boom", t0, cooldown_seconds=3600) for _ in range(5))
        )
        assert results.count(True) == 1
        assert results.count(False) == 4

        with pytest.raises(HeraldError) as dup_run_exc:
            await store.create_run(job.id, "pr-watch", "cos", explicit_id="dup-run")
            await store.create_run(job.id, "pr-watch", "cos", explicit_id="dup-run")
        assert dup_run_exc.value.code == "run_exists"
    finally:
        await store.close()
