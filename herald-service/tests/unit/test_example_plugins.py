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

from battuta_herald.config import JOB_NAME_PATTERN, HeraldError
from battuta_herald.plugins import PluginRegistry, validate_invoke_ast
from battuta_herald.schemas import InvokeResult
from battuta_herald.sdk import CmdResult, DecisionResult

PLUGINS_ROOT = Path(__file__).resolve().parents[2] / "plugins"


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
    plugin_id: str
    plugin_dir: Path
    run_cmd_handler: Any
    decide_handler: Any = None
    schedule_handler: Any = None
    dry_run: bool = False
    job_id: str = "job-test"
    run_id: str = "run-test"
    state: FakeState = field(default_factory=FakeState)
    cmd_calls: list[list[str]] = field(default_factory=list)
    decide_calls: list[tuple[str, Any, str | None]] = field(default_factory=list)
    schedule_calls: list[dict[str, Any]] = field(default_factory=list)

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
        prompt: str,
        data: Any = None,
        *,
        urgency_hint: str | None = None,
    ) -> DecisionResult:
        self.decide_calls.append((prompt, data, urgency_hint))
        if self.decide_handler is None:
            return DecisionResult(notify=True, summary="Notify", reason="Default")
        return await self.decide_handler(prompt, data, urgency_hint)

    async def schedule(self, job: dict[str, Any]) -> dict[str, Any]:
        self.schedule_calls.append(dict(job))
        if self.schedule_handler is None:
            return {"action": "created", "id": f"job-{len(self.schedule_calls)}", **job}
        return await self.schedule_handler(job)


def _load_plugin_invoke(plugin_id: str) -> Any:
    plugin_file = PLUGINS_ROOT / plugin_id / "plugin.py"
    assert plugin_file.is_file(), f"Missing plugin.py for {plugin_id}"
    spec = importlib.util.spec_from_file_location(f"test_example_{plugin_id.replace('-', '_')}", plugin_file)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.invoke


async def test_all_six_plugins_register_ready_and_pass_ast_and_zero_deps(tmp_path: Path) -> None:
    copied = tmp_path / "plugins"
    shutil.copytree(PLUGINS_ROOT, copied)

    reg = PluginRegistry(copied, uv_bin="true")
    synced = await reg.sync_plugins()
    expected_ids = [
        "calendar-planner",
        "email-watch",
        "nightly-memory-dream",
        "pr-watch",
        "timed-nudge",
        "weekly-cos-stance",
    ]
    assert [p.plugin_id for p in synced] == expected_ids
    assert all(p.status == "ready" and p.errors == [] for p in synced)

    for script_id in ("pr-watch", "email-watch", "calendar-planner"):
        plugin_info = reg.get_plugin(script_id)
        assert plugin_info is not None
        assert plugin_info.plugin_file is not None
        assert plugin_info.pyproject_file is not None
        assert validate_invoke_ast(plugin_info.plugin_file.read_text(encoding="utf-8")) == []
        pyproject = tomllib.loads(plugin_info.pyproject_file.read_text(encoding="utf-8"))
        assert pyproject["project"]["dependencies"] == []


async def test_prompt_plugins_render_expected_parameters(tmp_path: Path) -> None:
    copied = tmp_path / "plugins"
    shutil.copytree(PLUGINS_ROOT, copied)

    reg = PluginRegistry(copied, uv_bin="true")
    await reg.sync_plugins()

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
    invoke = _load_plugin_invoke("pr-watch")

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

    pending_ctx = FakeContext("pr-watch", PLUGINS_ROOT / "pr-watch", pending_cmd)
    pending_res = InvokeResult.model_validate(await invoke(pending_ctx, {"pr": 42, "repo": "org/repo"}))
    assert pending_res.status == "ok"
    assert pending_res.notify is False
    assert pending_res.stop is False
    assert pending_ctx.cmd_calls[0][:4] == ["gh", "pr", "checks", "42"]
    assert "--repo" in pending_ctx.cmd_calls[0]

    async def empty_cmd(_cmd: list[str]) -> CmdResult:
        return CmdResult(returncode=0, stdout="[]", stderr="")

    empty_ctx = FakeContext("pr-watch", PLUGINS_ROOT / "pr-watch", empty_cmd)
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

    finished_ctx = FakeContext("pr-watch", PLUGINS_ROOT / "pr-watch", finished_cmd)
    finished_res = InvokeResult.model_validate(await invoke(finished_ctx, {"pr": "42", "required_only": True}))
    assert "--required" in finished_ctx.cmd_calls[0]
    assert finished_res.status == "ok"
    assert finished_res.notify is True
    assert finished_res.stop is True
    assert finished_res.data is not None
    assert "ci/lint" in (finished_res.message or "")

    async def failed_cmd(_cmd: list[str]) -> CmdResult:
        return CmdResult(returncode=1, stdout="", stderr="To get started with GitHub CLI, please run: gh auth login")

    failed_ctx = FakeContext("pr-watch", PLUGINS_ROOT / "pr-watch", failed_cmd)
    failed_res = InvokeResult.model_validate(await invoke(failed_ctx, {"pr": 42}))
    assert failed_res.status == "error"
    assert failed_res.error_code is not None

    async def missing_cmd(_cmd: list[str]) -> CmdResult:
        raise FileNotFoundError("gh")

    missing_ctx = FakeContext("pr-watch", PLUGINS_ROOT / "pr-watch", missing_cmd)
    missing_res = InvokeResult.model_validate(await invoke(missing_ctx, {}))
    assert missing_res.status == "error"
    assert missing_res.error_code is not None


async def test_email_watch_multi_account_cursor_batch_and_prompt(tmp_path: Path) -> None:
    invoke = _load_plugin_invoke("email-watch")
    copied = tmp_path / "plugins"
    shutil.copytree(PLUGINS_ROOT, copied)
    reg = PluginRegistry(copied, uv_bin="true")
    await reg.sync_plugins()

    mailbox: dict[str, list[dict[str, Any]]] = {
        "alice@example.com": [],
        "bob@work.org": [],
    }

    async def gog_handler(cmd: list[str]) -> CmdResult:
        if cmd[:3] == ["gog", "auth", "list"]:
            return CmdResult(
                returncode=0,
                stdout=json.dumps(
                    [
                        {"email": "alice@example.com", "services": ["gmail", "calendar"], "valid": True},
                        {"email": "bob@work.org", "services": ["gmail"], "valid": True},
                    ]
                ),
                stderr="",
            )
        account = cmd[cmd.index("--account") + 1]
        assert "--readonly" in cmd
        assert "--no-input" in cmd
        assert "--wrap-untrusted" in cmd
        return CmdResult(returncode=0, stdout=json.dumps({"threads": mailbox[account]}), stderr="")

    ctx = FakeContext("email-watch", PLUGINS_ROOT / "email-watch", gog_handler)

    # 0 emails across all accounts -> notify=False
    r0 = InvokeResult.model_validate(await invoke(ctx, {}))
    assert r0.status == "ok"
    assert r0.notify is False

    # New emails arrive on both accounts -> batch returned, per-account cursors updated
    mailbox["alice@example.com"] = [
        {"id": "a-1", "subject": "Invoice", "from": "billing@vendor.test", "date": "2026-12-06T09:00:00Z"}
    ]
    mailbox["bob@work.org"] = [
        {"id": "b-1", "subject": "Outage", "from": "ops@work.org", "date": "2026-12-06T09:05:00Z"}
    ]
    r1 = InvokeResult.model_validate(await invoke(ctx, {}))
    assert r1.status == "ok"
    assert r1.notify is True
    assert r1.data is not None
    assert r1.data["count"] == 2
    assert {item["account"] for item in r1.data["emails"]} == {"alice@example.com", "bob@work.org"}

    rendered = reg.render_prompt("email-watch", {"message": r1.message, "data": r1.data})
    assert "alice@example.com" in rendered
    assert "bob@work.org" in rendered

    # Repeat run with no new emails -> notify=False
    r2 = InvokeResult.model_validate(await invoke(ctx, {}))
    assert r2.status == "ok"
    assert r2.notify is False

    # One new email on bob@work.org only -> batch has only b-2
    mailbox["bob@work.org"].insert(
        0,
        {"id": "b-2", "subject": "Resolved", "from": "ops@work.org", "date": "2026-12-06T09:15:00Z"},
    )
    r3 = InvokeResult.model_validate(await invoke(ctx, {}))
    assert r3.status == "ok"
    assert r3.notify is True
    assert r3.data is not None
    assert [item["id"] for item in r3.data["emails"]] == ["b-2"]
    assert r3.data["emails"][0]["account"] == "bob@work.org"

    # Dry-run with item containing null account/id preserves normalized values and leaves state untouched.
    mailbox["alice@example.com"].insert(
        0,
        {"id": None, "threadId": "a-dry-1", "account": None, "subject": "Urgent", "from": "ceo@example.com"},
    )
    snapshot = json.loads(json.dumps(ctx.state.data))
    dry_ctx = FakeContext("email-watch", PLUGINS_ROOT / "email-watch", gog_handler, dry_run=True, state=FakeState(snapshot))
    r_dry = InvokeResult.model_validate(await invoke(dry_ctx, {}))
    assert r_dry.status == "ok"
    assert r_dry.notify is True
    assert r_dry.data is not None
    assert r_dry.data["emails"][0]["id"] == "a-dry-1"
    assert r_dry.data["emails"][0]["account"] == "alice@example.com"
    assert dry_ctx.state.data == ctx.state.data

    # Subsequent real run still processes a-dry-1 since dry-run did not advance cursors.
    r4 = InvokeResult.model_validate(await invoke(ctx, {}))
    assert r4.status == "ok"
    assert r4.notify is True
    assert r4.data is not None
    assert [item["id"] for item in r4.data["emails"]] == ["a-dry-1"]


@pytest.mark.parametrize("failure_mode", ["invalid_account_entry", "auth_check_exit", "gmail_auth_stderr"])
async def test_email_watch_surfaces_auth_expired_and_preserves_cursors(failure_mode: str) -> None:
    invoke = _load_plugin_invoke("email-watch")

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

    ctx = FakeContext("email-watch", PLUGINS_ROOT / "email-watch", gog_handler)
    res = InvokeResult.model_validate(await invoke(ctx, {}))
    assert res.status == "error"
    assert res.error_code == "auth_expired"
    # Cursors must not advance when another account fails in the same run.
    assert ctx.state.data == {}


async def test_calendar_planner_multi_account_decide_schedule_and_idempotency() -> None:
    invoke = _load_plugin_invoke("calendar-planner")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    keynote_start = now + timedelta(hours=2)
    lunch_start = now + timedelta(hours=4)

    async def gog_handler(cmd: list[str]) -> CmdResult:
        if cmd[:3] == ["gog", "auth", "list"]:
            return CmdResult(
                returncode=0,
                stdout=json.dumps(
                    [
                        {"email": "alice@example.com", "services": ["calendar"], "valid": True},
                        {"email": "bob@work.org", "services": ["calendar"], "valid": True},
                    ]
                ),
                stderr="",
            )
        account = cmd[cmd.index("--account") + 1]
        assert "--readonly" in cmd
        assert "--no-input" in cmd
        assert "--wrap-untrusted" in cmd
        if account == "alice@example.com":
            events = [
                {
                    "id": "evt-keynote",
                    "summary": "Keynote Talk",
                    "start": {"dateTime": keynote_start.isoformat()},
                    "status": "confirmed",
                },
                {
                    "id": "evt-allday",
                    "summary": "Company Holiday",
                    "start": {"date": keynote_start.date().isoformat()},
                    "status": "confirmed",
                },
            ]
        else:
            events = [
                {
                    "id": "evt-lunch",
                    "summary": "Casual Lunch",
                    "start": {"dateTime": lunch_start.isoformat()},
                    "status": "confirmed",
                },
                {
                    "id": "evt-cancelled",
                    "summary": "Cancelled Sync",
                    "start": {"dateTime": lunch_start.isoformat()},
                    "status": "cancelled",
                },
            ]
        return CmdResult(returncode=0, stdout=json.dumps({"events": events}), stderr="")

    async def decide_handler(_prompt: str, data: Any, _urgency: str | None) -> DecisionResult:
        title = (data or {}).get("summary", "")
        if title == "Keynote Talk":
            return DecisionResult(notify=True, summary="Prepare slides for Keynote Talk", reason="Important talk")
        return DecisionResult(notify=False, summary="No nudge needed", reason="Casual event")

    seen_keys: set[str] = set()

    async def schedule_handler(job: dict[str, Any]) -> dict[str, Any]:
        key = job["idempotency_key"]
        action = "skipped" if key in seen_keys else "created"
        seen_keys.add(key)
        return {"action": action, "id": "job-nudge-1", **job}

    # Seed a stale evaluated entry (>24h ago) to verify pruning on state update.
    stale_iso = (now - timedelta(hours=48)).isoformat()
    ctx = FakeContext(
        "calendar-planner",
        PLUGINS_ROOT / "calendar-planner",
        gog_handler,
        decide_handler=decide_handler,
        schedule_handler=schedule_handler,
        state=FakeState({"evaluated_events": {"old@example.com:evt-old:" + stale_iso: stale_iso}}),
    )

    first = InvokeResult.model_validate(await invoke(ctx, {}))
    assert first.status == "ok"
    assert first.notify is True
    assert len(ctx.decide_calls) == 2
    assert len(ctx.schedule_calls) == 1
    assert "old@example.com:evt-old:" + stale_iso not in ctx.state.data["evaluated_events"]
    assert len(ctx.state.data["evaluated_events"]) == 2

    scheduled = ctx.schedule_calls[0]
    assert scheduled["plugin_id"] == "timed-nudge"
    assert JOB_NAME_PATTERN.fullmatch(scheduled["name"])
    assert scheduled["idempotency_key"]
    assert scheduled["params"]["event"] == "Keynote Talk"
    assert scheduled["schedule"]["type"] == "once"
    scheduled_at = datetime.fromisoformat(scheduled["schedule"]["run_at"])
    assert scheduled_at == keynote_start - timedelta(minutes=15)

    # Second run with unchanged events makes 0 ctx.decide and 0 ctx.schedule calls -> notify=False
    second = InvokeResult.model_validate(await invoke(ctx, {}))
    assert second.status == "ok"
    assert second.notify is False
    assert len(ctx.decide_calls) == 2
    assert len(ctx.schedule_calls) == 1

    # dry_run=True evaluates without writing ctx.state or scheduling; lead_minutes=0 uses exact start time.
    dry_ctx = FakeContext(
        "calendar-planner",
        PLUGINS_ROOT / "calendar-planner",
        gog_handler,
        decide_handler=decide_handler,
        schedule_handler=schedule_handler,
        dry_run=True,
    )
    dry_res = InvokeResult.model_validate(await invoke(dry_ctx, {"lead_minutes": 0}))
    assert dry_res.status == "ok"
    assert dry_res.notify is True
    assert dry_ctx.state.data == {}
    assert len(dry_ctx.schedule_calls) == 0
    assert dry_res.data is not None
    assert datetime.fromisoformat(dry_res.data["newly_planned"][0]["run_at"]) == keynote_start


async def test_calendar_planner_surfaces_auth_expired_and_zero_events_and_missing_gog() -> None:
    invoke = _load_plugin_invoke("calendar-planner")

    async def auth_fail_cmd(cmd: list[str]) -> CmdResult:
        if cmd[:3] == ["gog", "auth", "list"]:
            return CmdResult(
                returncode=0,
                stdout=json.dumps([{"email": "alice@example.com", "services": ["calendar"], "valid": True}]),
                stderr="",
            )
        return CmdResult(returncode=1, stdout="", stderr="invalid_grant: Token has been expired or revoked")

    ctx = FakeContext("calendar-planner", PLUGINS_ROOT / "calendar-planner", auth_fail_cmd)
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

    empty_ctx = FakeContext("calendar-planner", PLUGINS_ROOT / "calendar-planner", empty_events_cmd)
    empty_res = InvokeResult.model_validate(await invoke(empty_ctx, {}))
    assert empty_res.status == "ok"
    assert empty_res.notify is False

    async def missing_gog_cmd(_cmd: list[str]) -> CmdResult:
        raise FileNotFoundError("gog")

    missing_ctx = FakeContext("calendar-planner", PLUGINS_ROOT / "calendar-planner", missing_gog_cmd)
    missing_res = InvokeResult.model_validate(await invoke(missing_ctx, {}))
    assert missing_res.status == "error"
    assert missing_res.error_code == "gog_missing"

    email_invoke = _load_plugin_invoke("email-watch")
    email_missing_ctx = FakeContext("email-watch", PLUGINS_ROOT / "email-watch", missing_gog_cmd)
    email_missing_res = InvokeResult.model_validate(await email_invoke(email_missing_ctx, {}))
    assert email_missing_res.status == "error"
    assert email_missing_res.error_code == "gog_missing"
