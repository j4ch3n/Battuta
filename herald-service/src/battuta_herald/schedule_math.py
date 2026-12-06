"""Timezone-aware schedule math returning UTC fire instants."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import CroniterBadDateError, croniter

from battuta_herald.config import HeraldError
from battuta_herald.schemas import CronSchedule, IntervalSchedule, OnceSchedule, ScheduleSpec


def _ensure_utc(dt: datetime, label: str) -> datetime:
    if dt.tzinfo is None:
        raise HeraldError("invalid_timestamp", f"{label} must be timezone-aware")
    return dt.astimezone(timezone.utc)


def _resolve_host_tz() -> tzinfo:
    candidates: list[str] = []
    env_tz = os.environ.get("TZ")
    if env_tz:
        cleaned = env_tz.lstrip(":")
        candidates.append(cleaned.split("zoneinfo/", 1)[1] if "zoneinfo/" in cleaned else cleaned)
    localtime_path = os.path.realpath("/etc/localtime")
    if "zoneinfo/" in localtime_path:
        candidates.append(localtime_path.split("zoneinfo/", 1)[1])

    for name in candidates:
        try:
            return ZoneInfo(name)
        except ZoneInfoNotFoundError:
            continue
    return datetime.now().astimezone().tzinfo or timezone.utc


def _resolve_tz(tz_name: str | None) -> tzinfo:
    if tz_name is None:
        return _resolve_host_tz()
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise HeraldError("invalid_timezone", f"Unknown IANA timezone: {tz_name}") from exc


def compute_next_run_utc(
    schedule: ScheduleSpec,
    after_utc: datetime,
    default_tz: str | None = None,
) -> datetime | None:
    """Compute the next UTC trigger instant for `schedule` after `after_utc`."""
    base_utc = _ensure_utc(after_utc, "after_utc")

    if isinstance(schedule, CronSchedule):
        tz = _resolve_tz(schedule.timezone or default_tz)
        after_local = base_utc.astimezone(tz)
        try:
            next_local = croniter(schedule.expr, after_local).get_next(datetime)
        except CroniterBadDateError:
            return None
        return next_local.astimezone(timezone.utc)

    if isinstance(schedule, IntervalSchedule):
        return base_utc + timedelta(seconds=schedule.seconds)

    if isinstance(schedule, OnceSchedule):
        if schedule.run_at is not None:
            return schedule.run_at.astimezone(timezone.utc)
        delay = schedule.delay_seconds if schedule.delay_seconds is not None else 0
        return base_utc + timedelta(seconds=delay)

    raise HeraldError("invalid_schedule", f"Unsupported schedule type: {type(schedule).__name__}")
