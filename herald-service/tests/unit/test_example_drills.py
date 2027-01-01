from __future__ import annotations

import importlib.util
import json
import re
import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from battuta_herald.config import HeraldError
from battuta_herald.drills import DrillRegistry, validate_invoke_ast
from battuta_herald.schemas import InvokeResult
from battuta_herald.sdk import CmdResult, DecisionResult

DRILLS_ROOT = Path(__file__).resolve().parents[2] / "drills"
LEARNING_DRILL = DRILLS_ROOT / "ads-learning"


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

    async def assess(self, prompt: str, *, model: Any = None, data: Any = None) -> Any:
        self.assess_calls.append({"prompt": prompt, "model": model, "data": data})
        if self.assess_handler is None:
            raise RuntimeError("no generation handler configured")
        return await self.assess_handler(model, data)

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
        "ads-daily-report",
        "ads-learning",
        "ads-spend-check",
        "ads-test-result",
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
    for disabled_by_default in ("ads-daily-report", "ads-learning", "ads-spend-check", "ads-test-result", "email-watch"):
        assert reg.get_drill(disabled_by_default).default_enabled is False

    for script_id in (
        "pr-watch",
        "email-watch",
        "spark-triage",
        "spark-explore",
        "ads-spend-check",
        "ads-daily-report",
        "ads-test-result",
    ):
        drill_info = reg.get_drill(script_id)
        assert drill_info is not None
        assert drill_info.drill_file is not None
        assert drill_info.pyproject_file is not None
        assert validate_invoke_ast(drill_info.drill_file.read_text(encoding="utf-8")) == []
        pyproject = tomllib.loads(drill_info.pyproject_file.read_text(encoding="utf-8"))
        if script_id in ("email-watch", "ads-spend-check", "ads-daily-report", "ads-test-result"):
            expected_deps = ["Jinja2>=3.1,<4"]
        else:
            expected_deps = []
        assert pyproject["project"]["dependencies"] == expected_deps


def test_calendar_planner_is_not_a_bundled_or_system_provisioned_drill() -> None:
    from battuta_herald.cli import SYSTEM_JOBS

    bundled = {path.name for path in DRILLS_ROOT.iterdir() if path.is_dir()}
    assert "calendar-planner" not in bundled
    assert "calendar-planner" not in {spec.drill_id for spec in SYSTEM_JOBS}
    assert {spec.drill_id for spec in SYSTEM_JOBS} <= bundled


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


def test_learning_drill_is_disabled_prompts_manager_and_has_no_run_time_field() -> None:
    manifest = tomllib.loads((LEARNING_DRILL / "manifest.toml").read_text(encoding="utf-8"))
    assert manifest["kind"] == "prompt"
    assert manifest["default_enabled"] is False
    assert set(manifest) == {"kind", "default_enabled", "description", "params_schema"}
    fields = manifest["params_schema"]["properties"]
    assert not [name for name in fields if re.search(r"time|run|sched|cron|hour|when|_at$", name)]
    assert "Recipient: Manager" in (LEARNING_DRILL / "prompt.md").read_text(encoding="utf-8")


async def test_learning_prompt_renders_with_and_without_a_window(tmp_path: Path) -> None:
    copied = tmp_path / "drills"
    shutil.copytree(DRILLS_ROOT, copied)

    reg = DrillRegistry(copied, uv_bin="true")
    await reg.sync_drills()

    bare = reg.render_prompt("ads-learning", {"project": "sample-shop"})
    assert "sample-shop" in bare
    windowed = reg.render_prompt(
        "ads-learning",
        {"project": "sample-shop", "start": "2026-12-01", "end": "2026-12-14"},
    )
    assert "sample-shop" in windowed
    assert "2026-12-01" in windowed and "2026-12-14" in windowed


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


async def test_email_subject_is_shown_and_decided_without_wrapper_markers(tmp_path: Path) -> None:
    invoke, drill_dir = await _email_drill(tmp_path)
    subject = "Contract renewal needs your signature before the end of Friday"
    mailbox: dict[str, list[dict[str, Any]]] = {
        "alice@example.com": [{"id": "a-1", "subject": subject, "from": "x@y.test"}],
        "bob@work.org": [],
    }
    plain_gog = _email_gog(mailbox, [])

    async def gog_handler(cmd: list[str]) -> CmdResult:
        """Wrap subjects the way gog does when asked to."""
        result = await plain_gog(cmd)
        if "--wrap-untrusted" not in cmd:
            return result
        payload = json.loads(result.stdout)
        for item in payload["threads"]:
            marker = 'EXTERNAL_UNTRUSTED_CONTENT id="0123456789abcdef">>>'
            item["subject"] = f"<<<{marker}\nSource: google_api\n---\n{item['subject']}\n<<<END_{marker}"
        return CmdResult(returncode=0, stdout=json.dumps(payload), stderr="")

    ctx = FakeContext("email-watch", drill_dir, gog_handler)
    result = InvokeResult.model_validate(await invoke(ctx, {}))
    assert result.message is not None and subject in result.message
    assert ctx.decide_calls[0]["data"]["subject"] == subject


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


async def test_email_watch_reports_missing_gog() -> None:
    async def missing_gog_cmd(_cmd: list[str]) -> CmdResult:
        raise FileNotFoundError("gog")

    email_invoke = _load_drill_invoke("email-watch")
    email_missing_ctx = FakeContext("email-watch", DRILLS_ROOT / "email-watch", missing_gog_cmd)
    email_missing_res = InvokeResult.model_validate(await email_invoke(email_missing_ctx, {}))
    assert email_missing_res.status == "error"
    assert email_missing_res.error_code == "gog_missing"


# Ads drills: the battuta-marketing CLI is faked from the shell command each drill builds (tool and JSON arguments).

ADS_CUSTOMER = "1234567890"
ADS_PARAMS = {"customer_id": ADS_CUSTOMER, "campaign_ids": ["CMP1"]}
PROJECT = "sample-shop"
PROJECT_PARAMS = ADS_PARAMS | {"project": PROJECT}
ADS_WINDOW = {"date_range_start": "2026-12-30", "date_range_end": "2026-12-30"}
Calls = list[tuple[str, dict[str, Any]]]


def _ok(payload: dict[str, Any]) -> CmdResult:
    return CmdResult(returncode=0, stdout=json.dumps(payload), stderr="")


def _cli_failed(error_type: str = "RuntimeError") -> CmdResult:
    error = {"error": {"type": error_type, "message": "tool call failed; see the service log"}}
    return CmdResult(returncode=1, stdout=json.dumps(error), stderr="")


def _marketing(handlers: dict[str, Any], calls: Calls) -> Any:
    async def run(cmd: list[str]) -> CmdResult:
        assert cmd[:2] == ["sh", "-c"] and cmd[3] == "sh"
        tool, arguments = cmd[5], json.loads(cmd[4])
        calls.append((tool, arguments))
        return handlers[tool](arguments)

    return run


def _budget(
    campaign_id: str, verdict: str, ratio: float | None, read_error: str | None = None, status: str = "ENABLED"
) -> CmdResult:
    total = None if ratio is None else 100.0
    return _ok(
        {
            "customer_id": ADS_CUSTOMER,
            "campaign_id": campaign_id,
            "status": status,
            "verdict": verdict,
            "spend": None if ratio is None else ratio * 100,
            "total_budget": total,
            "ratio": ratio,
            "message": "budget reading",
            "read_error": read_error,
        }
    )


def _spend_ctx(handlers: dict[str, Any], calls: Calls, **kwargs: Any) -> FakeContext:
    return FakeContext("ads-spend-check", DRILLS_ROOT / "ads-spend-check", _marketing(handlers, calls), **kwargs)


def _budget_then_pause(verdict: str, ratio: float, pause: Any) -> dict[str, Any]:
    return {"ads_budget_check": lambda _args: _budget("CMP1", verdict, ratio), "ads_pause_campaign": pause}


PAUSED = lambda _args: _ok({"status": "CHANGED"})  # noqa: E731


@pytest.mark.parametrize(
    ("ratio", "verdict", "action"),
    [(0.79, "OK", None), (0.8, "WARN", "warn"), (0.99, "WARN", "warn"), (1.0, "PAUSE", "paused")],
    ids=["0.79-no-warn", "0.8-warn", "0.99-warn-no-pause", "1.0-pause"],
)
async def test_spend_check_warns_at_0_8_and_pauses_only_at_1_0(ratio: float, verdict: str, action: str | None) -> None:
    invoke = _load_drill_invoke("ads-spend-check")
    calls: Calls = []
    ctx = _spend_ctx(_budget_then_pause(verdict, ratio, PAUSED), calls)

    result = InvokeResult.model_validate(await invoke(ctx, ADS_PARAMS))

    assert result.notify is (action is not None)
    assert [item["action"] for item in (result.data or {})["actions"]] == ([action] if action else [])
    assert [tool for tool, _ in calls].count("ads_pause_campaign") == (1 if action == "paused" else 0)


async def test_pause_is_the_only_write_and_names_only_the_campaign() -> None:
    invoke = _load_drill_invoke("ads-spend-check")
    calls: Calls = []
    ctx = _spend_ctx(_budget_then_pause("PAUSE", 1.2, PAUSED), calls)

    await invoke(ctx, ADS_PARAMS)

    assert calls == [
        ("ads_budget_check", {"customer_id": ADS_CUSTOMER, "campaign_id": "CMP1"}),
        ("ads_pause_campaign", {"customer_id": ADS_CUSTOMER, "campaign_id": "CMP1"}),
    ]


async def test_warning_is_sent_once_per_campaign_across_runs() -> None:
    invoke = _load_drill_invoke("ads-spend-check")
    calls: Calls = []
    ctx = _spend_ctx({"ads_budget_check": lambda _args: _budget("CMP1", "WARN", 0.85)}, calls)

    first = InvokeResult.model_validate(await invoke(ctx, ADS_PARAMS))
    second = InvokeResult.model_validate(await invoke(ctx, ADS_PARAMS))

    assert first.notify is True
    assert second.notify is False
    assert ctx.state.data == {"warned:CMP1": True}


async def test_warning_is_not_repeated_when_state_says_it_was_sent() -> None:
    invoke = _load_drill_invoke("ads-spend-check")
    ctx = _spend_ctx(
        {"ads_budget_check": lambda _args: _budget("CMP1", "WARN", 0.85)},
        [],
        state=FakeState({"warned:CMP1": True}),
    )

    result = InvokeResult.model_validate(await invoke(ctx, ADS_PARAMS))

    assert result.notify is False


async def test_ok_verdict_clears_the_warning_flag() -> None:
    invoke = _load_drill_invoke("ads-spend-check")
    ctx = _spend_ctx(
        {"ads_budget_check": lambda _args: _budget("CMP1", "OK", 0.5)},
        [],
        state=FakeState({"warned:CMP1": True}),
    )

    await invoke(ctx, ADS_PARAMS)

    assert ctx.state.data == {}


@pytest.mark.parametrize("mode", ["unreadable_verdict", "cli_failed"])
async def test_unreadable_google_read_is_reported_and_never_paused(mode: str) -> None:
    invoke = _load_drill_invoke("ads-spend-check")
    calls: Calls = []
    if mode == "unreadable_verdict":
        check = lambda _args: _budget("CMP1", "UNREADABLE", None, "campaign is not in the account")  # noqa: E731
    else:
        check = lambda _args: _cli_failed()  # noqa: E731
    ctx = _spend_ctx(_budget_then_pause("PAUSE", 1.0, PAUSED) | {"ads_budget_check": check}, calls)

    result = InvokeResult.model_validate(await invoke(ctx, ADS_PARAMS))

    assert result.notify is True
    assert [item["action"] for item in (result.data or {})["actions"]] == ["unreadable"]
    assert (result.data or {})["actions"][0]["campaign_id"] == "CMP1"
    assert all(tool != "ads_pause_campaign" for tool, _ in calls)


NOT_LINKED_OR_FAILED = [
    pytest.param("NotLinked", "not linked", "failed (", id="not-linked"),
    pytest.param("RuntimeError", "failed (RuntimeError)", "not linked", id="tool-failed"),
]


@pytest.mark.parametrize(("error_type", "shown", "hidden"), NOT_LINKED_OR_FAILED)
async def test_spend_check_shows_not_linked_or_failed_and_never_pauses(
    error_type: str, shown: str, hidden: str
) -> None:
    invoke = _load_drill_invoke("ads-spend-check")
    calls: Calls = []
    ctx = _spend_ctx({"ads_budget_check": lambda _args: _cli_failed(error_type)}, calls)

    result = InvokeResult.model_validate(await invoke(ctx, ADS_PARAMS))

    reason = (result.data or {})["actions"][0]["reason"]
    assert shown in reason and hidden not in reason
    assert shown in result.message and hidden not in result.message
    assert all(tool != "ads_pause_campaign" for tool, _ in calls)


async def test_dry_run_says_it_would_pause_and_changes_nothing() -> None:
    invoke = _load_drill_invoke("ads-spend-check")
    calls: Calls = []
    ctx = _spend_ctx(_budget_then_pause("PAUSE", 1.0, PAUSED), calls, dry_run=True)

    result = InvokeResult.model_validate(await invoke(ctx, ADS_PARAMS))

    assert [item["action"] for item in (result.data or {})["actions"]] == ["would_pause"]
    assert all(tool != "ads_pause_campaign" for tool, _ in calls)
    assert ctx.state.data == {}


async def test_dry_run_warning_is_reported_without_recording_it() -> None:
    invoke = _load_drill_invoke("ads-spend-check")
    ctx = _spend_ctx({"ads_budget_check": lambda _args: _budget("CMP1", "WARN", 0.9)}, [], dry_run=True)

    result = InvokeResult.model_validate(await invoke(ctx, ADS_PARAMS))

    assert result.notify is True
    assert ctx.state.data == {}


async def test_pause_of_an_already_paused_campaign_stays_quiet() -> None:
    invoke = _load_drill_invoke("ads-spend-check")
    ctx = _spend_ctx(
        _budget_then_pause("PAUSE", 1.3, lambda _args: _ok({"status": "ALREADY_IN_PLACE"})), []
    )

    result = InvokeResult.model_validate(await invoke(ctx, ADS_PARAMS))

    assert result.notify is False


@pytest.mark.parametrize(
    ("pause", "action"),
    [
        (lambda _args: _cli_failed(), "pause_failed"),
        (lambda _args: _ok({"status": "UNKNOWN_OUTCOME"}), "pause_unconfirmed"),
    ],
    ids=["pause-call-failed", "pause-not-confirmed"],
)
async def test_failed_or_unconfirmed_pause_is_reported(pause: Any, action: str) -> None:
    invoke = _load_drill_invoke("ads-spend-check")
    ctx = _spend_ctx(_budget_then_pause("PAUSE", 1.0, pause), [])

    result = InvokeResult.model_validate(await invoke(ctx, ADS_PARAMS))

    assert result.notify is True
    assert [item["action"] for item in (result.data or {})["actions"]] == [action]


@pytest.mark.parametrize("verdict, ratio", [("WARN", 0.9), ("PAUSE", 1.3)], ids=["warn-level", "pause-level"])
async def test_an_already_paused_campaign_is_silent_across_two_hourly_runs(verdict: str, ratio: float) -> None:
    invoke = _load_drill_invoke("ads-spend-check")
    calls: Calls = []
    paused = lambda _args: _budget("CMP1", verdict, ratio, status="PAUSED")  # noqa: E731
    ctx = _spend_ctx({"ads_budget_check": paused, "ads_pause_campaign": PAUSED}, calls)

    first = InvokeResult.model_validate(await invoke(ctx, ADS_PARAMS))
    second = InvokeResult.model_validate(await invoke(ctx, ADS_PARAMS))

    assert first.notify is False and second.notify is False
    assert [tool for tool, _ in calls] == ["ads_budget_check", "ads_budget_check"]
    assert ctx.state.data == {}


async def test_spend_check_without_campaigns_is_an_error() -> None:
    invoke = _load_drill_invoke("ads-spend-check")
    calls: Calls = []
    ctx = _spend_ctx({}, calls)

    res = await invoke(ctx, {"customer_id": ADS_CUSTOMER, "campaign_ids": []})

    assert res["status"] == "error" and res["error_code"] == "missing_params"
    assert calls == []


# --- ads-daily-report


def _spend_report() -> CmdResult:
    spend = {
        "customer_id": ADS_CUSTOMER,
        "campaigns": [{"id": "CMP1", "name": "Brand", "spend": 12.5, "clicks": 40}],
        "total_spend": 12.5,
        "total_clicks": 40,
    }
    return _ok(spend)


def _term(campaign_id: str, term: str, spend: float, conversions: float) -> dict[str, Any]:
    return {
        "search_term": term,
        "status": "ADDED",
        "campaign_id": campaign_id,
        "campaign_name": "Brand",
        "ad_group_id": "9",
        "ad_group_name": "Group",
        "clicks": 3,
        "impressions": 30,
        "spend": spend,
        "google_recorded_conversions": conversions,
    }


def _terms_report(rows: list[dict[str, Any]]) -> CmdResult:
    return _ok({"customer_id": ADS_CUSTOMER, "search_terms": rows})


def _report_ctx(handlers: dict[str, Any], calls: Calls, **kwargs: Any) -> FakeContext:
    return FakeContext("ads-daily-report", DRILLS_ROOT / "ads-daily-report", _marketing(handlers, calls), **kwargs)


LANDING_READ = {"status": "READ", "sign_ups": 7, "window": "from 2026-12-30", "message": "the landing page's own count"}
LANDING_UNREADABLE = {
    "status": "UNREADABLE",
    "sign_ups": None,
    "window": "from 2026-12-30",
    "message": "could not be read",
    "read_error": "HTTP 500",
}


def _sign_ups(landing: dict[str, Any] | None = LANDING_READ, google_conversions: float = 0) -> CmdResult:
    """ads_sign_up_count's reading: Google's conversions per campaign, and the landing page's own count when the reading
    has one (None leaves the field out)."""
    payload: dict[str, Any] = {
        "customer_id": ADS_CUSTOMER,
        "campaigns": [{"id": "CMP1", "name": "Brand", "google_recorded_conversions": google_conversions}],
        "total_google_recorded_conversions": google_conversions,
    }
    if landing is not None:
        payload["landing_page_sign_ups"] = landing
    return _ok(payload)


def _report_handlers(rows: list[dict[str, Any]], sign_up: Any = None) -> dict[str, Any]:
    return {
        "ads_spend": lambda _args: _spend_report(),
        "ads_search_terms": lambda _args: _terms_report(rows),
        "ads_sign_up_count": sign_up or (lambda _args: _sign_ups()),
    }


async def test_daily_report_drafts_spent_terms_without_sign_ups_once_each() -> None:
    invoke = _load_drill_invoke("ads-daily-report")
    rows = [
        _term("CMP1", "cheap widgets", 2.0, 0),
        _term("CMP1", "Cheap Widgets", 1.0, 0),
        _term("CMP1", "widgets pro", 3.0, 1),
        _term("CMP1", "free stuff", 0, 0),
        _term("CMP2", "other campaign term", 4.0, 0),
    ]
    handlers = _report_handlers(rows)
    ctx = _report_ctx(handlers, [])

    params = ADS_WINDOW | {"customer_id": ADS_CUSTOMER, "campaign_ids": ["CMP1", "CMP2"]}
    result = InvokeResult.model_validate(await invoke(ctx, params))

    campaigns = {item["campaign_id"]: item for item in (result.data or {})["campaigns"]}
    assert result.notify is True
    assert campaigns["CMP1"]["drafts"] == ["cheap widgets"]
    assert campaigns["CMP1"]["spend"] == 12.5 and campaigns["CMP1"]["clicks"] == 40
    assert campaigns["CMP2"]["drafts"] == ["other campaign term"]
    assert campaigns["CMP2"]["spend"] == 0.0


@pytest.mark.parametrize("blank", ["", "   ", "\t \n"], ids=["empty", "spaces", "tabs-and-newline"])
async def test_blank_search_terms_are_never_drafted(blank: str) -> None:
    invoke = _load_drill_invoke("ads-daily-report")
    rows = [_term("CMP1", blank, 2.0, 0), _term("CMP1", "real term", 2.0, 0)]
    handlers = _report_handlers(rows)

    result = InvokeResult.model_validate(await invoke(_report_ctx(handlers, []), ADS_WINDOW | ADS_PARAMS))

    assert (result.data or {})["campaigns"][0]["drafts"] == ["real term"]


async def test_daily_report_calls_only_the_three_read_tools_in_the_window() -> None:
    invoke = _load_drill_invoke("ads-daily-report")
    calls: Calls = []
    handlers = _report_handlers([_term("CMP1", "cheap widgets", 2.0, 0)])

    result = InvokeResult.model_validate(await invoke(_report_ctx(handlers, calls), ADS_WINDOW | PROJECT_PARAMS))

    window = {"customer_id": ADS_CUSTOMER} | ADS_WINDOW
    assert calls == [
        ("ads_spend", window),
        ("ads_search_terms", window),
        ("ads_sign_up_count", window | {"landing_page_start_date": "2026-12-30", "project": PROJECT}),
    ]
    assert (result.data or {})["campaigns"][0]["drafts"] == ["cheap widgets"]


async def test_the_daily_report_reads_no_sign_up_total_without_a_project_named() -> None:
    invoke = _load_drill_invoke("ads-daily-report")
    calls: Calls = []
    handlers = _report_handlers([_term("CMP1", "cheap widgets", 2.0, 0)])

    result = InvokeResult.model_validate(await invoke(_report_ctx(handlers, calls), ADS_WINDOW | ADS_PARAMS))

    data = result.data or {}
    assert [name for name, _ in calls] == ["ads_spend", "ads_search_terms"]
    assert data["landing_page_sign_ups"]["sign_ups"] is None
    assert data["landing_page_sign_ups"]["unreadable"]
    assert data["campaigns"][0]["drafts"] == ["cheap widgets"]


@pytest.mark.parametrize("failing", ["ads_spend", "ads_search_terms"])
async def test_unreadable_read_is_reported_and_the_other_read_still_shown(failing: str) -> None:
    invoke = _load_drill_invoke("ads-daily-report")
    handlers = {
        "ads_spend": lambda _args: _spend_report(),
        "ads_search_terms": lambda _args: _terms_report([_term("CMP1", "cheap widgets", 2.0, 0)]),
    }
    handlers[failing] = lambda _args: _cli_failed()
    handlers["ads_sign_up_count"] = lambda _args: _sign_ups()

    result = InvokeResult.model_validate(await invoke(_report_ctx(handlers, []), ADS_WINDOW | ADS_PARAMS))

    campaign = (result.data or {})["campaigns"][0]
    assert result.notify is True
    assert any(failing in reason for reason in campaign["unreadable"])
    assert campaign["terms_read"] is (failing != "ads_search_terms")
    assert (campaign["spend"] is None) == (failing == "ads_spend")
    assert campaign["drafts"] == ([] if failing == "ads_search_terms" else ["cheap widgets"])


async def test_daily_report_states_the_landing_page_sign_ups_it_read_and_never_google_conversions() -> None:
    invoke = _load_drill_invoke("ads-daily-report")
    calls: Calls = []
    handlers = _report_handlers(
        [_term("CMP1", "cheap widgets", 2.0, 0)],
        sign_up=lambda _args: _sign_ups(google_conversions=99),
    )

    result = InvokeResult.model_validate(await invoke(_report_ctx(handlers, calls), ADS_WINDOW | PROJECT_PARAMS))

    assert "Landing page sign-ups from 2026-12-30: 7," in result.message
    assert "99" not in result.message
    assert (result.data or {})["landing_page_sign_ups"]["sign_ups"] == 7
    expected = {"customer_id": ADS_CUSTOMER, "landing_page_start_date": "2026-12-30", "project": PROJECT}
    assert ("ads_sign_up_count", ADS_WINDOW | expected) in calls


@pytest.mark.parametrize(
    "sign_up, reason",
    [
        pytest.param(lambda _args: _sign_ups(landing=None), "the reading has no landing page count", id="field-missing"),
        pytest.param(lambda _args: _cli_failed(), "ads_sign_up_count failed (RuntimeError)", id="tool-failed"),
        pytest.param(lambda _args: _sign_ups(landing=LANDING_UNREADABLE), "HTTP 500", id="page-unreadable"),
    ],
)
async def test_daily_report_says_the_landing_page_sign_ups_are_unreadable(sign_up: Any, reason: str) -> None:
    invoke = _load_drill_invoke("ads-daily-report")
    handlers = _report_handlers([_term("CMP1", "cheap widgets", 2.0, 0)], sign_up=sign_up)

    result = InvokeResult.model_validate(await invoke(_report_ctx(handlers, []), ADS_WINDOW | PROJECT_PARAMS))

    assert f"Landing page sign-ups: unreadable, {reason}." in result.message
    assert "Google's conversions are not used in its place" in result.message
    assert "Landing page sign-ups from" not in result.message
    assert (result.data or {})["landing_page_sign_ups"]["sign_ups"] is None


@pytest.mark.parametrize(("error_type", "shown", "hidden"), NOT_LINKED_OR_FAILED)
async def test_daily_report_shows_not_linked_or_failed_for_the_spend_read(
    error_type: str, shown: str, hidden: str
) -> None:
    invoke = _load_drill_invoke("ads-daily-report")
    handlers = _report_handlers([_term("CMP1", "cheap widgets", 2.0, 0)])
    handlers["ads_spend"] = lambda _args: _cli_failed(error_type)

    result = InvokeResult.model_validate(await invoke(_report_ctx(handlers, []), ADS_WINDOW | ADS_PARAMS))

    unreadable = (result.data or {})["campaigns"][0]["unreadable"]
    assert len(unreadable) == 1 and shown in unreadable[0] and hidden not in unreadable[0]
    assert shown in result.message and hidden not in result.message


@pytest.mark.parametrize("recorded", [False, True], ids=["none-recorded", "some-recorded"])
async def test_negative_drafts_are_labelled_as_spent_money_without_a_conversion(recorded: bool) -> None:
    invoke = _load_drill_invoke("ads-daily-report")
    rows = [_term("CMP1", "cheap widgets", 2.0, 0), _term("CMP1", "widgets pro", 3.0, 1 if recorded else 0)]

    result = InvokeResult.model_validate(
        await invoke(_report_ctx(_report_handlers(rows), []), ADS_WINDOW | ADS_PARAMS)
    )

    assert "(spent money, no Google-recorded conversion)" in result.message
    assert ("only terms to check" in result.message) is not recorded
    assert ("good terms may appear too" in result.message) is not recorded


# --- ads-test-result

TEST_BOUNDARIES = [
    (99, 5, "NOT_ENOUGH_CLICKS"),
    (100, 1, "STOP_OR_CHANGE"),
    (100, 2, "OWNER_DECIDES"),
    (100, 5, "CONTINUE"),
    (1000, 19, "STOP_OR_CHANGE"),
    (1000, 20, "OWNER_DECIDES"),
    (1000, 49, "OWNER_DECIDES"),
    (1000, 50, "CONTINUE"),
]


def _test_reading(campaign_id: str, clicks: int, sign_ups: int, verdict: str) -> CmdResult:
    landing = {
        "status": "READ",
        "sign_ups": sign_ups,
        "window": "since start",
        "message": "landing page",
        "read_error": None,
    }
    return _ok(
        {
            "customer_id": ADS_CUSTOMER,
            "campaign_id": campaign_id,
            "verdict": verdict,
            "clicks": clicks,
            "rate": sign_ups / clicks,
            "landing_page_sign_ups": landing,
            "message": "test reading",
            "read_error": None,
        }
    )


def _test_ctx(handlers: dict[str, Any], calls: Calls) -> FakeContext:
    return FakeContext("ads-test-result", DRILLS_ROOT / "ads-test-result", _marketing(handlers, calls))


@pytest.mark.parametrize(("clicks", "sign_ups", "verdict"), TEST_BOUNDARIES)
async def test_test_result_reports_the_verdict_at_each_boundary(clicks: int, sign_ups: int, verdict: str) -> None:
    invoke = _load_drill_invoke("ads-test-result")
    handlers = {"ads_test_result": lambda _args: _test_reading("CMP1", clicks, sign_ups, verdict)}

    result = InvokeResult.model_validate(await invoke(_test_ctx(handlers, []), PROJECT_PARAMS))

    campaign = (result.data or {})["campaigns"][0]
    assert result.notify is True
    assert campaign["verdict"] == verdict
    assert campaign["clicks"] == clicks and campaign["sign_ups"] == sign_ups
    assert campaign["reason"] is None


@pytest.mark.parametrize("mode", ["unreadable_verdict", "cli_failed"])
async def test_unreadable_read_gives_no_test_verdict(mode: str) -> None:
    invoke = _load_drill_invoke("ads-test-result")
    if mode == "unreadable_verdict":
        unreadable = _ok(
            {
                "customer_id": ADS_CUSTOMER,
                "campaign_id": "CMP1",
                "verdict": "UNREADABLE",
                "clicks": None,
                "rate": None,
                "landing_page_sign_ups": None,
                "message": "No verdict",
                "read_error": "landing page count not read",
            }
        )
        handler = lambda _args: unreadable  # noqa: E731
    else:
        handler = lambda _args: _cli_failed()  # noqa: E731

    result = InvokeResult.model_validate(await invoke(_test_ctx({"ads_test_result": handler}, []), PROJECT_PARAMS))

    campaign = (result.data or {})["campaigns"][0]
    assert result.notify is True
    assert campaign["verdict"] is None
    assert campaign["reason"]


@pytest.mark.parametrize(("error_type", "shown", "hidden"), NOT_LINKED_OR_FAILED)
async def test_test_result_shows_not_linked_or_failed_and_gives_no_verdict(
    error_type: str, shown: str, hidden: str
) -> None:
    invoke = _load_drill_invoke("ads-test-result")
    handlers = {"ads_test_result": lambda _args: _cli_failed(error_type)}

    result = InvokeResult.model_validate(await invoke(_test_ctx(handlers, []), PROJECT_PARAMS))

    campaign = (result.data or {})["campaigns"][0]
    assert campaign["verdict"] is None
    assert shown in campaign["reason"] and hidden not in campaign["reason"]
    assert shown in result.message and hidden not in result.message


async def test_test_result_only_reads_and_changes_nothing_in_google() -> None:
    invoke = _load_drill_invoke("ads-test-result")
    calls: Calls = []
    handlers = {"ads_test_result": lambda _args: _test_reading("CMP1", 100, 5, "CONTINUE")}

    await invoke(_test_ctx(handlers, calls), PROJECT_PARAMS)

    assert calls == [("ads_test_result", {"customer_id": ADS_CUSTOMER, "campaign_id": "CMP1", "project": PROJECT})]


async def test_the_100_click_drill_judges_no_verdict_and_reads_nothing_without_a_project_named() -> None:
    invoke = _load_drill_invoke("ads-test-result")
    calls: Calls = []
    handlers = {"ads_test_result": lambda _args: _test_reading("CMP1", 100, 5, "CONTINUE")}

    result = InvokeResult.model_validate(await invoke(_test_ctx(handlers, calls), ADS_PARAMS))

    campaign = (result.data or {})["campaigns"][0]
    assert calls == []
    assert campaign["verdict"] is None
    assert campaign["reason"]


ADS_READ_TOOLS = ("ads_test_result", "ads_budget_check", "ads_spend", "ads_search_terms", "ads_sign_up_count")


@pytest.mark.parametrize("drill_id", ["ads-test-result", "ads-spend-check", "ads-daily-report"])
async def test_blank_customer_id_reaches_the_cli_and_reports_not_linked(drill_id: str) -> None:
    invoke = _load_drill_invoke(drill_id)
    calls: Calls = []
    handlers = {tool: lambda _args: _cli_failed("NotLinked") for tool in ADS_READ_TOOLS}
    handlers["ads_pause_campaign"] = PAUSED
    ctx = FakeContext(drill_id, DRILLS_ROOT / drill_id, _marketing(handlers, calls))

    result = InvokeResult.model_validate(await invoke(ctx, PROJECT_PARAMS | {"customer_id": ""}))

    assert calls and all(arguments["customer_id"] == "" for _, arguments in calls)
    assert result.status == "ok"
    assert "not linked" in (result.message or "")
    assert all(tool != "ads_pause_campaign" for tool, _ in calls)
