"""Unified drill execution pipeline, run-token auth, and background scheduler."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from battuta_herald.config import HeraldError, Settings
from battuta_herald.assessment import AssessmentClient
from battuta_herald.decision import DecisionClient
from battuta_herald.logging_setup import configure_daemon_logger
from battuta_herald.mail import AgentMailClient
from battuta_herald.drills import DrillInfo, DrillRegistry
from battuta_herald.runner import SubprocessOutcome, SubprocessRunner
from battuta_herald.schedule_math import compute_next_run_utc
from battuta_herald.schemas import (
    PROMPT_COMPLETION_PARAM,
    CompletionContext,
    CompletionKind,
    DecisionResult,
    DeliveryMode,
    IntervalSchedule,
    InvokeResult,
    JobRecord,
    OnceSchedule,
    DrillKind,
    RunRecord,
    RunStatus,
    TargetRole,
    parse_completion,
)
from battuta_herald.store import HeraldStore


@dataclass(frozen=True)
class RunContext:
    """Authenticated metadata associated with an active subprocess run token."""

    run_id: str
    job_id: str
    target_role: TargetRole
    dry_run: bool


@dataclass(frozen=True)
class _RunTokenEntry:
    context: RunContext
    token: str


@dataclass(frozen=True)
class _ExecutionDetails:
    run: RunRecord
    drill_kind: DrillKind | None
    invoke_result: InvokeResult | None
    would_send: dict[str, Any] | None
    stdout: str
    stderr: str


def _format_header(job: JobRecord, run_id: str, kind: DrillKind | str) -> str:
    return (
        f"[Herald job={job.name} id={job.id} run={run_id} "
        f"drill={job.drill_id} kind={kind}]"
    )


def _compact_json(value: dict[str, Any]) -> str:
    """Typed-context text. Compact (no indent whitespace) to spend the least of the mail body
    cap (`MAX_BODY_LENGTH` UTF-16 units); `ensure_ascii=False` matches the legacy `data` text, so
    non-ASCII stays literal instead of expanding to `\\uXXXX` escapes."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _completion_mail(
    *,
    kind: CompletionKind,
    default_objective: str,
    message: str | None = None,
    objective: str | None = None,
    context: CompletionContext | None = None,
    lead: str | None = None,
) -> tuple[str, str]:
    """Map one checked completion to the existing mail `(objective, body content)`.

    `message` keeps the default objective label and delivers the message text. `command`
    delivers its own objective; the body is the optional `lead` (a rendered prompt) followed by
    `context`, with structured context serialized once as compact JSON.
    """
    if kind == "message":
        return default_objective, message or ""
    context_text = _compact_json(context) if isinstance(context, dict) else context
    parts = [part for part in (lead, context_text) if part and part.strip()]
    return objective or default_objective, "\n".join(parts)


def _format_script_content(result: InvokeResult) -> str:
    if result.message is not None and result.message.strip():
        return result.message
    if result.data is not None:
        return json.dumps(result.data, ensure_ascii=False, indent=2, default=str)
    if result.objective is not None and result.objective.strip():
        return result.objective
    return "Drill requested notification."


class HeraldEngine:
    """Orchestrates Herald scheduling, unified drill execution, and delivery."""

    def __init__(
        self,
        settings: Settings,
        store: HeraldStore,
        drills: DrillRegistry,
        runner: SubprocessRunner,
        decision: DecisionClient,
        mail: AgentMailClient,
        *,
        tick_seconds: float = 1.0,
        misfire_grace_seconds: float | None = None,
        callback_url: str | None = None,
        clock: Callable[[], datetime] | None = None,
        assessment: AssessmentClient | None = None,
    ) -> None:
        if tick_seconds <= 0:
            raise HeraldError("invalid_config", "tick_seconds must be positive")
        self.settings = settings
        self.store = store
        self.drills = drills
        self.runner = runner
        self.decision = decision
        self.assessment = assessment
        self.mail = mail
        self.callback_url = callback_url or f"http://{settings.host}:{settings.port}"

        self._tick_seconds = float(tick_seconds)
        self._misfire_grace_seconds = (
            float(misfire_grace_seconds)
            if misfire_grace_seconds is not None
            else max(self._tick_seconds * 2.0, 5.0)
        )
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._logger = logging.getLogger("battuta_herald.daemon")

        self._run_tokens: dict[str, _RunTokenEntry] = {}
        self._active_tasks: set[asyncio.Task[Any]] = set()
        self._executing_job_ids: set[str] = set()
        self._stop_event = asyncio.Event()
        self._ticker_task: asyncio.Task[None] | None = None

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None:
            return now.replace(tzinfo=timezone.utc)
        return now.astimezone(timezone.utc)

    def register_run_token(
        self,
        run_id: str,
        job_id: str,
        target_role: TargetRole,
        dry_run: bool,
    ) -> str:
        """Issue and record a fresh per-run bearer token for subprocess callbacks."""
        token = secrets.token_urlsafe(32)
        ctx = RunContext(
            run_id=run_id,
            job_id=job_id,
            target_role=target_role,
            dry_run=dry_run,
        )
        self._run_tokens[run_id] = _RunTokenEntry(context=ctx, token=token)
        return token

    def verify_run_token(self, run_id: str, token: str) -> RunContext:
        """Validate `token` for `run_id` in constant time and return `RunContext`."""
        entry = self._run_tokens.get(run_id)
        if entry is None or not token or not secrets.compare_digest(entry.token, token):
            raise HeraldError("unauthorized_run_token", "Invalid or expired run token")
        return entry.context

    def find_run_token(self, token: str) -> RunContext | None:
        """Return the `RunContext` of the live run token equal to `token`, or None if there is none.

        A token that was revoked (its run finished) or never issued is not live. In-memory only.
        """
        for run_id in list(self._run_tokens):
            try:
                return self.verify_run_token(run_id, token)
            except HeraldError:
                continue
        return None

    def _revoke_run_token(self, run_id: str) -> None:
        self._run_tokens.pop(run_id, None)

    async def start(self) -> None:
        """Initialize storage, recover locks/runs, sync drills, and start scheduler."""
        if self._ticker_task is not None and not self._ticker_task.done():
            return
        self._logger = configure_daemon_logger(self.settings.drills_dir)
        await self.store.init()
        recovered = await self.runner.recover_on_startup(self.store)
        if recovered:
            self._logger.info("Recovered %d run(s) on startup: %s", len(recovered), recovered)
        await self.drills.sync_drills()
        self._stop_event.clear()
        self._ticker_task = asyncio.create_task(
            self._scheduler_loop(),
            name="herald-scheduler-loop",
        )

    async def stop(self) -> None:
        """Stop the scheduler loop, cancel active tasks, and shut down subprocesses."""
        self._stop_event.set()
        if self._ticker_task is not None:
            self._ticker_task.cancel()
            await asyncio.gather(self._ticker_task, return_exceptions=True)
            self._ticker_task = None

        pending = [t for t in self._active_tasks if not t.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

        await self.runner.shutdown_all()

    async def _scheduler_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.tick_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                self._logger.exception("Scheduler tick failed")
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._tick_seconds)
            except TimeoutError:
                continue

    async def tick_once(
        self, now_utc: datetime | None = None
    ) -> list[asyncio.Task[RunRecord | None]]:
        """Evaluate due jobs once at `now_utc`, advance schedules, and spawn runs."""
        now = now_utc if now_utc is not None else self._now()
        due = await self.store.due_jobs(now)
        spawned: list[asyncio.Task[RunRecord | None]] = []

        for job in due:
            if job.id in self._executing_job_ids:
                continue
            if self.runner.locks.inspect(job.id).state == "alive":
                continue

            clear_pause = False
            if job.paused_until is not None:
                if now < job.paused_until:
                    if isinstance(job.schedule, OnceSchedule):
                        await self.store.mark_job_completed(job.id, now_utc=now)
                    else:
                        resume_after = job.paused_until - timedelta(microseconds=1)
                        next_run = compute_next_run_utc(
                            job.schedule, resume_after, default_tz=self.store.default_tz
                        )
                        if next_run is None:
                            await self.store.mark_job_completed(job.id, now_utc=now)
                        else:
                            await self.store.advance_next_run(
                                job.id, next_run, run_count=job.run_count, now_utc=now
                            )
                    continue
                clear_pause = True

            overdue_seconds = (
                (now - job.next_run_at).total_seconds() if job.next_run_at is not None else 0.0
            )
            is_missed = overdue_seconds > self._misfire_grace_seconds
            if is_missed and job.catchup_policy == "none":
                await self._skip_missed_job(job, now)
                continue

            if job.skip_next > 0:
                next_run = self._compute_next_fire(job, now, job.run_count)
                if next_run is None:
                    await self.store.mark_job_completed(job.id, now_utc=now)
                else:
                    await self.store.advance_next_run(
                        job.id,
                        next_run,
                        run_count=job.run_count,
                        now_utc=now,
                        skip_next=job.skip_next - 1,
                        clear_paused_until=clear_pause,
                    )
                continue

            new_run_count = job.run_count + 1
            next_run = self._compute_next_fire(job, now, new_run_count)
            await self.store.advance_next_run(
                job.id,
                next_run,
                run_count=new_run_count,
                last_run_at=now,
                now_utc=now,
                clear_paused_until=clear_pause,
            )
            updated_job = await self.store.get_job(job.id)
            if updated_job is None or updated_job.status != "active":
                continue

            self._executing_job_ids.add(job.id)
            task = asyncio.create_task(
                self._run_scheduled_job(updated_job),
                name=f"herald-job-{job.id}",
            )
            self._active_tasks.add(task)
            task.add_done_callback(self._active_tasks.discard)
            spawned.append(task)

        return spawned

    async def _skip_missed_job(self, job: JobRecord, now: datetime) -> None:
        if isinstance(job.schedule, OnceSchedule):
            await self.store.mark_job_completed(job.id, now_utc=now)
            return
        next_run = compute_next_run_utc(job.schedule, now, default_tz=self.store.default_tz)
        if next_run is None:
            await self.store.mark_job_completed(job.id, now_utc=now)
            return
        await self.store.advance_next_run(
            job.id,
            next_run,
            run_count=job.run_count,
            now_utc=now,
        )

    def _compute_next_fire(
        self,
        job: JobRecord,
        now: datetime,
        new_run_count: int,
    ) -> datetime | None:
        if isinstance(job.schedule, OnceSchedule):
            return None
        if (
            isinstance(job.schedule, IntervalSchedule)
            and job.schedule.max_runs is not None
            and new_run_count >= job.schedule.max_runs
        ):
            return None
        return compute_next_run_utc(job.schedule, now, default_tz=self.store.default_tz)

    async def _run_scheduled_job(self, job: JobRecord) -> RunRecord | None:
        try:
            return await self.execute_job(job, dry_run=False)
        except asyncio.CancelledError:
            raise
        except Exception:
            self._logger.exception("Unhandled error executing scheduled job=%s", job.id)
            return None
        finally:
            self._executing_job_ids.discard(job.id)

    async def execute_job(self, job: JobRecord, *, dry_run: bool = False) -> RunRecord:
        """Run `job` through the unified script -> prompt/decision -> mail pipeline."""
        details = await self._execute_pipeline(job, dry_run=dry_run, is_test=False)
        return details.run

    async def test_drill(
        self,
        drill_id: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_seconds: int = 60,
        dry_run: bool = True,
        target_role: TargetRole = "cos",
        project: str = "battuta",
    ) -> dict[str, Any]:
        """Run a drill through the unified pipeline on a synthetic non-scheduled job."""
        drill = self.drills.get_drill(drill_id)
        if drill is None:
            raise HeraldError("drill_not_found", f"Drill {drill_id!r} not found")
        if drill.status != "ready" or drill.kind is None:
            raise HeraldError(
                "drill_not_ready",
                f"Drill {drill_id!r} is not ready (status={drill.status})",
            )
        if timeout_seconds <= 0 or timeout_seconds > self.settings.max_timeout_seconds:
            raise HeraldError(
                "invalid_config",
                f"timeout_seconds must be in 1..{self.settings.max_timeout_seconds}",
            )

        now = self._now()
        synthetic_job = JobRecord(
            id=f"test-{uuid.uuid4().hex[:12]}",
            name=f"test-{drill_id}",
            target_role=target_role,
            project=project,
            drill_id=drill_id,
            params=dict(params or {}),
            schedule=OnceSchedule(type="once", delay_seconds=0),
            delivery="queue",
            timeout_seconds=timeout_seconds,
            catchup_policy="none",
            status="active",
            system_owned=False,
            run_count=0,
            created_at=now,
            updated_at=now,
            next_run_at=None,
            last_run_at=None,
        )
        details = await self._execute_pipeline(synthetic_job, dry_run=dry_run, is_test=True)
        run = details.run
        return {
            "drill_id": drill_id,
            "kind": details.drill_kind,
            "run_id": run.id,
            "status": run.status,
            "dry_run": dry_run,
            "notify": bool(run.notify) if run.notify is not None else False,
            "would_send": details.would_send,
            "result": (
                details.invoke_result.model_dump(mode="json")
                if details.invoke_result is not None
                else None
            ),
            "decision": (
                run.decision.model_dump(mode="json") if run.decision is not None else None
            ),
            "stdout": details.stdout,
            "stderr": details.stderr,
            "error_code": run.error_code,
            "error_message": run.error_message,
        }

    async def _execute_pipeline(
        self,
        job: JobRecord,
        *,
        dry_run: bool,
        is_test: bool,
    ) -> _ExecutionDetails:
        started_at = self._now()
        run = await self.store.create_run(
            job.id,
            job.drill_id,
            job.target_role,
            started_at=started_at,
            status="running",
            dry_run=dry_run,
            is_test=is_test,
        )
        drill = self.drills.get_drill(job.drill_id)
        if drill is None or drill.status != "ready" or drill.kind is None:
            code = "drill_not_found" if drill is None else "drill_not_ready"
            msg = (
                f"Drill {job.drill_id!r} not found"
                if drill is None
                else f"Drill {job.drill_id!r} is not ready (status={drill.status})"
            )
            failed_run = await self._record_and_alert_failure(
                job,
                run.id,
                drill_kind=drill.kind if drill is not None else None,
                run_status="failed",
                error_code=code,
                error_message=msg,
                dry_run=dry_run,
                is_test=is_test,
            )
            return _ExecutionDetails(failed_run, drill.kind if drill else None, None, None, "", "")

        kind = drill.kind
        invoke_result: InvokeResult | None = None
        outcome: SubprocessOutcome | None = None
        run_finished = False

        try:
            # Stage 1: optional script subprocess
            if kind == "prompt":
                invoke_result = InvokeResult(status="ok", notify=True, data=dict(job.params))
            else:
                outcome = await self._run_script_stage(job, drill, run.id, dry_run=dry_run)
                if outcome.exit_status == "skipped_locked":
                    skipped = await self.store.finish_run(
                        run.id,
                        status="skipped_locked",
                        finished_at=self._now(),
                        error_code=outcome.error_code or "job_locked",
                        error_message=outcome.error_message,
                        log_path=outcome.log_path,
                    )
                    run_finished = True
                    return _ExecutionDetails(
                        skipped, kind, None, None, outcome.stdout, outcome.stderr
                    )
                if outcome.exit_status == "killed":
                    killed = await self.store.finish_run(
                        run.id,
                        status="killed",
                        finished_at=self._now(),
                        error_code=outcome.error_code or "killed",
                        error_message=outcome.error_message,
                        log_path=outcome.log_path,
                        pid=outcome.pid,
                        pgid=outcome.pgid,
                    )
                    run_finished = True
                    return _ExecutionDetails(
                        killed, kind, None, None, outcome.stdout, outcome.stderr
                    )
                if outcome.exit_status in ("failed", "timed_out"):
                    failed = await self._record_and_alert_failure(
                        job,
                        run.id,
                        drill_kind=kind,
                        run_status=outcome.exit_status,
                        error_code=outcome.error_code or "subprocess_failed",
                        error_message=outcome.error_message or "Drill subprocess failed",
                        dry_run=dry_run,
                        is_test=is_test,
                        pid=outcome.pid,
                        pgid=outcome.pgid,
                        log_path=outcome.log_path,
                    )
                    run_finished = True
                    return _ExecutionDetails(
                        failed, kind, None, None, outcome.stdout, outcome.stderr
                    )

                assert outcome.result is not None
                invoke_result = outcome.result
                if invoke_result.status == "error":
                    failed = await self._record_and_alert_failure(
                        job,
                        run.id,
                        drill_kind=kind,
                        run_status="failed",
                        error_code=invoke_result.error_code or "drill_error",
                        error_message=(
                            invoke_result.message
                            or f"Drill {drill.drill_id!r} reported status='error'"
                        ),
                        dry_run=dry_run,
                        is_test=is_test,
                        invoke_result=invoke_result,
                        pid=outcome.pid,
                        pgid=outcome.pgid,
                        log_path=outcome.log_path,
                    )
                    run_finished = True
                    return _ExecutionDetails(
                        failed, kind, invoke_result, None, outcome.stdout, outcome.stderr
                    )

            stdout_text = outcome.stdout if outcome is not None else ""
            stderr_text = outcome.stderr if outcome is not None else ""
            pid = outcome.pid if outcome is not None else None
            pgid = outcome.pgid if outcome is not None else None
            log_path = outcome.log_path if outcome is not None else None

            # Stage 2: optional prompt / Decision stage
            stage2 = await self._run_prompt_decision_stage(
                job,
                drill,
                invoke_result,
                run.id,
            )
            if isinstance(stage2, tuple) and stage2[0] == "error":
                _, err_code, err_msg = stage2
                failed = await self._record_and_alert_failure(
                    job,
                    run.id,
                    drill_kind=kind,
                    run_status="failed",
                    error_code=err_code,
                    error_message=err_msg,
                    dry_run=dry_run,
                    is_test=is_test,
                    invoke_result=invoke_result,
                    pid=pid,
                    pgid=pgid,
                    log_path=log_path,
                )
                run_finished = True
                return _ExecutionDetails(
                    failed, kind, invoke_result, None, stdout_text, stderr_text
                )

            should_notify, decision_result, objective, content, run_message = stage2  # type: ignore[misc]

            # Stage 3: agent-mail delivery & completion
            would_send: dict[str, Any] | None = None
            if should_notify:
                header = _format_header(job, run.id, kind)
                body = f"{header}\n{content}" if content else header
                effective_delivery: DeliveryMode = invoke_result.delivery or job.delivery
                would_send = {
                    "recipient_role": job.target_role,
                    "project": job.project,
                    "objective": objective,
                    "body": body,
                    "delivery": effective_delivery,
                }
                if not dry_run:
                    try:
                        await self.mail.send(
                            job.target_role,
                            project=job.project,
                            objective=objective,
                            body=body,
                            delivery=effective_delivery,
                        )
                    except Exception as exc:
                        err_code = exc.code if isinstance(exc, HeraldError) else "mail_failed"
                        err_msg = (
                            exc.message
                            if isinstance(exc, HeraldError)
                            else f"{type(exc).__name__}: {exc}"
                        )
                        failed = await self.store.finish_run(
                            run.id,
                            status="failed",
                            finished_at=self._now(),
                            notify=should_notify,
                            objective=objective,
                            message=run_message,
                            data=invoke_result.data,
                            decision=decision_result,
                            error_code=err_code,
                            error_message=err_msg,
                            pid=pid,
                            pgid=pgid,
                            log_path=log_path,
                        )
                        run_finished = True
                        return _ExecutionDetails(
                            failed, kind, invoke_result, would_send, stdout_text, stderr_text
                        )

            finished = await self.store.finish_run(
                run.id,
                status="succeeded",
                finished_at=self._now(),
                notify=should_notify,
                objective=objective if should_notify else invoke_result.objective,
                message=run_message,
                data=invoke_result.data,
                decision=decision_result,
                pid=pid,
                pgid=pgid,
                log_path=log_path,
            )
            run_finished = True

            if not dry_run and not is_test:
                # Spark drills keep the cooldown across successes, so a flapping CoS cannot re-alert.
                if not job.drill_id.startswith("spark-"):
                    await self.store.clear_failure_alerts(job.id)
                await self._maybe_mark_completed(job, invoke_result)

            return _ExecutionDetails(
                finished, kind, invoke_result, would_send, stdout_text, stderr_text
            )
        except asyncio.CancelledError:
            if not run_finished:
                current = await self.store.get_run(run.id)
                if current is not None and current.status == "running":
                    await self.store.finish_run(
                        run.id,
                        status="killed",
                        finished_at=self._now(),
                        error_code="killed",
                        error_message="Job execution cancelled during shutdown",
                    )
            raise
        except Exception as exc:
            if run_finished:
                self._logger.exception(
                    "Post-completion error in job=%s run=%s", job.id, run.id
                )
                raise
            err_code = exc.code if isinstance(exc, HeraldError) else "unexpected_error"
            err_msg = (
                exc.message if isinstance(exc, HeraldError) else f"{type(exc).__name__}: {exc}"
            )
            failed = await self._record_and_alert_failure(
                job,
                run.id,
                drill_kind=kind,
                run_status="failed",
                error_code=err_code,
                error_message=err_msg,
                dry_run=dry_run,
                is_test=is_test,
                invoke_result=invoke_result,
                pid=outcome.pid if outcome is not None else None,
                pgid=outcome.pgid if outcome is not None else None,
                log_path=outcome.log_path if outcome is not None else None,
            )
            run_finished = True
            return _ExecutionDetails(
                failed,
                kind,
                invoke_result,
                None,
                outcome.stdout if outcome is not None else "",
                outcome.stderr if outcome is not None else "",
            )

    async def _run_script_stage(
        self,
        job: JobRecord,
        drill: DrillInfo,
        run_id: str,
        *,
        dry_run: bool,
    ) -> SubprocessOutcome:
        run_token = self.register_run_token(run_id, job.id, job.target_role, dry_run)
        timeout = min(job.timeout_seconds, self.settings.max_timeout_seconds)
        try:
            return await self.runner.run_drill(
                drill,
                job_id=job.id,
                run_id=run_id,
                params=dict(job.params),
                timeout_seconds=timeout,
                callback_url=self.callback_url,
                run_token=run_token,
                dry_run=dry_run,
            )
        finally:
            self._revoke_run_token(run_id)

    async def _run_prompt_decision_stage(
        self,
        job: JobRecord,
        drill: DrillInfo,
        invoke_result: InvokeResult,
        run_id: str,
    ) -> tuple[bool, DecisionResult | None, str, str, str | None] | tuple[str, str, str]:
        kind = drill.kind
        if kind == "prompt":
            try:
                rendered = self.drills.render_prompt(drill.drill_id, dict(job.params))
            except HeraldError as exc:
                return ("error", exc.code, exc.message)
            objective = f"Herald: {job.name} ({drill.drill_id})"
            raw_completion = job.params.get(PROMPT_COMPLETION_PARAM)
            if raw_completion is None:
                return (True, None, objective, rendered, rendered)
            try:
                completion = parse_completion(raw_completion)
            except ValueError as exc:
                return ("error", "invalid_completion", f"{PROMPT_COMPLETION_PARAM}: {exc}")
            typed_objective, content = _completion_mail(
                **completion.model_dump(), default_objective=objective, lead=rendered
            )
            return (True, None, typed_objective, content, content)

        if kind == "script":
            if not isinstance(invoke_result.notify, bool):
                return (
                    "error",
                    "invalid_drill_contract",
                    f"Script drill {drill.drill_id!r} must return boolean 'notify' on status='ok'",
                )
            if invoke_result.kind is not None and invoke_result.notify:
                typed_objective, content = _completion_mail(
                    kind=invoke_result.kind,
                    message=invoke_result.message,
                    objective=invoke_result.objective,
                    context=invoke_result.context,
                    default_objective=f"Herald: {job.name} ({drill.drill_id})",
                )
                run_message = invoke_result.message if invoke_result.kind == "message" else content
                return (True, None, typed_objective, content, run_message or None)
            objective = invoke_result.objective or f"Herald: {job.name} ({drill.drill_id})"
            content = _format_script_content(invoke_result) if invoke_result.notify else ""
            return (invoke_result.notify, None, objective, content, invoke_result.message)

    async def _record_and_alert_failure(
        self,
        job: JobRecord,
        run_id: str,
        *,
        drill_kind: DrillKind | None,
        run_status: RunStatus,
        error_code: str,
        error_message: str,
        dry_run: bool,
        is_test: bool,
        invoke_result: InvokeResult | None = None,
        pid: int | None = None,
        pgid: int | None = None,
        log_path: str | None = None,
    ) -> RunRecord:
        now = self._now()
        failed_run = await self.store.finish_run(
            run_id,
            status=run_status,
            finished_at=now,
            notify=invoke_result.notify if invoke_result is not None else None,
            objective=invoke_result.objective if invoke_result is not None else None,
            message=invoke_result.message if invoke_result is not None else None,
            data=invoke_result.data if invoke_result is not None else None,
            error_code=error_code,
            error_message=error_message,
            pid=pid,
            pgid=pgid,
            log_path=log_path,
        )

        if dry_run or is_test:
            return failed_run

        fingerprint = error_code or "unknown_error"
        should_alert = await self.store.should_alert_failure(
            job.id,
            fingerprint,
            now,
            self.settings.failure_cooldown_seconds,
        )
        if not should_alert:
            return failed_run

        header = _format_header(job, run_id, drill_kind or "unknown")
        lines = [
            header,
            f"Failure in job '{job.name}' (drill '{job.drill_id}'):",
            f"Error code: {error_code}",
            f"Error message: {error_message}",
        ]
        if log_path:
            lines.append(f"Log path: {log_path}")

        try:
            await self.mail.send(
                job.target_role,
                project=job.project,
                objective=f"Herald failure: {job.name} ({error_code})",
                body="\n".join(lines),
                delivery=job.delivery,
            )
        except Exception as exc:
            detail = exc.message if isinstance(exc, HeraldError) else f"{type(exc).__name__}: {exc}"
            self._logger.error(
                "Failed to deliver failure alert for job=%s run=%s: %s",
                job.id,
                run_id,
                detail,
            )

        return failed_run

    async def _maybe_mark_completed(self, job: JobRecord, invoke_result: InvokeResult) -> None:
        latest = await self.store.get_job(job.id)
        if latest is None or latest.status not in ("active", "paused"):
            return
        has_no_next_run = (
            isinstance(latest.schedule, OnceSchedule)
            or (
                isinstance(latest.schedule, IntervalSchedule)
                and latest.schedule.max_runs is not None
                and latest.run_count >= latest.schedule.max_runs
            )
            or (latest.status == "active" and latest.next_run_at is None)
        )
        if invoke_result.stop or has_no_next_run:
            await self.store.mark_job_completed(job.id, now_utc=self._now())
