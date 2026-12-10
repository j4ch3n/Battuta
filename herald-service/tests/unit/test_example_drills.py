from __future__ import annotations

import importlib.util
import json
import shutil
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from battuta_herald.config import HeraldError
from battuta_herald.drills import DrillRegistry, validate_invoke_ast
from battuta_herald.schemas import InvokeResult
from battuta_herald.sdk import CmdResult, DecisionResult

DRILLS_ROOT = Path(__file__).resolve().parents[2] / "drills"


class FakeState:
    def __init__(self, initial: dict[str, Any] | None = None) -> None:
        self.data: dict[str, Any] = dict(initial or {})

    async def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    async def set(self, key: str, value: Any) -> None:
        self.data[key] = value

    async def delete(self, key: str) -> bool:
        return self.data.pop(key, None) is not None


@dataclass
class FakeContext:
    drill_id: str
    drill_dir: Path
    run_cmd_handler: Any
    decide_handler: Any = None
    schedule_handler: Any = None
    dry_run: bool = False
    job_id: str = "job-test"
    run_id: str = "run-test"
    state: FakeState = field(default_factory=FakeState)
    cmd_calls: list[list[str]] = field(default_factory=list)
    decide_calls: list[dict[str, Any]] = field(default_factory=list)
    schedule_calls: list[dict[str, Any]] = field(default_factory=list)
    assess_handler: Any = None
    assess_calls: list[dict[str, Any]] = field(default_factory=list)

    async def run_cmd(
        self,
        cmd: list[str],
        *,
        timeout: float | None = None,
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
    ) -> CmdResult:
        del timeout, env, cwd
        self.cmd_calls.append(list(cmd))
        return await self.run_cmd_handler(cmd)

    async def decide(
        self,
        question: str,
        *,
        true_when: str,
        false_when: str,
        data: Any = None,
    ) -> DecisionResult:
        self.decide_calls.append({"question": question, "true_when": true_when, "false_when": false_when, "data": data})
        if self.decide_handler is None:
            return DecisionResult(notify=True, notify_probability=0.9)
        return await self.decide_handler(question, data)

    async def assess(self, prompt: str, *, schema: dict[str, Any], data: Any = None) -> dict[str, Any]:
        self.assess_calls.append({"prompt": prompt, "schema": schema, "data": data})
        if self.assess_handler is None:
            raise RuntimeError("no assessment handler configured")
        return await self.assess_handler(schema, data)

    async def schedule(self, job: dict[str, Any]) -> dict[str, Any]:
        self.schedule_calls.append(dict(job))
        if self.schedule_handler is None:
            return {"action": "created", "id": f"job-{len(self.schedule_calls)}", **job}
        return await self.schedule_handler(job)


def _load_drill_invoke(drill_id: str) -> Any:
    drill_file = DRILLS_ROOT / drill_id / "drill.py"
    assert drill_file.is_file(), f"Missing drill.py for {drill_id}"
    spec = importlib.util.spec_from_file_location(f"test_example_{drill_id.replace('-', '_')}", drill_file)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.invoke


async def test_all_drills_register_ready_and_pass_ast_and_zero_deps(tmp_path: Path) -> None:
    copied = tmp_path / "drills"
    shutil.copytree(DRILLS_ROOT, copied)

    reg = DrillRegistry(copied, uv_bin="true")
    synced = await reg.sync_drills()
    expected_ids = [
        "calendar-planner",
        "email-watch",
        "nightly-memory-dream",
        "pr-watch",
        "spark-explore",
        "spark-triage",
        "timed-nudge",
        "weekly-cos-stance",
    ]
    assert [p.drill_id for p in synced] == expected_ids
    assert all(p.status == "ready" and p.errors == [] for p in synced)
    assert reg.get_drill("email-watch").default_enabled is False
    assert reg.get_drill("calendar-planner").default_enabled is True

    for script_id in ("pr-watch", "email-watch", "calendar-planner", "spark-triage", "spark-explore"):
        drill_info = reg.get_drill(script_id)
        assert drill_info is not None
        assert drill_info.drill_file is not None
        assert drill_info.pyproject_file is not None
        assert validate_invoke_ast(drill_info.drill_file.read_text(encoding="utf-8")) == []
        pyproject = tomllib.loads(drill_info.pyproject_file.read_text(encoding="utf-8"))
        if script_id == "calendar-planner":
            expected_deps = ["Jinja2>=3.1,<4", "pydantic>=2,<3"]
        elif script_id == "email-watch":
            expected_deps = ["Jinja2>=3.1,<4"]
        else:
            expected_deps = []
        assert pyproject["project"]["dependencies"] == expected_deps


async def test_prompt_drills_render_expected_parameters(tmp_path: Path) -> None:
    copied = tmp_path / "drills"
    shutil.copytree(DRILLS_ROOT, copied)

    reg = DrillRegistry(copied, uv_bin="true")
    await reg.sync_drills()

    assert reg.render_prompt("nightly-memory-dream", {}).strip()
    assert reg.render_prompt("weekly-cos-stance", {}).strip()

    without_start = reg.render_prompt(
        "timed-nudge",
        {"event": "Board sync", "message": "Bring Q4 metrics"},
    )
    assert "Board sync" in without_start
    assert "Bring Q4 metrics" in without_start

    with_start = reg.render_prompt(
        "timed-nudge",
        {
            "event": "Board sync",
            "message": "Bring Q4 metrics",
            "starts_at": "2026-12-06T15:00:00Z",
        },
    )
    assert "Board sync" in with_start
    assert "Bring Q4 metrics" in with_start
    assert "2026-12-06T15:00:00Z" in with_start

    with pytest.raises(HeraldError) as exc:
        reg.render_prompt("timed-nudge", {"event": "Board sync"})
    assert exc.value.code == "prompt_render_error"


async def test_pr_watch_pending_finished_and_error() -> None:
    invoke = _load_drill_invoke("pr-watch")

    async def pending_cmd(_cmd: list[str]) -> CmdResult:
        return CmdResult(
            returncode=8,
            stdout=json.dumps(
                [
                    {"name": "ci/unit", "bucket": "pass", "state": "SUCCESS", "link": "https://x/1", "workflow": "CI"},
                    {"name": "ci/lint", "bucket": "pending", "state": "IN_PROGRESS", "link": "https://x/2", "workflow": "CI"},
                ]
            ),
            stderr="",
        )

    pending_ctx = FakeContext("pr-watch", DRILLS_ROOT / "pr-watch", pending_cmd)
    pending_res = InvokeResult.model_validate(await invoke(pending_ctx, {"pr": 42, "repo": "org/repo"}))
    assert pending_res.status == "ok"
    assert pending_res.notify is False
    assert pending_res.stop is False
    assert pending_ctx.cmd_calls[0][:4] == ["gh", "pr", "checks", "42"]
    assert "--repo" in pending_ctx.cmd_calls[0]

    async def empty_cmd(_cmd: list[str]) -> CmdResult:
        return CmdResult(returncode=0, stdout="[]", stderr="")

    empty_ctx = FakeContext("pr-watch", DRILLS_ROOT / "pr-watch", empty_cmd)
    empty_res = InvokeResult.model_validate(await invoke(empty_ctx, {"pr": 42}))
    assert empty_res.status == "ok"
    assert empty_res.notify is False
    assert empty_res.stop is False

    async def finished_cmd(_cmd: list[str]) -> CmdResult:
        return CmdResult(
            returncode=0,
            stdout=json.dumps(
                [
                    {"name": "ci/unit", "bucket": "pass", "state": "SUCCESS", "link": "https://x/1", "workflow": "CI"},
                    {"name": "ci/lint", "bucket": "fail", "state": "FAILURE", "link": "https://x/2", "workflow": "CI"},
                ]
            ),
            stderr="",
        )

    finished_ctx = FakeContext("pr-watch", DRILLS_ROOT / "pr-watch", finished_cmd)
    finished_res = InvokeResult.model_validate(await invoke(finished_ctx, {"pr": "42", "required_only": True}))
    assert "--required" in finished_ctx.cmd_calls[0]
    assert finished_res.status == "ok"
    assert finished_res.notify is True
    assert finished_res.stop is True
    assert finished_res.data is not None
    assert "ci/lint" in (finished_res.message or "")

    async def failed_cmd(_cmd: list[str]) -> CmdResult:
        return CmdResult(returncode=1, stdout="", stderr="To get started with GitHub CLI, please run: gh auth login")

    failed_ctx = FakeContext("pr-watch", DRILLS_ROOT / "pr-watch", failed_cmd)
    failed_res = InvokeResult.model_validate(await invoke(failed_ctx, {"pr": 42}))
    assert failed_res.status == "error"
    assert failed_res.error_code is not None

    async def missing_cmd(_cmd: list[str]) -> CmdResult:
        raise FileNotFoundError("gh")

    missing_ctx = FakeContext("pr-watch", DRILLS_ROOT / "pr-watch", missing_cmd)
    missing_res = InvokeResult.model_validate(await invoke(missing_ctx, {}))
    assert missing_res.status == "error"
    assert missing_res.error_code is not None


def _email_gog(mailbox: dict[str, list[dict[str, Any]]], queries: list[str]):
    async def gog_handler(cmd: list[str]) -> CmdResult:
        if cmd[:3] == ["gog", "auth", "list"]:
            return CmdResult(
                returncode=0,
                stdout=json.dumps(
                    [
                        {"email": "alice@example.com", "services": ["gmail"], "valid": True},
                        {"email": "bob@work.org", "services": ["gmail"], "valid": True},
                    ]
                ),
                stderr="",
            )
        queries.append(cmd[cmd.index("gmail") + 2])
        account = cmd[cmd.index("--account") + 1]
        return CmdResult(returncode=0, stdout=json.dumps({"threads": mailbox[account]}), stderr="")

    return gog_handler


async def _email_drill(tmp_path: Path) -> tuple[Any, Path]:
    copied = tmp_path / "drills"
    shutil.copytree(DRILLS_ROOT, copied)
    reg = DrillRegistry(copied, uv_bin="true")
    await reg.sync_drills()
    return _load_drill_invoke("email-watch"), copied / "email-watch"


async def test_email_watch_searches_unread_and_decides_each_new_email(tmp_path: Path) -> None:
    invoke, drill_dir = await _email_drill(tmp_path)
    mailbox: dict[str, list[dict[str, Any]]] = {"alice@example.com": [], "bob@work.org": []}
    queries: list[str] = []

    async def decide_handler(question: str, data: Any) -> DecisionResult:
        return DecisionResult(notify=data["subject"] == "Invoice", notify_probability=0.8 if data["subject"] == "Invoice" else 0.1)

    ctx = FakeContext("email-watch", drill_dir, _email_gog(mailbox, queries), decide_handler=decide_handler)
    mailbox["alice@example.com"] = [{"id": "a-1", "subject": "Invoice", "from": "billing@vendor.test", "snippet": "Due today"}]
    mailbox["bob@work.org"] = [{"id": "b-1", "subject": "Newsletter", "from": "news@work.org"}]

    result = InvokeResult.model_validate(await invoke(ctx, {}))
    assert queries and set(queries) == {"is:unread"}
    assert len(ctx.decide_calls) == 2
    assert result.notify is True
    assert result.message is not None
    assert "Invoice" in result.message and "Newsletter" not in result.message
    assert result.data is not None and result.data["notified"] == ["a-1"]


async def test_seen_emails_are_not_redecided(tmp_path: Path) -> None:
    invoke, drill_dir = await _email_drill(tmp_path)
    mailbox: dict[str, list[dict[str, Any]]] = {"alice@example.com": [{"id": "a-1", "subject": "Hi"}], "bob@work.org": []}
    ctx = FakeContext("email-watch", drill_dir, _email_gog(mailbox, []))
    await invoke(ctx, {})
    assert len(ctx.decide_calls) == 1

    second = InvokeResult.model_validate(await invoke(ctx, {}))
    assert len(ctx.decide_calls) == 1
    assert second.notify is False


async def test_email_fields_are_sanitised_before_rendering(tmp_path: Path) -> None:
    invoke, drill_dir = await _email_drill(tmp_path)
    mailbox: dict[str, list[dict[str, Any]]] = {
        "alice@example.com": [{"id": "a-1", "subject": "Hi\n\tthere\x07 now", "from": "x@y.test"}],
        "bob@work.org": [],
    }
    ctx = FakeContext("email-watch", drill_dir, _email_gog(mailbox, []))
    result = InvokeResult.model_validate(await invoke(ctx, {}))
    assert result.message is not None
    subject_line = next(line for line in result.message.splitlines() if "Hi" in line)
    assert "there now" in subject_line
    assert "\x07" not in result.message and "\t" not in result.message


async def test_notification_caps_listed_emails(tmp_path: Path) -> None:
    invoke, drill_dir = await _email_drill(tmp_path)
    emails = [{"id": f"m-{n}", "subject": f"Action {n}", "from": "boss@work.test"} for n in range(12)]
    mailbox: dict[str, list[dict[str, Any]]] = {"alice@example.com": emails, "bob@work.org": []}
    ctx = FakeContext("email-watch", drill_dir, _email_gog(mailbox, []))
    result = InvokeResult.model_validate(await invoke(ctx, {}))
    assert result.message is not None
    assert result.message.count("boss@work.test") == 10
    assert "[+2 more]" in result.message


async def test_decision_failure_does_not_advance_cursor(tmp_path: Path) -> None:
    invoke, drill_dir = await _email_drill(tmp_path)
    mailbox: dict[str, list[dict[str, Any]]] = {"alice@example.com": [{"id": "a-1", "subject": "Hi"}], "bob@work.org": []}

    async def failing(question: str, data: Any) -> DecisionResult:
        raise RuntimeError("decision unavailable")

    ctx = FakeContext("email-watch", drill_dir, _email_gog(mailbox, []), decide_handler=failing)
    with pytest.raises(RuntimeError):
        await invoke(ctx, {})
    assert "cursor:alice@example.com" not in ctx.state.data


async def test_seen_record_rotates_to_newest_hundred(tmp_path: Path) -> None:
    invoke, drill_dir = await _email_drill(tmp_path)
    old_ids = [f"old-{n}" for n in range(100)]
    mailbox: dict[str, list[dict[str, Any]]] = {
        "alice@example.com": [{"id": "fresh-1", "subject": "Hi"}, {"id": "fresh-2", "subject": "Yo"}],
        "bob@work.org": [],
    }
    state = FakeState({"cursor:alice@example.com": {"seen_ids": old_ids}})
    ctx = FakeContext("email-watch", drill_dir, _email_gog(mailbox, []), state=state)
    await invoke(ctx, {})
    seen = ctx.state.data["cursor:alice@example.com"]["seen_ids"]
    assert len(seen) == 100
    assert seen[:2] == ["fresh-1", "fresh-2"]
    assert "old-97" in seen and "old-98" not in seen


@pytest.mark.parametrize("failure_mode", ["invalid_account_entry", "auth_check_exit", "gmail_auth_stderr"])
async def test_email_watch_surfaces_auth_expired_and_preserves_cursors(failure_mode: str) -> None:
    invoke = _load_drill_invoke("email-watch")

    async def gog_handler(cmd: list[str]) -> CmdResult:
        if cmd[:3] == ["gog", "auth", "list"]:
            if failure_mode == "auth_check_exit":
                return CmdResult(returncode=1, stdout="", stderr="keyring locked or token expired")
            return CmdResult(
                returncode=0,
                stdout=json.dumps(
                    [
                        {"email": "alice@example.com", "services": ["gmail"], "valid": True},
                        {
                            "email": "bob@work.org",
                            "services": ["gmail"],
                            "valid": failure_mode != "invalid_account_entry",
                        },
                    ]
                ),
                stderr="",
            )
        account = cmd[cmd.index("--account") + 1]
        if failure_mode == "gmail_auth_stderr" and account == "bob@work.org":
            return CmdResult(returncode=1, stdout="", stderr="oauth2: token expired or revoked")
        return CmdResult(
            returncode=0,
            stdout=json.dumps([{"id": "a-new", "subject": "Hello"}]),
            stderr="",
        )

    ctx = FakeContext("email-watch", DRILLS_ROOT / "email-watch", gog_handler)
    res = InvokeResult.model_validate(await invoke(ctx, {}))
    assert res.status == "error"
    assert res.error_code == "auth_expired"
    # Cursors must not advance when another account fails in the same run.
    assert ctx.state.data == {}


async def test_calendar_plans_pre_and_post_messages_from_today_events(tmp_path: Path) -> None:
    copied = tmp_path / "drills"
    shutil.copytree(DRILLS_ROOT, copied)
    reg = DrillRegistry(copied, uv_bin="true")
    await reg.sync_drills()
    invoke = _load_drill_invoke("calendar-planner")

    async def gog_handler(cmd: list[str]) -> CmdResult:
        if cmd[:3] == ["gog", "auth", "list"]:
            return CmdResult(
                returncode=0,
                stdout=json.dumps([{"email": "alice@example.com", "services": ["calendar"], "valid": True}]),
                stderr="",
            )
        assert "--today" in cmd
        return CmdResult(
            returncode=0,
            stdout=json.dumps(
                [
                    {
                        "id": "e1",
                        "summary": "Design review\n",
                        "start": {"dateTime": "2099-01-01T10:00:00+00:00"},
                        "end": {"dateTime": "2099-01-01T11:00:00+00:00"},
                        "location": "Room 4",
                    }
                ]
            ),
            stderr="",
        )

    async def decide_handler(question: str, data: Any) -> DecisionResult:
        return DecisionResult(notify=True, notify_probability=0.9)

    async def assess_handler(schema: dict[str, Any], data: Any) -> dict[str, Any]:
        if "pre_lead_minutes" in schema["properties"]:
            return {
                "pre_lead_minutes": 60,
                "preparation_actions": ["Bring the draft"],
                "reason": "needs slides",
            }
        return {"post_delay_minutes": 30, "post_opener": "Did the review settle the design?", "reason": "decision"}

    ctx = FakeContext(
        "calendar-planner",
        DRILLS_ROOT / "calendar-planner",
        gog_handler,
        decide_handler=decide_handler,
        assess_handler=assess_handler,
    )
    result = InvokeResult.model_validate(await invoke(ctx, {}))

    questions = [call["question"] for call in ctx.decide_calls]
    assert any("before" in q for q in questions) and any("follow-up" in q for q in questions)
    assert len(ctx.decide_calls) == 2
    assert len(ctx.assess_calls) == 2

    run_times = {job["schedule"]["run_at"] for job in ctx.schedule_calls}
    assert "2099-01-01T09:00:00+00:00" in run_times
    assert "2099-01-01T11:30:00+00:00" in run_times
    assert all(job["drill_id"] == "timed-nudge" for job in ctx.schedule_calls)
    messages = [job["params"]["message"] for job in ctx.schedule_calls]
    assert any("Owner is going to Design review at 10:00 (Room 4)" in m for m in messages)
    assert any("Design review ended at 11:00. Did the review settle the design?" in m for m in messages)
    assert result.notify is True

    # Second run on the same events makes no new decisions.
    await invoke(ctx, {})
    assert len(ctx.decide_calls) == 2
    assert len(ctx.assess_calls) == 2


def _calendar_gog(event: dict[str, Any]):
    async def gog_handler(cmd: list[str]) -> CmdResult:
        if cmd[:3] == ["gog", "auth", "list"]:
            return CmdResult(
                returncode=0,
                stdout=json.dumps([{"email": "alice@example.com", "services": ["calendar"], "valid": True}]),
                stderr="",
            )
        return CmdResult(returncode=0, stdout=json.dumps([event]), stderr="")

    return gog_handler


async def _run_calendar(event: dict[str, Any], assess_handler: Any, params: dict[str, Any] | None = None) -> FakeContext:
    invoke = _load_drill_invoke("calendar-planner")

    async def yes(question: str, data: Any) -> DecisionResult:
        return DecisionResult(notify=True, notify_probability=0.9)

    ctx = FakeContext(
        "calendar-planner",
        DRILLS_ROOT / "calendar-planner",
        _calendar_gog(event),
        decide_handler=yes,
        assess_handler=assess_handler,
    )
    await invoke(ctx, params or {})
    return ctx


def _run_at(ctx: FakeContext, phase: str) -> str:
    return next(job["schedule"]["run_at"] for job in ctx.schedule_calls if job["name"].startswith(f"cal-{phase}-"))


async def test_calendar_pre_lead_clamps_model_value_and_missing_lead_is_a_failure() -> None:
    event = {
        "id": "flight",
        "summary": "Flight to Lisbon",
        "start": {"dateTime": "2099-01-01T10:00:00+00:00"},
        "end": {"dateTime": "2099-01-01T12:00:00+00:00"},
    }

    async def too_long(schema: dict[str, Any], data: Any) -> dict[str, Any]:
        if "pre_lead_minutes" in schema["properties"]:
            return {"pre_lead_minutes": 9999, "preparation_actions": ["Check in"], "reason": "flight"}
        return {"post_delay_minutes": 10, "post_opener": "How was the flight?", "reason": "trip"}

    clamped = await _run_calendar(event, too_long)
    # 9999 minutes is clamped to the 720-minute maximum: 10:00 minus 12 hours.
    assert _run_at(clamped, "pre") == "2098-12-31T22:00:00+00:00"

    async def no_lead(schema: dict[str, Any], data: Any) -> dict[str, Any]:
        if "pre_lead_minutes" in schema["properties"]:
            return {"preparation_actions": [], "reason": "unclear"}
        return {"post_delay_minutes": 10, "post_opener": "How was the flight?", "reason": "trip"}

    missing = await _run_calendar(event, no_lead)
    # A missing model lead is a failure: no pre message is scheduled, and the post message still is.
    assert not any(job["name"].startswith("cal-pre-") for job in missing.schedule_calls)
    assert _run_at(missing, "post") == "2099-01-01T12:10:00+00:00"


async def test_calendar_owner_overrides_replace_model_timing_without_clamp() -> None:
    event = {
        "id": "trip",
        "summary": "Train",
        "start": {"dateTime": "2099-01-01T10:00:00+00:00"},
        "end": {"dateTime": "2099-01-01T11:00:00+00:00"},
    }

    async def model(schema: dict[str, Any], data: Any) -> dict[str, Any]:
        if "pre_lead_minutes" in schema["properties"]:
            return {"pre_lead_minutes": 60, "preparation_actions": [], "reason": "x"}
        return {"post_delay_minutes": 60, "post_opener": "Was the train on time?", "reason": "x"}

    # 5 minutes is below the model range, but an owner override is used as given.
    ctx = await _run_calendar(event, model, {"force_lead_time": 5, "force_post_time": 2})
    assert _run_at(ctx, "pre") == "2099-01-01T09:55:00+00:00"
    assert _run_at(ctx, "post") == "2099-01-01T11:02:00+00:00"
    assert len(ctx.schedule_calls) == 2


async def test_calendar_short_notice_sends_immediately_and_bad_opener_is_skipped() -> None:
    start = datetime.now(timezone.utc) + timedelta(minutes=5)
    event = {
        "id": "soon",
        "summary": "Pickup",
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": (start + timedelta(minutes=30)).isoformat()},
    }

    async def model(schema: dict[str, Any], data: Any) -> dict[str, Any]:
        if "pre_lead_minutes" in schema["properties"]:
            return {"pre_lead_minutes": 120, "preparation_actions": [], "reason": "x"}
        return {"post_delay_minutes": 10, "post_opener": "Not a question", "reason": "x"}

    ctx = await _run_calendar(event, model)
    pre_run = datetime.fromisoformat(_run_at(ctx, "pre"))
    assert abs((pre_run - datetime.now(timezone.utc)).total_seconds()) < 60
    assert not any(job["name"].startswith("cal-post-") for job in ctx.schedule_calls)


async def test_calendar_assessment_failure_skips_only_that_message() -> None:
    event = {
        "id": "f",
        "summary": "Review",
        "start": {"dateTime": "2099-01-01T10:00:00+00:00"},
        "end": {"dateTime": "2099-01-01T11:00:00+00:00"},
    }

    async def failing(schema: dict[str, Any], data: Any) -> dict[str, Any]:
        raise RuntimeError("model down")

    ctx = await _run_calendar(event, failing)
    assert ctx.schedule_calls == []
    assert len(ctx.assess_calls) == 2  # both messages were attempted and both failed


async def test_calendar_planner_surfaces_auth_expired_and_zero_events_and_missing_gog() -> None:
    invoke = _load_drill_invoke("calendar-planner")

    async def auth_fail_cmd(cmd: list[str]) -> CmdResult:
        if cmd[:3] == ["gog", "auth", "list"]:
            return CmdResult(
                returncode=0,
                stdout=json.dumps([{"email": "alice@example.com", "services": ["calendar"], "valid": True}]),
                stderr="",
            )
        return CmdResult(returncode=1, stdout="", stderr="invalid_grant: Token has been expired or revoked")

    ctx = FakeContext("calendar-planner", DRILLS_ROOT / "calendar-planner", auth_fail_cmd)
    res = InvokeResult.model_validate(await invoke(ctx, {}))
    assert res.status == "error"
    assert res.error_code == "auth_expired"

    async def empty_events_cmd(cmd: list[str]) -> CmdResult:
        if cmd[:3] == ["gog", "auth", "list"]:
            return CmdResult(
                returncode=0,
                stdout=json.dumps({"accounts": [{"email": "alice@example.com", "valid": True}]}),
                stderr="",
            )
        return CmdResult(returncode=0, stdout=json.dumps([]), stderr="")

    empty_ctx = FakeContext("calendar-planner", DRILLS_ROOT / "calendar-planner", empty_events_cmd)
    empty_res = InvokeResult.model_validate(await invoke(empty_ctx, {}))
    assert empty_res.status == "ok"
    assert empty_res.notify is False

    async def missing_gog_cmd(_cmd: list[str]) -> CmdResult:
        raise FileNotFoundError("gog")

    missing_ctx = FakeContext("calendar-planner", DRILLS_ROOT / "calendar-planner", missing_gog_cmd)
    missing_res = InvokeResult.model_validate(await invoke(missing_ctx, {}))
    assert missing_res.status == "error"
    assert missing_res.error_code == "gog_missing"

    email_invoke = _load_drill_invoke("email-watch")
    email_missing_ctx = FakeContext("email-watch", DRILLS_ROOT / "email-watch", missing_gog_cmd)
    email_missing_res = InvokeResult.model_validate(await email_invoke(email_missing_ctx, {}))
    assert email_missing_res.status == "error"
    assert email_missing_res.error_code == "gog_missing"
