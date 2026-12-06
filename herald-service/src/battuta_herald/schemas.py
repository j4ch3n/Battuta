"""Pydantic v2 schemas for Herald plugins, schedules, jobs, and runs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from battuta_herald.config import JOB_NAME_PATTERN, PLUGIN_ID_PATTERN

PluginKind = Literal["prompt", "script", "script_prompt"]
TargetRole = Literal["cos", "manager"]
DeliveryMode = Literal["queue", "steer"]
CatchupPolicy = Literal["none", "latest"]
JobStatus = Literal["active", "paused", "completed", "cancelled"]
RunStatus = Literal[
    "running",
    "succeeded",
    "failed",
    "timed_out",
    "killed",
    "interrupted",
    "skipped_locked",
]


class PluginManifest(BaseModel):
    """Schema for `<plugin_id>/manifest.toml`."""

    model_config = ConfigDict(extra="forbid")

    kind: PluginKind
    description: str
    params_schema: dict[str, Any] = Field(default_factory=dict)


class DecisionResult(BaseModel):
    """Structured JSON output returned by the Gemini Decision API."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    notify: bool
    summary: str
    reason: str
    urgency: Literal["normal", "urgent"] = "normal"


class InvokeResult(BaseModel):
    """Structured return contract for `async def invoke(ctx, params)`."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "error"] = "ok"
    notify: bool | None = None
    objective: str | None = None
    message: str | None = None
    data: dict[str, Any] | None = None
    error_code: str | None = None
    stop: bool = False
    delivery: DeliveryMode | None = None


class CronSchedule(BaseModel):
    """5-field cron schedule evaluated in an IANA timezone."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["cron"] = "cron"
    expr: str
    timezone: str | None = None

    @field_validator("expr")
    @classmethod
    def _validate_expr(cls, value: str) -> str:
        fields = value.split()
        if len(fields) != 5 or not croniter.is_valid(value):
            raise ValueError("expr must be a valid 5-field cron expression")
        return " ".join(fields)

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unknown IANA timezone: {value}") from exc
        return value


class IntervalSchedule(BaseModel):
    """Fixed-interval schedule in seconds with an optional run cap."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["interval"] = "interval"
    seconds: int = Field(gt=0)
    max_runs: int | None = Field(default=None, gt=0)


class OnceSchedule(BaseModel):
    """One-shot schedule triggered by either an aware `run_at` or `delay_seconds`."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["once"] = "once"
    run_at: datetime | None = None
    delay_seconds: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _validate_trigger(self) -> OnceSchedule:
        has_run_at = self.run_at is not None
        has_delay = self.delay_seconds is not None
        if has_run_at == has_delay:
            raise ValueError("OnceSchedule requires exactly one of run_at or delay_seconds")
        if self.run_at is not None and self.run_at.tzinfo is None:
            raise ValueError("run_at must be timezone-aware")
        return self


ScheduleSpec = Annotated[
    CronSchedule | IntervalSchedule | OnceSchedule,
    Field(discriminator="type"),
]


class JobCreate(BaseModel):
    """Input payload for creating or upserting a Herald job."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=JOB_NAME_PATTERN.pattern)
    target_role: TargetRole
    project: str = Field(default="battuta", min_length=1, max_length=200)
    plugin_id: str = Field(pattern=PLUGIN_ID_PATTERN.pattern)
    params: dict[str, Any] = Field(default_factory=dict)
    schedule: ScheduleSpec
    delivery: DeliveryMode = "queue"
    timeout_seconds: int = Field(default=120, ge=5, le=900)
    catchup_policy: CatchupPolicy = "none"
    idempotency_key: str | None = None
    enabled: bool = True


class JobUpdate(BaseModel):
    """Partial update payload for an existing Herald job."""

    model_config = ConfigDict(extra="forbid")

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

    @field_validator("paused_until")
    @classmethod
    def _validate_paused_until_tz(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("paused_until must include timezone offset (ISO-8601)")
        return value.astimezone(timezone.utc) if value is not None else None


class JobRecord(BaseModel):
    """Persisted Herald job record with UTC timestamps."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    target_role: TargetRole
    project: str
    plugin_id: str
    params: dict[str, Any]
    schedule: ScheduleSpec
    delivery: DeliveryMode
    timeout_seconds: int
    catchup_policy: CatchupPolicy
    idempotency_key: str | None = None
    status: JobStatus
    system_owned: bool = False
    run_count: int = 0
    skip_next: int = Field(default=0, ge=0)
    paused_until: datetime | None = None
    created_at: datetime
    updated_at: datetime
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None


class RunRecord(BaseModel):
    """Persisted Herald plugin execution record with UTC timestamps."""

    model_config = ConfigDict(extra="forbid")

    id: str
    job_id: str
    plugin_id: str
    target_role: TargetRole
    status: RunStatus
    started_at: datetime
    finished_at: datetime | None = None
    pid: int | None = None
    pgid: int | None = None
    dry_run: bool = False
    notify: bool | None = None
    objective: str | None = None
    message: str | None = None
    data: dict[str, Any] | None = None
    decision: DecisionResult | None = None
    error_code: str | None = None
    error_message: str | None = None
    log_path: str | None = None
