from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

import pytest
from pydantic import ValidationError

from battuta_herald.config import HeraldError, Settings
from battuta_herald.logging_setup import configure_daemon_logger, get_drill_logger
from battuta_herald.schemas import (
    CronSchedule,
    DecisionResult,
    IntervalSchedule,
    InvokeResult,
    JobCreate,
    JobRecord,
    JobUpdate,
    OnceSchedule,
    DrillManifest,
    RunRecord,
)


def test_settings_defaults_and_env_overrides(tmp_path: Path) -> None:
    defaults = Settings.from_env({})
    root = Path.home() / ".battuta/herald"
    assert defaults.drills_dir == root / "drills"
    assert defaults.db_path == root / "herald.db"
    assert defaults.locks_dir == root / "locks"
    assert defaults.host == "127.0.0.1"
    assert defaults.port == 8905
    assert defaults.gemini_api_key is None
    assert defaults.supabase_url is None
    assert defaults.supabase_secret_key is None
    assert defaults.failure_cooldown_seconds == 21600
    assert defaults.max_timeout_seconds == 900
    assert defaults.uv_bin == "uv"

    overridden = Settings.from_env(
        {
            "HERALD_DRILLS_DIR": str(tmp_path / "drills"),
            "HERALD_DB_PATH": str(tmp_path / "custom.db"),
            "HERALD_LOCKS_DIR": str(tmp_path / "locks"),
            "HERALD_HOST": "localhost",
            "HERALD_PORT": "8999",
            "GEMINI_API_KEY": "secret-gemini-key",
            "SPARK_LOCAL_TOKEN": "spark-test-secret",
            "HERALD_OWNER_TIMEZONE": "America/New_York",
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_SECRET_KEY": "secret-supabase-key",
            "HERALD_FAILURE_COOLDOWN_SECONDS": "3600",
            "HERALD_MAX_TIMEOUT_SECONDS": "600",
            "HERALD_UV_BIN": "/opt/bin/uv",
        }
    )
    assert overridden.drills_dir == tmp_path / "drills"
    assert overridden.db_path == tmp_path / "custom.db"
    assert overridden.locks_dir == tmp_path / "locks"
    assert overridden.host == "localhost"
    assert overridden.port == 8999
    assert overridden.gemini_api_key == "secret-gemini-key"
    assert overridden.supabase_url == "https://example.supabase.co"
    assert overridden.supabase_secret_key == "secret-supabase-key"
    assert overridden.failure_cooldown_seconds == 3600
    assert overridden.max_timeout_seconds == 600
    assert overridden.uv_bin == "/opt/bin/uv"
    assert "secret-gemini-key" not in repr(overridden)
    assert "secret-supabase-key" not in repr(overridden)
    assert overridden.spark_local_token == "spark-test-secret"
    assert overridden.owner_timezone == "America/New_York"
    assert "spark-test-secret" not in repr(overridden)


def test_default_daemon_log_is_outside_drills(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    logger = configure_daemon_logger(Settings.from_env({}).drills_dir)
    logger.info("startup")
    assert "startup" in (tmp_path / ".battuta/herald/logs/herald.log").read_text()


def test_settings_preserves_invalid_owner_timezone() -> None:
    assert Settings.from_env({"HERALD_OWNER_TIMEZONE": "Not/A_Zone"}).owner_timezone == "Not/A_Zone"


def test_settings_owner_timezone_defaults_to_london() -> None:
    assert Settings.from_env({}).owner_timezone == "Europe/London"


def test_build_app_passes_spark_settings_to_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from battuta_herald import server

    settings = Settings.from_env({
        "HERALD_DRILLS_DIR": str(tmp_path / "drills"),
        "HERALD_DB_PATH": str(tmp_path / "herald.db"),
        "HERALD_LOCKS_DIR": str(tmp_path / "locks"),
        "SPARK_LOCAL_TOKEN": "private-test-token",
        "HERALD_OWNER_TIMEZONE": "America/New_York",
    })
    monkeypatch.setattr(server, "create_app", lambda engine: engine)
    engine = server.build_app(settings)
    assert engine.runner._spark_local_token == settings.spark_local_token
    assert engine.runner._owner_timezone == settings.owner_timezone


@pytest.mark.parametrize(
    ("env_key", "env_val"),
    [
        ("HERALD_PORT", "not-an-int"),
        ("HERALD_PORT", "0"),
        ("HERALD_PORT", "70000"),
        ("HERALD_FAILURE_COOLDOWN_SECONDS", "-1"),
        ("HERALD_MAX_TIMEOUT_SECONDS", "4"),
    ],
)
def test_settings_rejects_invalid_numeric_env(env_key: str, env_val: str) -> None:
    with pytest.raises(HeraldError) as exc:
        Settings.from_env({env_key: env_val})
    assert exc.value.code == "invalid_config"


def test_invoke_result_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        InvokeResult(status="ok", notify=True, unknown_field=1)  # type: ignore[call-arg]


def test_decision_result_is_frozen_and_forbids_extra() -> None:
    res = DecisionResult(notify=True, notify_probability=0.9)
    with pytest.raises(ValidationError):
        res.notify = False  # type: ignore[misc]
    with pytest.raises(ValidationError):
        DecisionResult(notify=False, notify_probability=0.1, extra=1)  # type: ignore[call-arg]


def test_drill_manifest_validates_kind_and_forbids_extra() -> None:
    m = DrillManifest(kind="script", description="Watch inbox")
    assert m.params_schema == {}
    with pytest.raises(ValidationError):
        DrillManifest(kind="agent", description="Unsupported")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        DrillManifest(kind="prompt", description="Ok", unexpected=True)  # type: ignore[call-arg]


def test_schedule_spec_discriminates_cron_interval_once() -> None:
    c = JobCreate(
        name="dream",
        target_role="cos",
        drill_id="nightly-memory-dream",
        schedule={"type": "cron", "expr": "30 5 * * *", "timezone": "Europe/London"},  # type: ignore[arg-type]
    )
    assert isinstance(c.schedule, CronSchedule)
    assert c.schedule.type == "cron"
    assert c.project == "battuta"
    assert c.delivery == "queue"
    assert c.timeout_seconds == 120
    assert c.catchup_policy == "none"

    interval_job = JobCreate(
        name="pr-poll",
        target_role="manager",
        drill_id="pr-watch",
        schedule={"type": "interval", "seconds": 60},  # type: ignore[arg-type]
    )
    assert isinstance(interval_job.schedule, IntervalSchedule)

    with pytest.raises(ValidationError):
        JobCreate(
            name="bad",
            target_role="worker-1",  # type: ignore[arg-type]
            drill_id="x",
            schedule={"type": "interval", "seconds": 60},  # type: ignore[arg-type]
        )


def test_once_schedule_requires_exactly_one_of_run_at_or_delay() -> None:
    with pytest.raises(ValidationError):
        OnceSchedule()
    with pytest.raises(ValidationError):
        OnceSchedule(run_at="2026-12-06T12:00:00Z", delay_seconds=60)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        OnceSchedule(run_at="2026-12-06T12:00:00")  # type: ignore[arg-type]

    by_run_at = OnceSchedule(run_at="2026-12-06T12:00:00Z")  # type: ignore[arg-type]
    assert by_run_at.run_at == datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
    by_delay = OnceSchedule(delay_seconds=300)
    assert by_delay.delay_seconds == 300


def test_cron_schedule_validates_expr_and_timezone() -> None:
    with pytest.raises(ValidationError):
        CronSchedule(expr="not a cron")
    with pytest.raises(ValidationError):
        CronSchedule(expr="30 5 * * *", timezone="Mars/Olympus_Mons")


def test_job_update_job_record_and_run_record_forbid_extra() -> None:
    patch = JobUpdate(enabled=False, delivery="steer")
    assert patch.enabled is False
    with pytest.raises(ValidationError):
        JobUpdate(unknown=1)  # type: ignore[call-arg]

    now = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
    job = JobRecord(
        id="job-1",
        name="dream",
        target_role="cos",
        project="battuta",
        drill_id="nightly-memory-dream",
        params={},
        schedule=CronSchedule(expr="30 5 * * *"),
        delivery="queue",
        timeout_seconds=120,
        catchup_policy="none",
        status="active",
        created_at=now,
        updated_at=now,
        next_run_at=now,
    )
    assert job.run_count == 0
    assert job.system_owned is False

    run = RunRecord(
        id="run-1",
        job_id="job-1",
        drill_id="nightly-memory-dream",
        target_role="cos",
        status="running",
        started_at=now,
    )
    assert run.dry_run is False


@pytest.fixture
def cleanup_herald_loggers():
    yield
    for name, logger in list(logging.Logger.manager.loggerDict.items()):
        if isinstance(logger, logging.Logger) and name.startswith("battuta_herald."):
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()


def test_loggers_use_timed_rotating_handler_under_drills_dir(
    tmp_path: Path, cleanup_herald_loggers: None
) -> None:
    daemon_log = configure_daemon_logger(tmp_path)
    drill_log = get_drill_logger(tmp_path, "pr-watch")

    handlers = [h for h in daemon_log.handlers if isinstance(h, TimedRotatingFileHandler)]
    assert len(handlers) == 1
    assert handlers[0].backupCount == 30
    assert handlers[0].when == "MIDNIGHT"
    assert handlers[0].utc is True
    assert handlers[0].formatter is not None
    assert handlers[0].formatter.converter is time.gmtime
    assert Path(handlers[0].baseFilename) == (tmp_path / "_logs" / "herald.log").resolve()

    drill_handlers = [h for h in drill_log.handlers if isinstance(h, TimedRotatingFileHandler)]
    assert len(drill_handlers) == 1
    assert drill_handlers[0].backupCount == 30
    assert drill_handlers[0].when == "MIDNIGHT"
    assert drill_handlers[0].utc is True
    assert drill_handlers[0].formatter is not None
    assert drill_handlers[0].formatter.converter is time.gmtime
    assert Path(drill_handlers[0].baseFilename) == (tmp_path / "pr-watch" / "logs" / "drill.log").resolve()

    assert (tmp_path / "_logs").is_dir()
    assert (tmp_path / "pr-watch" / "logs").is_dir()

    daemon_log.info("daemon booted")
    drill_log.info("drill invoked")
    for h in [*daemon_log.handlers, *drill_log.handlers]:
        h.flush()
    daemon_text = (tmp_path / "_logs" / "herald.log").read_text(encoding="utf-8")
    drill_text = (tmp_path / "pr-watch" / "logs" / "drill.log").read_text(encoding="utf-8")
    assert "Z INFO battuta_herald.daemon daemon booted" in daemon_text
    assert "Z INFO battuta_herald.drill.pr-watch drill invoked" in drill_text

    # Reconfiguring with a new directory replaces rather than duplicates handlers.
    second_dir = tmp_path / "second"
    daemon_log_2 = configure_daemon_logger(second_dir)
    assert isinstance(daemon_log_2, logging.Logger)
    handlers_2 = [h for h in daemon_log_2.handlers if isinstance(h, TimedRotatingFileHandler)]
    assert len(handlers_2) == 1
    assert Path(handlers_2[0].baseFilename) == (second_dir / "_logs" / "herald.log").resolve()


def test_get_drill_logger_rejects_traversal(tmp_path: Path) -> None:
    with pytest.raises(HeraldError) as exc:
        get_drill_logger(tmp_path, "../escape")
    assert exc.value.code == "invalid_drill_id"
