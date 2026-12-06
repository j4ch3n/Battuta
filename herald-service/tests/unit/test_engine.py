from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from battuta_herald.config import HeraldError, Settings
from battuta_herald.engine import HeraldEngine, RunContext
from battuta_herald.locks import ProcessLockManager
from battuta_herald.plugins import PluginInfo, PluginRegistry
from battuta_herald.runner import SubprocessOutcome, SubprocessRunner
from battuta_herald.schemas import (
    CronSchedule,
    DecisionResult,
    IntervalSchedule,
    InvokeResult,
    JobCreate,
    JobRecord,
    OnceSchedule,
)
from battuta_herald.store import HeraldStore


@pytest.fixture(autouse=True)
def cleanup_herald_loggers():
    yield
    for name, logger in list(logging.Logger.manager.loggerDict.items()):
        if isinstance(logger, logging.Logger) and name.startswith("battuta_herald."):
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()


class FakeMail:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.sent: list[dict[str, Any]] = []
        self.error = error

    async def send(
        self,
        recipient_role: str,
        *,
        project: str,
        objective: str,
        body: str | None = None,
        delivery: str = "queue",
    ) -> dict[str, Any]:
        if self.error is not None:
            raise self.error
        payload = {
            "recipient_role": recipient_role,
            "project": project,
            "objective": objective,
            "body": body,
            "delivery": delivery,
        }
        self.sent.append(payload)
        return {"ok": True}


class FakeDecision:
    def __init__(
        self,
        result: DecisionResult | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.result = result or DecisionResult(
            notify=True,
            summary="Important update",
            reason="Matched criteria",
            urgency="normal",
        )
        self.error = error

    async def decide(
        self,
        prompt: str,
        data: Any = None,
        *,
        urgency_hint: str | None = None,
    ) -> DecisionResult:
        self.calls.append({"prompt": prompt, "data": data, "urgency_hint": urgency_hint})
        if self.error is not None:
            raise self.error
        return self.result


class FakeRunner:
    def __init__(self, outcomes: list[SubprocessOutcome] | None = None) -> None:
        self.outcomes = list(outcomes or [])
        self.calls: list[dict[str, Any]] = []
        self.recover_calls = 0
        self.shutdown_calls = 0
        self.locks: Any = None
        self.on_run: Any = None

    async def run_plugin(
        self,
        plugin: PluginInfo,
        *,
        job_id: str,
        run_id: str,
        params: dict[str, Any],
        timeout_seconds: int,
        callback_url: str,
        run_token: str,
        dry_run: bool,
    ) -> SubprocessOutcome:
        self.calls.append(
            {
                "plugin_id": plugin.plugin_id,
                "job_id": job_id,
                "run_id": run_id,
                "params": params,
                "timeout_seconds": timeout_seconds,
                "callback_url": callback_url,
                "run_token": run_token,
                "dry_run": dry_run,
            }
        )
        if self.on_run is not None:
            res = self.on_run(run_id, run_token)
            if asyncio.iscoroutine(res):
                await res
        if not self.outcomes:
            return SubprocessOutcome(exit_status="succeeded", result=InvokeResult(status="ok", notify=False))
        return self.outcomes.pop(0)

    async def recover_on_startup(self, store: HeraldStore) -> list[str]:
        self.recover_calls += 1
        return []

    async def shutdown_all(self) -> None:
        self.shutdown_calls += 1


class _NoLockInspector:
    def inspect(self, job_id: str) -> Any:
        return type("LockStatus", (), {"state": "none"})()


class FakeClock:
    def __init__(self, initial: datetime) -> None:
        self.now = initial

    def __call__(self) -> datetime:
        return self.now


async def _make_env(
    tmp_path: Path,
    *,
    outcomes: list[SubprocessOutcome] | None = None,
    decision_result: DecisionResult | None = None,
    decision_error: Exception | None = None,
    mail_error: Exception | None = None,
    cooldown_seconds: int = 3600,
    tick_seconds: float = 0.05,
    initial_now: datetime | None = None,
) -> tuple[HeraldEngine, HeraldStore, PluginRegistry, FakeRunner, FakeDecision, FakeMail, FakeClock]:
    plugins_dir = tmp_path / "plugins"
    db_path = tmp_path / "herald.db"
    locks_dir = tmp_path / "locks"

    settings = Settings(
        plugins_dir=plugins_dir,
        db_path=db_path,
        locks_dir=locks_dir,
        failure_cooldown_seconds=cooldown_seconds,
    )
    store = HeraldStore(db_path)
    await store.init()

    registry = PluginRegistry(plugins_dir, uv_bin="true")
    runner = FakeRunner(outcomes)
    runner.locks = _NoLockInspector()
    decision = FakeDecision(decision_result, error=decision_error)
    mail = FakeMail(error=mail_error)
    clock = FakeClock(initial_now or datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc))

    engine = HeraldEngine(
        settings,
        store,
        registry,
        runner,  # type: ignore[arg-type]
        decision,  # type: ignore[arg-type]
        mail,  # type: ignore[arg-type]
        tick_seconds=tick_seconds,
        clock=clock,
    )
    return engine, store, registry, runner, decision, mail, clock


async def _register_prompt_plugin(registry: PluginRegistry, plugin_id: str, prompt_text: str) -> PluginInfo:
    await registry.init_plugin(plugin_id, "prompt", f"Prompt {plugin_id}")
    await registry.update_plugin(plugin_id, prompt=prompt_text)
    info = await registry.prepare_plugin(plugin_id)
    assert info.status == "ready"
    return info


async def _register_script_plugin(registry: PluginRegistry, plugin_id: str) -> PluginInfo:
    await registry.init_plugin(plugin_id, "script", f"Script {plugin_id}")
    await registry.update_plugin(
        plugin_id,
        code=(
            "from typing import Any\n"
            "async def invoke(ctx: Any, params: dict[str, Any]) -> dict[str, Any]:\n"
            "    return {'status': 'ok', 'notify': False}\n"
        ),
    )
    info = await registry.prepare_plugin(plugin_id)
    assert info.status == "ready"
    return info


async def _register_script_prompt_plugin(
    registry: PluginRegistry, plugin_id: str, prompt_text: str
) -> PluginInfo:
    await registry.init_plugin(plugin_id, "script_prompt", f"Script+Prompt {plugin_id}")
    await registry.update_plugin(
        plugin_id,
        code=(
            "from typing import Any\n"
            "async def invoke(ctx: Any, params: dict[str, Any]) -> dict[str, Any]:\n"
            "    return {'status': 'ok', 'notify': None}\n"
        ),
        prompt=prompt_text,
    )
    info = await registry.prepare_plugin(plugin_id)
    assert info.status == "ready"
    return info


async def test_prompt_plugin_renders_and_mails_without_subprocess(tmp_path: Path) -> None:
    engine, store, registry, runner, decision, mail, clock = await _make_env(tmp_path)
    try:
        await _register_prompt_plugin(registry, "timed-nudge", "Encourage owner before {{ event }}!")
        job, _ = await store.create_job(
            JobCreate(
                name="speech-nudge",
                target_role="cos",
                project="battuta",
                plugin_id="timed-nudge",
                params={"event": "keynote"},
                schedule=OnceSchedule(type="once", delay_seconds=0),
                delivery="steer",
            ),
            now_utc=clock.now,
        )

        run = await engine.execute_job(job)

        assert run.status == "succeeded"
        assert run.notify is True
        assert len(runner.calls) == 0
        assert len(decision.calls) == 0
        assert len(mail.sent) == 1
        sent = mail.sent[0]
        assert sent["recipient_role"] == "cos"
        assert sent["project"] == "battuta"
        assert sent["delivery"] == "steer"
        expected_header = (
            f"[Herald job=speech-nudge id={job.id} run={run.id} plugin=timed-nudge kind=prompt]"
        )
        assert sent["body"].startswith(expected_header)
        assert "Encourage owner before keynote!" in sent["body"]

        updated_job = await store.get_job(job.id)
        assert updated_job is not None
        assert updated_job.status == "completed"
    finally:
        await store.close()


async def test_script_plugin_honors_notify_bool_and_stop_flag(tmp_path: Path) -> None:
    outcomes = [
        SubprocessOutcome(
            exit_status="succeeded",
            result=InvokeResult(status="ok", notify=False, message="Pending checks"),
            pid=101,
            pgid=101,
        ),
        SubprocessOutcome(
            exit_status="succeeded",
            result=InvokeResult(
                status="ok",
                notify=True,
                stop=True,
                objective="PR #42 checks passed",
                message="All CI checks green.",
                data={"pr": 42},
                delivery="steer",
            ),
            pid=102,
            pgid=102,
        ),
    ]
    engine, store, registry, runner, decision, mail, clock = await _make_env(tmp_path, outcomes=outcomes)
    try:
        await _register_script_plugin(registry, "pr-watch")
        job, _ = await store.create_job(
            JobCreate(
                name="watch-pr-42",
                target_role="manager",
                plugin_id="pr-watch",
                params={"pr": 42},
                schedule=IntervalSchedule(type="interval", seconds=60),
            ),
            now_utc=clock.now,
        )

        run1 = await engine.execute_job(job)
        assert run1.status == "succeeded"
        assert run1.notify is False
        assert len(mail.sent) == 0
        assert len(decision.calls) == 0
        after_r1 = await store.get_job(job.id)
        assert after_r1 is not None and after_r1.status == "active"

        run2 = await engine.execute_job(job)
        assert run2.status == "succeeded"
        assert run2.notify is True
        assert len(mail.sent) == 1
        assert mail.sent[0]["recipient_role"] == "manager"
        assert mail.sent[0]["objective"] == "PR #42 checks passed"
        assert mail.sent[0]["delivery"] == "steer"
        assert f"[Herald job=watch-pr-42 id={job.id} run={run2.id} plugin=pr-watch kind=script]" in mail.sent[0]["body"]
        assert "All CI checks green." in mail.sent[0]["body"]

        after_r2 = await store.get_job(job.id)
        assert after_r2 is not None and after_r2.status == "completed"
    finally:
        await store.close()


async def test_script_plugin_rejects_none_notify_as_contract_error(tmp_path: Path) -> None:
    outcomes = [
        SubprocessOutcome(
            exit_status="succeeded",
            result=InvokeResult(status="ok", notify=None, message="Forgot notify"),
        )
    ]
    engine, store, registry, _, _, mail, clock = await _make_env(tmp_path, outcomes=outcomes)
    try:
        await _register_script_plugin(registry, "bad-script")
        job, _ = await store.create_job(
            JobCreate(
                name="bad-script-job",
                target_role="cos",
                plugin_id="bad-script",
                schedule=IntervalSchedule(type="interval", seconds=60),
            ),
            now_utc=clock.now,
        )

        run = await engine.execute_job(job)
        assert run.status == "failed"
        assert run.error_code == "invalid_plugin_contract"
        assert len(mail.sent) == 1
        assert "invalid_plugin_contract" in mail.sent[0]["objective"]
    finally:
        await store.close()


async def test_script_prompt_short_circuits_on_notify_false_and_filters_with_decision(
    tmp_path: Path,
) -> None:
    outcomes = [
        SubprocessOutcome(
            exit_status="succeeded",
            result=InvokeResult(status="ok", notify=False, data={"emails": []}),
        ),
        SubprocessOutcome(
            exit_status="succeeded",
            result=InvokeResult(
                status="ok",
                notify=None,
                message="2 new emails",
                data={"emails": [{"subject": "Newsletter"}]},
            ),
        ),
        SubprocessOutcome(
            exit_status="succeeded",
            result=InvokeResult(
                status="ok",
                notify=None,
                message="1 urgent email",
                data={"emails": [{"subject": "Invoice due"}]},
            ),
        ),
    ]
    engine, store, registry, _, decision, mail, clock = await _make_env(tmp_path, outcomes=outcomes)
    try:
        await _register_script_prompt_plugin(
            registry,
            "email-watch",
            "Filter for account {{ account }}: {{ message }} ({{ data['emails']|length }} items)",
        )
        job, _ = await store.create_job(
            JobCreate(
                name="inbox-watch",
                target_role="cos",
                plugin_id="email-watch",
                params={"account": "work"},
                schedule=IntervalSchedule(type="interval", seconds=300),
            ),
            now_utc=clock.now,
        )

        # 1. notify=False -> short-circuits with zero Decision calls and zero mails.
        r1 = await engine.execute_job(job)
        assert r1.status == "succeeded"
        assert r1.notify is False
        assert len(decision.calls) == 0
        assert len(mail.sent) == 0

        # 2. notify=None + Decision(notify=False) -> Decision called once, zero mails.
        decision.result = DecisionResult(
            notify=False,
            summary="Routine newsletter",
            reason="Not actionable",
            urgency="normal",
        )
        r2 = await engine.execute_job(job)
        assert r2.status == "succeeded"
        assert r2.notify is False
        assert r2.decision == decision.result
        assert len(decision.calls) == 1
        assert "Filter for account work: 2 new emails (1 items)" in decision.calls[0]["prompt"]
        assert len(mail.sent) == 0

        # 3. notify=None + Decision(notify=True) -> Decision called, 1 mail sent.
        decision.result = DecisionResult(
            notify=True,
            summary="Invoice due today",
            reason="Requires payment approval",
            urgency="urgent",
        )
        r3 = await engine.execute_job(job)
        assert r3.status == "succeeded"
        assert r3.notify is True
        assert r3.decision == decision.result
        assert len(decision.calls) == 2
        assert len(mail.sent) == 1
        assert "Invoice due today" in mail.sent[0]["body"]
        assert "Requires payment approval" in mail.sent[0]["body"]
        assert "kind=script_prompt" in mail.sent[0]["body"]
    finally:
        await store.close()


async def test_plugin_error_surfaces_throttled_alert_to_target_role(tmp_path: Path) -> None:
    outcomes = [
        SubprocessOutcome(
            exit_status="succeeded",
            result=InvokeResult(status="error", error_code="auth_expired", message="OAuth token expired"),
        ),
        SubprocessOutcome(
            exit_status="succeeded",
            result=InvokeResult(status="error", error_code="auth_expired", message="OAuth token expired"),
        ),
        SubprocessOutcome(
            exit_status="timed_out",
            error_code="timeout",
            error_message="Plugin timed out after 60s",
        ),
        SubprocessOutcome(
            exit_status="succeeded",
            result=InvokeResult(status="ok", notify=False),
        ),
        SubprocessOutcome(
            exit_status="succeeded",
            result=InvokeResult(status="error", error_code="auth_expired", message="Expired again"),
        ),
    ]
    engine, store, registry, _, _, mail, clock = await _make_env(
        tmp_path, outcomes=outcomes, cooldown_seconds=3600
    )
    try:
        await _register_script_plugin(registry, "email-watch")
        job, _ = await store.create_job(
            JobCreate(
                name="email-poll",
                target_role="cos",
                plugin_id="email-watch",
                schedule=IntervalSchedule(type="interval", seconds=300),
            ),
            now_utc=clock.now,
        )

        # 1st failure alerts immediately.
        r1 = await engine.execute_job(job)
        assert r1.status == "failed"
        assert r1.error_code == "auth_expired"
        assert len(mail.sent) == 1
        assert "auth_expired" in mail.sent[0]["body"]

        # 2nd identical failure within cooldown is throttled.
        clock.now += timedelta(minutes=10)
        r2 = await engine.execute_job(job)
        assert r2.status == "failed"
        assert len(mail.sent) == 1

        # Distinct error_code ("timeout") alerts immediately.
        clock.now += timedelta(minutes=1)
        r3 = await engine.execute_job(job)
        assert r3.status == "timed_out"
        assert len(mail.sent) == 2
        assert "timeout" in mail.sent[1]["body"]

        # Succeeding run clears failure alerts.
        clock.now += timedelta(minutes=1)
        r4 = await engine.execute_job(job)
        assert r4.status == "succeeded"

        # Next auth_expired alerts immediately again because success cleared alerts.
        clock.now += timedelta(minutes=1)
        r5 = await engine.execute_job(job)
        assert r5.status == "failed"
        assert len(mail.sent) == 3
    finally:
        await store.close()


async def test_decision_error_and_skipped_locked_handling(tmp_path: Path) -> None:
    outcomes = [
        SubprocessOutcome(
            exit_status="succeeded",
            result=InvokeResult(status="ok", notify=None, data={"items": [1]}),
        ),
        SubprocessOutcome(
            exit_status="skipped_locked",
            error_code="job_locked",
            error_message="Job already running",
        ),
    ]
    engine, store, registry, _, _, mail, clock = await _make_env(
        tmp_path,
        outcomes=outcomes,
        decision_error=HeraldError("decision_unavailable", "GEMINI_API_KEY is not configured"),
    )
    try:
        await _register_script_prompt_plugin(registry, "triage", "Check {{ data }}")
        job, _ = await store.create_job(
            JobCreate(
                name="triage-job",
                target_role="manager",
                plugin_id="triage",
                schedule=IntervalSchedule(type="interval", seconds=60),
            ),
            now_utc=clock.now,
        )

        r1 = await engine.execute_job(job)
        assert r1.status == "failed"
        assert r1.error_code == "decision_unavailable"
        assert len(mail.sent) == 1

        r2 = await engine.execute_job(job)
        assert r2.status == "skipped_locked"
        assert len(mail.sent) == 1
    finally:
        await store.close()


async def test_dry_run_and_test_plugin_do_not_send_mail_or_mutate_jobs(tmp_path: Path) -> None:
    outcomes = [
        SubprocessOutcome(
            exit_status="succeeded",
            result=InvokeResult(status="ok", notify=True, stop=True, message="Would alert"),
            stdout="debug line\n",
            stderr="",
        ),
        SubprocessOutcome(
            exit_status="succeeded",
            result=InvokeResult(status="ok", notify=None, message="Raw data", data={"count": 3}),
            stdout="plugin stdout",
            stderr="plugin stderr",
        ),
    ]
    engine, store, registry, _, decision, mail, clock = await _make_env(tmp_path, outcomes=outcomes)
    try:
        await _register_script_plugin(registry, "pr-watch")
        await _register_script_prompt_plugin(registry, "email-watch", "Evaluate {{ message }}")

        job, _ = await store.create_job(
            JobCreate(
                name="pr-job",
                target_role="cos",
                plugin_id="pr-watch",
                schedule=IntervalSchedule(type="interval", seconds=60),
            ),
            now_utc=clock.now,
        )

        dry_run = await engine.execute_job(job, dry_run=True)
        assert dry_run.status == "succeeded"
        assert dry_run.dry_run is True
        assert dry_run.notify is True
        assert len(mail.sent) == 0
        persisted_job = await store.get_job(job.id)
        assert persisted_job is not None and persisted_job.status == "active"

        test_out = await engine.test_plugin(
            "email-watch",
            {"folder": "INBOX"},
            timeout_seconds=30,
            dry_run=True,
        )
        assert test_out["plugin_id"] == "email-watch"
        assert test_out["kind"] == "script_prompt"
        assert test_out["status"] == "succeeded"
        assert test_out["dry_run"] is True
        assert test_out["notify"] is True
        assert test_out["stdout"] == "plugin stdout"
        assert test_out["stderr"] == "plugin stderr"
        assert test_out["result"]["message"] == "Raw data"
        assert test_out["decision"]["summary"] == decision.result.summary
        assert test_out["would_send"] is not None
        assert "Important update" in test_out["would_send"]["body"]
        assert len(mail.sent) == 0
        # Only the explicitly created job exists in scheduled jobs.
        assert [j.id for j in await store.list_jobs()] == [job.id]
    finally:
        await store.close()


async def test_run_token_registered_during_execution_and_revoked_in_finally(tmp_path: Path) -> None:
    observed_ctx: list[RunContext] = []
    captured_tokens: list[tuple[str, str]] = []

    outcomes = [
        SubprocessOutcome(
            exit_status="succeeded",
            result=InvokeResult(status="ok", notify=False),
        )
    ]
    engine, store, registry, runner, _, _, clock = await _make_env(tmp_path, outcomes=outcomes)

    def _inspect_token(run_id: str, token: str) -> None:
        captured_tokens.append((run_id, token))
        observed_ctx.append(engine.verify_run_token(run_id, token))
        with pytest.raises(HeraldError):
            engine.verify_run_token(run_id, "wrong-token")

    runner.on_run = _inspect_token
    try:
        await _register_script_plugin(registry, "pr-watch")
        job, _ = await store.create_job(
            JobCreate(
                name="token-job",
                target_role="manager",
                plugin_id="pr-watch",
                schedule=IntervalSchedule(type="interval", seconds=60),
            ),
            now_utc=clock.now,
        )

        run = await engine.execute_job(job, dry_run=True)
        assert len(observed_ctx) == 1
        assert observed_ctx[0] == RunContext(
            run_id=run.id,
            job_id=job.id,
            target_role="manager",
            dry_run=True,
        )
        run_id, tok = captured_tokens[0]
        assert len(tok) >= 32
        with pytest.raises(HeraldError):
            engine.verify_run_token(run_id, tok)
    finally:
        await store.close()


async def test_scheduler_catchup_policies_and_max_runs_completion(tmp_path: Path) -> None:
    t0 = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
    engine, store, registry, _, _, mail, clock = await _make_env(tmp_path, initial_now=t0)
    try:
        await _register_prompt_plugin(registry, "ping", "Ping {{ label }}")

        # Job 1: catchup_policy="none", due at 10:01, now jumps to 10:05:30 -> skipped to future without running.
        none_job, _ = await store.create_job(
            JobCreate(
                name="skip-missed",
                target_role="cos",
                plugin_id="ping",
                params={"label": "none"},
                schedule=IntervalSchedule(type="interval", seconds=60),
                catchup_policy="none",
            ),
            now_utc=t0,
        )
        # Job 2: catchup_policy="latest", due at 10:01, now jumps to 10:05:30 -> runs once and advances to future.
        latest_job, _ = await store.create_job(
            JobCreate(
                name="run-latest",
                target_role="cos",
                plugin_id="ping",
                params={"label": "latest"},
                schedule=IntervalSchedule(type="interval", seconds=60, max_runs=2),
                catchup_policy="latest",
            ),
            now_utc=t0,
        )

        clock.now = t0 + timedelta(minutes=5, seconds=30)
        tasks = await engine.tick_once(clock.now)
        if tasks:
            await asyncio.gather(*tasks)

        assert len(mail.sent) == 1
        assert "Ping latest" in mail.sent[0]["body"]

        refreshed_none = await store.get_job(none_job.id)
        refreshed_latest = await store.get_job(latest_job.id)
        assert refreshed_none is not None
        assert refreshed_none.run_count == 0
        assert refreshed_none.next_run_at is not None and refreshed_none.next_run_at > clock.now

        assert refreshed_latest is not None
        assert refreshed_latest.run_count == 1
        assert refreshed_latest.status == "active"
        assert refreshed_latest.next_run_at == clock.now + timedelta(seconds=60)

        # Second fire for latest_job reaches max_runs=2 and completes the job.
        clock.now = refreshed_latest.next_run_at  # type: ignore[assignment]
        tasks2 = await engine.tick_once(clock.now)
        await asyncio.gather(*tasks2)

        completed_latest = await store.get_job(latest_job.id)
        assert completed_latest is not None
        assert completed_latest.run_count == 2
        assert completed_latest.status == "completed"
        assert completed_latest.next_run_at is None
    finally:
        await store.close()


async def test_engine_start_stop_recovers_syncs_and_cancels_active_tasks(tmp_path: Path) -> None:
    t0 = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
    engine, store, registry, runner, _, mail, _ = await _make_env(
        tmp_path, tick_seconds=0.02, initial_now=t0
    )
    try:
        # Write a prompt plugin directly on disk so start() must sync_plugins() to discover it.
        pdir = tmp_path / "plugins" / "disk-nudge"
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "manifest.toml").write_text(
            'kind = "prompt"\ndescription = "On disk"\nparams_schema = {}\n',
            encoding="utf-8",
        )
        (pdir / "prompt.md").write_text("Hello from disk", encoding="utf-8")

        await store.create_job(
            JobCreate(
                name="once-disk",
                target_role="cos",
                plugin_id="disk-nudge",
                schedule=OnceSchedule(type="once", delay_seconds=0),
            ),
            now_utc=t0,
        )

        await engine.start()
        assert runner.recover_calls == 1
        assert registry.get_plugin("disk-nudge") is not None

        for _ in range(50):
            if mail.sent:
                break
            await asyncio.sleep(0.02)

        assert len(mail.sent) == 1
        assert "Hello from disk" in mail.sent[0]["body"]
    finally:
        await engine.stop()
        assert runner.shutdown_calls == 1
        await store.close()


async def test_stop_cancels_inflight_job_tasks_cleanly_and_revokes_token(tmp_path: Path) -> None:
    t0 = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
    engine, store, registry, runner, _, mail, _ = await _make_env(
        tmp_path, tick_seconds=0.02, initial_now=t0
    )
    started_event = asyncio.Event()
    observed_run: dict[str, str] = {}

    async def _hang(run_id: str, token: str) -> None:
        observed_run["run_id"] = run_id
        observed_run["token"] = token
        started_event.set()
        await asyncio.sleep(30)

    runner.on_run = _hang
    try:
        await _register_script_plugin(registry, "slow-script")
        job, _ = await store.create_job(
            JobCreate(
                name="slow-job",
                target_role="cos",
                plugin_id="slow-script",
                schedule=OnceSchedule(type="once", delay_seconds=0),
            ),
            now_utc=t0,
        )

        await engine.start()
        await asyncio.wait_for(started_event.wait(), timeout=2.0)
        await engine.stop()

        assert runner.shutdown_calls == 1
        assert len(mail.sent) == 0
        run_record = await store.get_run(observed_run["run_id"])
        assert run_record is not None
        assert run_record.status == "killed"
        with pytest.raises(HeraldError):
            engine.verify_run_token(observed_run["run_id"], observed_run["token"])
    finally:
        await engine.stop()
        await store.close()


async def test_real_subprocess_runner_pipeline_and_mail_failure_handling(tmp_path: Path) -> None:
    plugins_dir = tmp_path / "plugins"
    db_path = tmp_path / "herald.db"
    locks_dir = tmp_path / "locks"
    settings = Settings(plugins_dir=plugins_dir, db_path=db_path, locks_dir=locks_dir)
    store = HeraldStore(db_path)
    await store.init()
    registry = PluginRegistry(plugins_dir, uv_bin="true")
    locks = ProcessLockManager(locks_dir)
    runner = SubprocessRunner(locks, plugins_dir)
    decision = FakeDecision()
    mail = FakeMail()
    clock = FakeClock(datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc))

    engine = HeraldEngine(
        settings,
        store,
        registry,
        runner,
        decision,  # type: ignore[arg-type]
        mail,  # type: ignore[arg-type]
        clock=clock,
    )
    try:
        await registry.init_plugin("real-script", "script", "Real script")
        await registry.update_plugin(
            "real-script",
            code=(
                "from typing import Any\n"
                "async def invoke(ctx: Any, params: dict[str, Any]) -> dict[str, Any]:\n"
                "    return {\n"
                "        'status': 'ok',\n"
                "        'notify': True,\n"
                "        'objective': 'Real objective',\n"
                "        'message': f\"Hello {params['who']}\",\n"
                "        'data': {'ok': True},\n"
                "    }\n"
            ),
        )
        assert (await registry.prepare_plugin("real-script")).status == "ready"

        job, _ = await store.create_job(
            JobCreate(
                name="real-job",
                target_role="manager",
                plugin_id="real-script",
                params={"who": "manager"},
                schedule=IntervalSchedule(type="interval", seconds=60),
            ),
            now_utc=clock.now,
        )

        run = await engine.execute_job(job)
        assert run.status == "succeeded"
        assert run.pid is not None and run.pgid is not None
        assert len(mail.sent) == 1
        assert mail.sent[0]["objective"] == "Real objective"
        assert "Hello manager" in mail.sent[0]["body"]

        # Delivery failure marks run failed instead of crashing.
        mail.error = HeraldError("mail_failed", "Edge function 500")
        failed_delivery = await engine.execute_job(job)
        assert failed_delivery.status == "failed"
        assert failed_delivery.error_code == "mail_failed"
    finally:
        await runner.shutdown_all()
        await store.close()


async def test_missing_prompt_var_missing_plugin_and_test_plugin_validation(tmp_path: Path) -> None:
    engine, store, registry, _, _, mail, clock = await _make_env(tmp_path)
    try:
        await _register_prompt_plugin(registry, "needs-var", "Missing {{ required_var }}")
        job_bad_var, _ = await store.create_job(
            JobCreate(
                name="bad-var-job",
                target_role="cos",
                plugin_id="needs-var",
                params={},
                schedule=IntervalSchedule(type="interval", seconds=60),
            ),
            now_utc=clock.now,
        )
        r_var = await engine.execute_job(job_bad_var)
        assert r_var.status == "failed"
        assert r_var.error_code == "prompt_render_error"
        assert len(mail.sent) == 1

        job_missing_plugin, _ = await store.create_job(
            JobCreate(
                name="missing-plugin-job",
                target_role="cos",
                plugin_id="deleted-plugin",
                schedule=IntervalSchedule(type="interval", seconds=60),
            ),
            now_utc=clock.now,
        )
        r_missing = await engine.execute_job(job_missing_plugin)
        assert r_missing.status == "failed"
        assert r_missing.error_code == "plugin_not_found"
        assert len(mail.sent) == 2

        with pytest.raises(HeraldError) as nf_exc:
            await engine.test_plugin("no-such-plugin", {})
        assert nf_exc.value.code == "plugin_not_found"

        await registry.init_plugin("unprepped", "prompt", "Unprepared")
        with pytest.raises(HeraldError) as np_exc:
            await engine.test_plugin("unprepped", {})
        assert np_exc.value.code == "plugin_not_ready"

        with pytest.raises(HeraldError) as to_exc:
            await engine.test_plugin("needs-var", {"required_var": "ok"}, timeout_seconds=0)
        assert to_exc.value.code == "invalid_config"

        # test_plugin with dry_run=False delivers once without failing on missing jobs row.
        live_test = await engine.test_plugin(
            "needs-var",
            {"required_var": "present"},
            timeout_seconds=10,
            dry_run=False,
        )
        assert live_test["status"] == "succeeded"
        assert live_test["notify"] is True
        assert len(mail.sent) == 3
    finally:
        await store.close()


async def test_unexpected_runner_and_mail_exceptions_finalize_run_and_alert(tmp_path: Path) -> None:
    engine, store, registry, runner, _, mail, clock = await _make_env(tmp_path)
    captured_tokens: list[tuple[str, str]] = []

    def _raise_oserror(run_id: str, token: str) -> None:
        captured_tokens.append((run_id, token))
        raise OSError("broken venv")

    runner.on_run = _raise_oserror
    try:
        await _register_script_plugin(registry, "broken-venv")
        job, _ = await store.create_job(
            JobCreate(
                name="broken-venv-job",
                target_role="cos",
                plugin_id="broken-venv",
                schedule=IntervalSchedule(type="interval", seconds=60),
            ),
            now_utc=clock.now,
        )

        run = await engine.execute_job(job)
        assert run.status == "failed"
        assert run.error_code == "unexpected_error"
        assert run.error_message is not None and "broken venv" in run.error_message
        assert len(mail.sent) == 1
        assert "broken venv" in mail.sent[0]["body"]

        run_id, tok = captured_tokens[0]
        with pytest.raises(HeraldError):
            engine.verify_run_token(run_id, tok)

        # Non-HeraldError from mail.send during failure alerting still leaves run finalized.
        mail.error = RuntimeError("network down")
        clock.now += timedelta(hours=2)
        run2 = await engine.execute_job(job)
        assert run2.status == "failed"
        assert run2.error_code == "unexpected_error"

        # Non-HeraldError from mail.send during normal delivery also finalizes run as failed.
        runner.on_run = None
        runner.outcomes = [
            SubprocessOutcome(
                exit_status="succeeded",
                result=InvokeResult(status="ok", notify=True, message="hi"),
            )
        ]
        run3 = await engine.execute_job(job)
        assert run3.status == "failed"
        assert run3.error_code == "mail_failed"
        assert run3.error_message is not None and "network down" in run3.error_message
    finally:
        await store.close()


async def test_cancelled_after_finish_run_does_not_overwrite_succeeded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    t0 = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
    engine, store, registry, _, _, mail, _ = await _make_env(tmp_path, initial_now=t0)
    try:
        await _register_prompt_plugin(registry, "ping", "Hello")
        job, _ = await store.create_job(
            JobCreate(
                name="post-finish-cancel",
                target_role="cos",
                plugin_id="ping",
                schedule=OnceSchedule(type="once", delay_seconds=0),
            ),
            now_utc=t0,
        )

        async def _cancel_during_clear(job_id: str) -> None:
            raise asyncio.CancelledError

        monkeypatch.setattr(store, "clear_failure_alerts", _cancel_during_clear)
        with pytest.raises(asyncio.CancelledError):
            await engine.execute_job(job)

        runs = await store.list_runs(job_id=job.id)
        assert len(runs) == 1
        assert runs[0].status == "succeeded"
        assert len(mail.sent) == 1
    finally:
        await store.close()


async def test_scheduled_background_task_catches_and_logs_unexpected_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    t0 = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
    engine, store, registry, _, _, _, clock = await _make_env(tmp_path, initial_now=t0)
    try:
        await _register_prompt_plugin(registry, "ping", "Hello")
        await store.create_job(
            JobCreate(
                name="bg-err-job",
                target_role="cos",
                plugin_id="ping",
                schedule=OnceSchedule(type="once", delay_seconds=0),
            ),
            now_utc=t0,
        )

        async def _boom(job_id: str) -> None:
            raise RuntimeError("post-finish boom")

        monkeypatch.setattr(store, "clear_failure_alerts", _boom)
        with caplog.at_level(logging.ERROR, logger="battuta_herald.daemon"):
            tasks = await engine.tick_once(clock.now)
            assert len(tasks) == 1
            result = await tasks[0]
            assert result is None
        assert "Unhandled error executing scheduled job=" in caplog.text
    finally:
        await store.close()



async def test_tick_once_honors_skip_next_and_paused_until(tmp_path: Path) -> None:
    from battuta_herald.schemas import JobUpdate

    engine, store, registry, _, _, mail, clock = await _make_env(tmp_path)
    try:
        await _register_prompt_plugin(registry, "nudge", "Ping {{ msg }}")

        # 1) skip_next=2 skips 2 due triggers without running or incrementing run_count, then fires on 3rd.
        j1, _ = await store.create_job(
            JobCreate(
                name="skip-job",
                target_role="cos",
                plugin_id="nudge",
                params={"msg": "hello"},
                schedule=IntervalSchedule(type="interval", seconds=60),
            ),
            now_utc=clock.now,
            system_owned=True,
        )
        j1 = await store.update_job(j1.id, JobUpdate(skip_next=2), now_utc=clock.now)
        assert j1.skip_next == 2

        clock.now = clock.now + timedelta(seconds=60)
        assert await engine.tick_once(clock.now) == []
        refreshed = await store.get_job(j1.id)
        assert refreshed is not None and refreshed.skip_next == 1 and refreshed.run_count == 0
        assert len(mail.sent) == 0

        clock.now = clock.now + timedelta(seconds=60)
        assert await engine.tick_once(clock.now) == []
        refreshed = await store.get_job(j1.id)
        assert refreshed is not None and refreshed.skip_next == 0 and refreshed.run_count == 0

        clock.now = clock.now + timedelta(seconds=60)
        tasks = await engine.tick_once(clock.now)
        assert len(tasks) == 1
        await asyncio.gather(*tasks)
        assert len(mail.sent) == 1

        # 2) paused_until suppresses triggers before the timestamp and auto-resumes after.
        snooze_until = clock.now + timedelta(seconds=180)
        j1 = await store.update_job(j1.id, JobUpdate(paused_until=snooze_until), now_utc=clock.now)
        assert j1.paused_until == snooze_until

        clock.now = clock.now + timedelta(seconds=60)
        assert await engine.tick_once(clock.now) == []
        refreshed = await store.get_job(j1.id)
        assert refreshed is not None and refreshed.next_run_at is not None
        assert refreshed.next_run_at >= snooze_until
        assert len(mail.sent) == 1

        clock.now = refreshed.next_run_at
        tasks = await engine.tick_once(clock.now)
        assert len(tasks) == 1
        await asyncio.gather(*tasks)
        refreshed = await store.get_job(j1.id)
        assert refreshed is not None and refreshed.paused_until is None
        assert len(mail.sent) == 2
    finally:
        await store.close()
