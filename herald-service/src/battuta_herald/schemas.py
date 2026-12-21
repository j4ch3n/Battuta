"""Pydantic v2 schemas for Herald drills, schedules, jobs, and runs."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from battuta_herald.config import JOB_NAME_PATTERN, DRILL_ID_PATTERN

DrillKind = Literal["prompt", "script"]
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


class DrillManifest(BaseModel):
    """Schema for `<drill_id>/manifest.toml`."""

    model_config = ConfigDict(extra="forbid")

    kind: DrillKind
    description: str
    params_schema: dict[str, Any] = Field(default_factory=dict)
    default_enabled: bool = True


class DecisionResult(BaseModel):
    """Closed-set answer from the Gemini Decision API for one notify question."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    notify: bool
    notify_probability: float = Field(ge=0, le=1)


CompletionKind = Literal["message", "command"]
NonBlankText = Annotated[str, Field(pattern=r"\S")]
CompletionContext = str | dict[str, Any]
# Reserved job-params key: per-invocation completion input for `prompt` drills.
PROMPT_COMPLETION_PARAM = "herald_completion"


class MessageCompletion(BaseModel):
    """Completion that delivers plain message text."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["message"]
    message: NonBlankText


class CommandCompletion(BaseModel):
    """Completion that delivers an objective for the recipient, with optional context."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["command"]
    objective: NonBlankText
    context: CompletionContext | None = None


Completion = Annotated[MessageCompletion | CommandCompletion, Field(discriminator="kind")]
_COMPLETION = TypeAdapter(Completion)


def parse_completion(raw: Mapping[str, Any]) -> MessageCompletion | CommandCompletion:
    """Check kind, required fields and shape of one typed completion. This is the only check."""
    if not isinstance(raw, Mapping):
        raise ValueError("completion must be an object")
    try:
        return _COMPLETION.validate_python(dict(raw))
    except ValidationError as exc:
        raise ValueError(
            "; ".join(f"{'.'.join(map(str, e['loc'])) or 'completion'}: {e['msg']}" for e in exc.errors())
        ) from None


class InvokeResult(BaseModel):
    """Structured return contract for `async def invoke(ctx, params)`.

    `kind` selects a typed completion: `message` requires `message`; `command` requires
    `objective` and accepts `context` (text or a JSON object). Without `kind` the result is
    legacy: `message`, then `data`, then `objective` supply the notification text.
    """

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "error"] = "ok"
    notify: bool | None = None
    kind: CompletionKind | None = None
    objective: str | None = None
    message: str | None = None
    context: CompletionContext | None = None
    data: dict[str, Any] | None = None
    error_code: str | None = None
    stop: bool = False
    delivery: DeliveryMode | None = None

    @model_validator(mode="after")
    def _check_completion(self) -> InvokeResult:
        # Silent (notify=false) and error results deliver nothing, so they stay as lenient as before.
        if self.status != "ok" or self.notify is False:
            return self
        if self.kind is None:
            if self.context is not None:
                raise ValueError("context requires kind='command'")
            return self
        fields = {
            "kind": self.kind,
            "message": self.message,
            "objective": self.objective,
            "context": self.context,
        }
        parse_completion({k: v for k, v in fields.items() if v is not None})
        return self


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
    drill_id: str = Field(pattern=DRILL_ID_PATTERN.pattern)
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
    drill_id: str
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
    """Persisted Herald drill execution record with UTC timestamps."""

    model_config = ConfigDict(extra="forbid")

    id: str
    job_id: str
    drill_id: str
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
