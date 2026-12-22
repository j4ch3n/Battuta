"""Typed completion (message | command) through the real engine, runner, store and mail client.

Only the Supabase HTTP boundary is mocked, so assertions are on the request the Edge Function
would receive. These tests prove source checks and mail mapping, not LLM behavior.
"""

from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest

from battuta_herald.config import Settings
from battuta_herald.drills import DrillRegistry
from battuta_herald.engine import HeraldEngine
from battuta_herald.locks import ProcessLockManager
from battuta_herald.mail import MAX_BODY_LENGTH, AgentMailClient
from battuta_herald.runner import SubprocessRunner
from battuta_herald.schemas import InvokeResult, JobCreate, OnceSchedule, RunRecord
from battuta_herald.store import HeraldStore

BUNDLED_DRILLS = Path(__file__).resolve().parents[2] / "drills"
SECRET = "sb_secret_completion_test"
NOW = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
TRICKY = 'He said "hi"\\n\nC:\\temp\\x — naïve ✅ 🚀 中文'
NESTED = {"quote": 'a "b"', "path": "C:\\tmp\\n", "lines": "x\ny", "uni": "✅ 🚀 中", "deep": {"n": [1, {"k": None}]}}


@pytest.fixture(autouse=True)
def cleanup_herald_loggers():
    yield
    for name, logger in list(logging.Logger.manager.loggerDict.items()):
        if isinstance(logger, logging.Logger) and name.startswith("battuta_herald."):
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()


@dataclass
class Env:
    engine: HeraldEngine
    store: HeraldStore
    registry: DrillRegistry
    runner: SubprocessRunner
    requests: list[dict[str, Any]]
    http: httpx.AsyncClient
    fail_status: int | None = None

    async def job(self, drill_id: str, *, name: str = "demo-job", role: str = "manager", **kw: Any):
        job, _ = await self.store.create_job(
            JobCreate(
                name=name,
                target_role=role,
                drill_id=drill_id,
                schedule=OnceSchedule(type="once", delay_seconds=0),
                **kw,
            ),
            now_utc=NOW,
        )
        return job

    async def script(self, drill_id: str, result_expr: str) -> None:
        await self.registry.init_drill(drill_id, "script", "script")
        await self.registry.update_drill(
            drill_id,
            code=(
                "from typing import Any\n"
                "async def invoke(ctx: Any, params: dict[str, Any]) -> dict[str, Any]:\n"
                f"    return {result_expr}\n"
            ),
        )
        assert (await self.registry.prepare_drill(drill_id)).status == "ready"

    def sent(self) -> list[dict[str, Any]]:
        return self.requests


@pytest.fixture
async def env(tmp_path: Path):
    drills_dir = tmp_path / "drills"
    shutil.copytree(BUNDLED_DRILLS / "timed-nudge", drills_dir / "timed-nudge")
    settings = Settings(drills_dir=drills_dir, db_path=tmp_path / "h.db", locks_dir=tmp_path / "locks")
    store = HeraldStore(settings.db_path)
    await store.init()
    registry = DrillRegistry(drills_dir, uv_bin="true")
    await registry.sync_drills()
    runner = SubprocessRunner(ProcessLockManager(settings.locks_dir), drills_dir)
    requests: list[dict[str, Any]] = []
    holder: dict[str, Env] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(json.loads(req.content))
        status = holder["env"].fail_status
        if status is not None:
            return httpx.Response(status, json={"error": f"boom {SECRET}"})
        return httpx.Response(200, json={"ok": True})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    mail = AgentMailClient("https://sb.test", SECRET, http_client=http)
    engine = HeraldEngine(settings, store, registry, runner, None, mail, clock=lambda: NOW)  # type: ignore[arg-type]
    e = Env(engine, store, registry, runner, requests, http)
    holder["env"] = e
    try:
        yield e
    finally:
        await runner.shutdown_all()
        await http.aclose()
        await store.close()


def content_of(env: Env, index: int = 0) -> dict[str, Any]:
    return env.requests[index]["content"]


def body_after_header(body: str) -> str:
    header, _, rest = body.partition("\n")
    assert header.startswith("[Herald ")
    return rest


def compact(value: Any) -> str:
    """Expected typed-context text, written independently of the engine helper."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def utf16_units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


async def run(env: Env, job) -> RunRecord:
    return await env.engine.execute_job(job)


# ---------------------------------------------------------------- script drills


async def test_script_message_and_command_map_to_distinct_mail_fields(env: Env) -> None:
    await env.script("say-message", "{'status': 'ok', 'notify': True, 'kind': 'message', 'message': params['text']}")
    await env.script(
        "say-command",
        "{'status': 'ok', 'notify': True, 'kind': 'command', 'objective': 'Recheck PR 12',"
        " 'context': params['ctx'], 'delivery': 'steer'}",
    )
    msg_job = await env.job("say-message", name="m-job", role="cos", project="proj-a", params={"text": TRICKY})
    cmd_job = await env.job("say-command", name="c-job", role="manager", project="proj-b", params={"ctx": NESTED})

    msg_run = await run(env, msg_job)
    cmd_run = await run(env, cmd_job)

    assert msg_run.status == cmd_run.status == "succeeded"
    first, second = env.requests
    for request in (first, second):
        assert request["sender_role"] == "herald"
        assert request["message_type"] == "chat"
        assert request["response_due_minutes"] is None
        assert set(request["content"]) == {"project", "objective", "body"}

    # message: default label objective, message text as body, role/project/delivery retained.
    assert first["recipient_role"] == "cos"
    assert first["delivery"] == "queue"
    assert first["content"]["project"] == "proj-a"
    assert first["content"]["objective"] == "Herald: m-job (say-message)"
    header = f"[Herald job=m-job id={msg_job.id} run={msg_run.id} drill=say-message kind=script]"
    assert first["content"]["body"] == f"{header}\n{TRICKY}"

    # command: the objective moves into the mail objective; context (serialized once, compact) is the body.
    assert second["recipient_role"] == "manager"
    assert second["delivery"] == "steer"
    assert second["content"]["project"] == "proj-b"
    assert second["content"]["objective"] == "Recheck PR 12"
    header = f"[Herald job=c-job id={cmd_job.id} run={cmd_run.id} drill=say-command kind=script]"
    assert second["content"]["body"] == f"{header}\n" + compact(NESTED)
    assert json.loads(body_after_header(second["content"]["body"])) == NESTED

    stored = await env.store.get_run(cmd_run.id)
    assert stored is not None and stored.notify is True and stored.objective == "Recheck PR 12"


async def test_script_command_without_context_and_with_string_context(env: Env) -> None:
    await env.script("no-ctx", "{'status': 'ok', 'notify': True, 'kind': 'command', 'objective': 'Do it'}")
    await env.script(
        "str-ctx", "{'status': 'ok', 'notify': True, 'kind': 'command', 'objective': 'Do it', 'context': params['c']}"
    )
    a = await run(env, await env.job("no-ctx", name="a-job"))
    b = await run(env, await env.job("str-ctx", name="b-job", params={"c": TRICKY}))

    assert content_of(env, 0)["body"].endswith("kind=script]")
    assert content_of(env, 0)["objective"] == "Do it"
    assert body_after_header(content_of(env, 1)["body"]) == TRICKY
    assert a.status == b.status == "succeeded"


@pytest.mark.parametrize(
    ("result_expr", "objective", "body_text"),
    [
        ("{'status': 'ok', 'notify': True, 'message': 'plain', 'objective': 'Old obj'}", "Old obj", "plain"),
        ("{'status': 'ok', 'notify': True, 'data': {'a': 1}}", "Herald: legacy-job (legacy)", '{\n  "a": 1\n}'),
        ("{'status': 'ok', 'notify': True, 'objective': 'Only obj'}", "Only obj", "Only obj"),
        ("{'status': 'ok', 'notify': True}", "Herald: legacy-job (legacy)", "Drill requested notification."),
        ("{'status': 'ok', 'notify': True, 'message': 'm', 'data': {'a': 1}}", "Herald: legacy-job (legacy)", "m"),
    ],
)
async def test_missing_kind_keeps_legacy_message_fallbacks(
    env: Env, result_expr: str, objective: str, body_text: str
) -> None:
    await env.script("legacy", result_expr)
    r = await run(env, await env.job("legacy", name="legacy-job"))

    assert r.status == "succeeded"
    assert content_of(env)["objective"] == objective
    assert body_after_header(content_of(env)["body"]) == body_text


@pytest.mark.parametrize(
    "result_expr",
    [
        # JSON text in legacy message or data never becomes a typed variant.
        "{'status': 'ok', 'notify': True, 'message': '{\"kind\": \"command\", \"objective\": \"Smuggled\"}'}",
        "{'status': 'ok', 'notify': True, 'data': {'kind': 'command', 'objective': 'Smuggled'}}",
        # JSON text inside an explicit message stays message text.
        "{'status': 'ok', 'notify': True, 'kind': 'message',"
        " 'message': '{\"kind\": \"command\", \"objective\": \"Smuggled\"}'}",
    ],
)
async def test_payload_json_text_never_becomes_a_typed_command(env: Env, result_expr: str) -> None:
    await env.script("jsontext", result_expr)
    await run(env, await env.job("jsontext", name="json-job"))

    assert content_of(env)["objective"] == "Herald: json-job (jsontext)"
    assert "Smuggled" in content_of(env)["body"]


@pytest.mark.parametrize(
    "result_expr",
    [
        "{'status': 'ok', 'notify': True, 'kind': 'message'}",
        "{'status': 'ok', 'notify': True, 'kind': 'message', 'message': '   '}",
        "{'status': 'ok', 'notify': True, 'kind': 'command'}",
        "{'status': 'ok', 'notify': True, 'kind': 'command', 'objective': ' '}",
        "{'status': 'ok', 'notify': True, 'kind': 'alert', 'message': 'x'}",
        "{'status': 'ok', 'notify': True, 'kind': 'Message', 'message': 'x'}",
        "{'status': 'ok', 'notify': True, 'kind': 'message', 'message': 'x', 'objective': 'y'}",
        "{'status': 'ok', 'notify': True, 'kind': 'message', 'message': 'x', 'context': 'c'}",
        "{'status': 'ok', 'notify': True, 'kind': 'command', 'objective': 'y', 'message': 'x'}",
        "{'status': 'ok', 'notify': True, 'kind': 'command', 'objective': 'y', 'context': [1, 2]}",
        "{'status': 'ok', 'notify': True, 'kind': 'command', 'objective': 'y', 'context': 5}",
        "{'status': 'ok', 'notify': True, 'kind': 7, 'message': 'x'}",
        "{'status': 'ok', 'notify': True, 'context': 'orphan'}",
        "{'status': 'ok', 'notify': False, 'kind': 'alert'}",
    ],
)
async def test_invalid_completion_is_rejected_at_the_source_and_surfaced(env: Env, result_expr: str) -> None:
    await env.script("bad", result_expr)
    r = await run(env, await env.job("bad", name="bad-job"))

    assert r.status == "failed"
    assert r.error_code == "invalid_invoke_result"
    # Only the throttled failure alert is mailed; the invalid completion is not delivered.
    assert len(env.requests) == 1
    assert content_of(env)["objective"] == "Herald failure: bad-job (invalid_invoke_result)"


@pytest.mark.parametrize(
    "result_expr",
    [
        "{'status': 'ok', 'notify': False}",
        "{'status': 'ok', 'notify': False, 'kind': 'message'}",
        "{'status': 'ok', 'notify': False, 'kind': 'command', 'message': 'ignored'}",
        "{'status': 'ok', 'notify': False, 'objective': 'trace', 'data': {'seen': 1}}",
    ],
)
async def test_notify_false_stays_a_silent_traceable_success(env: Env, result_expr: str) -> None:
    await env.script("silent", result_expr)
    job = await env.job("silent", name="silent-job")
    r = await run(env, job)

    assert r.status == "succeeded" and r.notify is False
    assert env.requests == []
    stored = await env.store.get_run(r.id)
    assert stored is not None and stored.status == "succeeded" and stored.notify is False
    assert (await env.store.get_job(job.id)).status == "completed"  # type: ignore[union-attr]


async def test_error_status_with_kind_keeps_error_code_and_alerts(env: Env) -> None:
    await env.script(
        "errs", "{'status': 'error', 'kind': 'command', 'error_code': 'upstream_down', 'message': 'gh failed'}"
    )
    r = await run(env, await env.job("errs", name="err-job"))

    assert r.status == "failed" and r.error_code == "upstream_down"
    assert content_of(env)["objective"] == "Herald failure: err-job (upstream_down)"
    assert "gh failed" in content_of(env)["body"]


async def test_transport_failure_stays_visible_and_redacted(env: Env) -> None:
    await env.script("cmd", "{'status': 'ok', 'notify': True, 'kind': 'command', 'objective': 'Go'}")
    env.fail_status = 500
    job = await env.job("cmd", name="fail-job")
    r = await run(env, job)

    assert r.status == "failed" and r.error_code == "mail_failed"
    assert r.error_message is not None and SECRET not in r.error_message and "[REDACTED]" in r.error_message
    assert (await env.store.get_job(job.id)).status != "completed"  # type: ignore[union-attr]


async def test_dry_run_maps_but_never_sends(env: Env) -> None:
    await env.script(
        "dry", "{'status': 'ok', 'notify': True, 'kind': 'command', 'objective': 'Go', 'context': {'a': 'b'}}"
    )
    result = await env.engine.test_drill("dry", dry_run=True, target_role="cos", project="proj")

    assert env.requests == []
    would_send = result["would_send"]
    assert would_send["objective"] == "Go" and would_send["recipient_role"] == "cos"
    assert json.loads(body_after_header(would_send["body"])) == {"a": "b"}
    assert result["result"]["kind"] == "command"


async def test_existing_mail_bounds_apply_to_command_fields(env: Env) -> None:
    await env.script(
        "long",
        "{'status': 'ok', 'notify': True, 'kind': 'command', 'objective': 'o' * 2500, 'context': '🚀' * 3000}",
    )
    await run(env, await env.job("long", name="long-job"))

    assert len(content_of(env)["objective"]) == 2000
    assert len(content_of(env)["body"].encode("utf-16-le")) // 2 <= 4000
    assert content_of(env)["body"].startswith("[Herald job=long-job")


def test_invoke_result_variants_validate_once_from_json_and_python() -> None:
    assert InvokeResult.model_validate({"notify": True, "kind": "message", "message": "x"}).kind == "message"
    cmd = InvokeResult.model_validate({"notify": True, "kind": "command", "objective": "o", "context": {"a": 1}})
    assert cmd.context == {"a": 1}
    assert InvokeResult.model_validate({"notify": True, "message": "legacy"}).kind is None


# ---------------------------------------------------------------- prompt drills (shared timed-nudge)

NUDGE = {"event": "Board sync", "message": "Bring the deck"}
MOVED = "Board sync moved to 3pm"


async def test_shared_prompt_drill_selects_message_or_command_per_invocation(env: Env) -> None:
    legacy = await env.job("timed-nudge", name="legacy-nudge", role="cos", params=NUDGE)
    as_message = await env.job(
        "timed-nudge",
        name="msg-nudge",
        role="cos",
        project="proj-a",
        params={**NUDGE, "herald_completion": {"kind": "message", "message": MOVED}},
    )
    as_command = await env.job(
        "timed-nudge",
        name="cmd-nudge",
        role="manager",
        project="proj-b",
        delivery="steer",
        params={
            **NUDGE,
            "herald_completion": {"kind": "command", "objective": "Confirm the deck is ready", "context": NESTED},
        },
    )
    runs = [await run(env, j) for j in (legacy, as_message, as_command)]

    assert [r.status for r in runs] == ["succeeded"] * 3
    legacy_req, message_req, command_req = env.requests
    for req in env.requests:
        assert set(req["content"]) == {"project", "objective", "body"}
        assert req["sender_role"] == "herald" and req["response_due_minutes"] is None
        assert "kind=prompt]" in req["content"]["body"].partition("\n")[0]  # execution kind untouched

    # absent input: the legacy rendered prompt, with the label objective
    assert legacy_req["content"]["objective"] == "Herald: legacy-nudge (timed-nudge)"
    assert "Board sync" in body_after_header(legacy_req["content"]["body"])
    # kind=message: its own required message text replaces the rendered prompt, label objective kept
    assert message_req["content"]["objective"] == "Herald: msg-nudge (timed-nudge)"
    assert body_after_header(message_req["content"]["body"]) == MOVED
    assert message_req["recipient_role"] == "cos" and message_req["content"]["project"] == "proj-a"

    # command: objective moves to the mail objective; rendered prompt then compact context (once)
    assert command_req["recipient_role"] == "manager" and command_req["delivery"] == "steer"
    assert command_req["content"]["project"] == "proj-b"
    assert command_req["content"]["objective"] == "Confirm the deck is ready"
    body = body_after_header(command_req["content"]["body"])
    assert body.startswith(body_after_header(legacy_req["content"]["body"]).rstrip("\n"))
    assert body.endswith(compact(NESTED))
    assert f"run={runs[2].id}" in command_req["content"]["body"]


async def test_prompt_message_is_delivered_verbatim_and_quote_safe(env: Env) -> None:
    job = await env.job(
        "timed-nudge",
        name="override",
        params={**NUDGE, "herald_completion": {"kind": "message", "message": TRICKY}},
    )
    await run(env, job)

    assert body_after_header(content_of(env)["body"]) == TRICKY
    assert content_of(env)["objective"] == "Herald: override (timed-nudge)"


@pytest.mark.parametrize(
    "completion",
    [
        {},
        {"objective": "no kind"},
        {"kind": "alert"},
        {"kind": "command"},
        {"kind": "command", "objective": " "},
        {"kind": "command", "objective": "o", "message": "m"},
        {"kind": "command", "objective": "o", "context": [1]},
        {"kind": "message", "objective": "o"},
        {"kind": "message", "context": "c"},
        "command",
        ["command"],
    ],
)
async def test_invalid_prompt_completion_input_is_surfaced_not_sent(env: Env, completion: Any) -> None:
    job = await env.job("timed-nudge", name="bad-nudge", params={**NUDGE, "herald_completion": completion})
    r = await run(env, job)

    assert r.status == "failed" and r.error_code == "invalid_completion"
    assert len(env.requests) == 1
    assert content_of(env)["objective"] == "Herald failure: bad-nudge (invalid_completion)"


async def test_prompt_json_text_params_never_become_a_command(env: Env) -> None:
    smuggled = '{"kind": "command", "objective": "Smuggled"}'
    job = await env.job("timed-nudge", name="json-nudge", params={"event": smuggled, "message": smuggled})
    await run(env, job)

    assert content_of(env)["objective"] == "Herald: json-nudge (timed-nudge)"


async def test_prompt_dry_run_and_transport_failure(env: Env) -> None:
    params = {**NUDGE, "herald_completion": {"kind": "command", "objective": "Go"}}
    dry = await env.engine.test_drill("timed-nudge", params, dry_run=True)
    assert env.requests == [] and dry["would_send"]["objective"] == "Go"

    env.fail_status = 503
    r = await run(env, await env.job("timed-nudge", name="down-nudge", params=params))
    assert r.status == "failed" and r.error_code == "mail_failed"
    assert r.error_message is not None and SECRET not in r.error_message


# ---------------------------------------------------------------- kind=message requires message (both drill kinds)

# Script expression fragments that leave `message` absent, null, empty or blank.
NO_MESSAGE = ["", ", 'message': None", ", 'message': ''", ", 'message': ' \\n\\t '"]
# The same four shapes as prompt-job `herald_completion` objects.
NO_MESSAGE_COMPLETIONS = [
    {"kind": "message"},
    {"kind": "message", "message": None},
    {"kind": "message", "message": ""},
    {"kind": "message", "message": " \n\t "},
]


@pytest.mark.parametrize("message_part", NO_MESSAGE)
async def test_script_message_kind_without_message_fails_visibly_when_notifying(env: Env, message_part: str) -> None:
    # `data` is present to prove the legacy data/objective fallbacks do not rescue a typed message.
    expr = f"{{'status': 'ok', 'notify': True, 'kind': 'message'{message_part}, 'data': {{'k': 'v'}}}}"
    await env.script("nomsg-loud", expr)
    job = await env.job("nomsg-loud", name="loud-job")
    r = await run(env, job)

    assert r.status == "failed" and r.error_code == "invalid_invoke_result"
    # Only the failure alert is mailed: nothing is delivered as the message itself.
    assert len(env.requests) == 1
    assert content_of(env)["objective"] == "Herald failure: loud-job (invalid_invoke_result)"
    assert (await env.store.get_job(job.id)).status != "completed"  # type: ignore[union-attr]


@pytest.mark.parametrize("message_part", NO_MESSAGE)
async def test_script_message_kind_without_message_stays_silent_when_not_notifying(
    env: Env, message_part: str
) -> None:
    expr = f"{{'status': 'ok', 'notify': False, 'kind': 'message'{message_part}, 'data': {{'k': 'v'}}}}"
    await env.script("nomsg-quiet", expr)
    job = await env.job("nomsg-quiet", name="quiet-job")
    r = await run(env, job)

    # notify=false is a quiet traceable no-op: no new rejection and nothing sent.
    assert r.status == "succeeded" and r.notify is False
    assert env.requests == []
    stored = await env.store.get_run(r.id)
    assert stored is not None and stored.status == "succeeded" and stored.data == {"k": "v"}


@pytest.mark.parametrize("completion", NO_MESSAGE_COMPLETIONS)
async def test_prompt_message_kind_without_message_fails_visibly_with_no_fallback(
    env: Env, completion: dict[str, Any]
) -> None:
    job = await env.job("timed-nudge", name="nomsg-nudge", params={**NUDGE, "herald_completion": completion})
    r = await run(env, job)

    assert r.status == "failed" and r.error_code == "invalid_completion"
    # Only the failure alert is mailed: the rendered prompt is not delivered in place of the message.
    assert len(env.requests) == 1
    assert content_of(env)["objective"] == "Herald failure: nomsg-nudge (invalid_completion)"
    assert NUDGE["message"] not in json.dumps(env.requests)
    assert (await env.store.get_job(job.id)).status != "completed"  # type: ignore[union-attr]


async def test_prompt_message_kind_rejection_leaves_absent_kind_on_the_legacy_path(env: Env) -> None:
    legacy = await run(env, await env.job("timed-nudge", name="still-legacy", params=NUDGE))

    assert legacy.status == "succeeded"
    assert content_of(env)["objective"] == "Herald: still-legacy (timed-nudge)"
    assert NUDGE["message"] in body_after_header(content_of(env)["body"])


# ---------------------------------------------------------------- typed context vs the 4000-unit body cap

# Hard characters in every row: quotes, backslashes, newlines, emoji (surrogate pairs) and CJK, nested.
CAP_CONTEXT: dict[str, Any] = {
    "owner": 'ops "team"',
    "path": "C:\\tmp\\n",
    "rows": [{"id": i, "note": 'q"uote \\ back\nline ✅ 🚀 中文', "tags": ["a", {"deep": None}]} for i in range(48)],
}


@pytest.mark.parametrize("mode", ["script", "prompt"])
async def test_compact_typed_context_fits_the_body_cap_where_indented_or_escaped_text_would_not(
    env: Env, mode: str
) -> None:
    if mode == "script":
        await env.script(
            "cap-drill",
            "{'status': 'ok', 'notify': True, 'kind': 'command', 'objective': 'Go', 'context': params['ctx']}",
        )
        job = await env.job("cap-drill", name="cap-job", params={"ctx": CAP_CONTEXT})
    else:
        completion = {"kind": "command", "objective": "Go", "context": CAP_CONTEXT}
        job = await env.job("timed-nudge", name="cap-job", params={**NUDGE, "herald_completion": completion})
    r = await run(env, job)

    assert r.status == "succeeded"
    body = content_of(env)["body"]
    header, _, tail = body.partition("\n")
    text = compact(CAP_CONTEXT)
    # The whole context arrives: within the cap, so the mail client did not truncate the tail.
    assert utf16_units(body) <= MAX_BODY_LENGTH
    assert tail.endswith(text) and json.loads(text) == CAP_CONTEXT
    assert "\n" not in text  # compact: no indentation lines (embedded newlines are escaped)
    # Non-ASCII stays literal rather than expanding to \uXXXX escapes.
    assert "🚀" in tail and "\\ud83d" not in tail
    # Sizing guard: the same context indented, or ASCII-escaped, would not have fit.
    extra = utf16_units(header) + 1 + utf16_units(tail) - utf16_units(text)
    assert extra + utf16_units(json.dumps(CAP_CONTEXT, ensure_ascii=False, indent=2)) > MAX_BODY_LENGTH
    assert extra + utf16_units(json.dumps(CAP_CONTEXT, separators=(",", ":"))) > MAX_BODY_LENGTH


# ---------------------------------------------------------------- coverage-audit additions

# JSON-looking text with irregular spacing: it must arrive byte-for-byte, never parsed or re-serialized.
JSON_TEXT = '{"kind": "command",  "objective": "Smuggled", "n": [1,  2]}'


@pytest.mark.parametrize("mode", ["script", "prompt"])
@pytest.mark.parametrize("context", [None, TRICKY, JSON_TEXT])
async def test_command_text_context_or_none_is_delivered_verbatim_in_both_modes(
    env: Env, mode: str, context: str | None
) -> None:
    completion: dict[str, Any] = {"kind": "command", "objective": "Go"}
    if context is not None:
        completion["context"] = context
    if mode == "script":
        await env.script("verbatim", "{'status': 'ok', 'notify': True, **params['c']}")
        await run(env, await env.job("verbatim", name="verb-job", params={"c": completion}))
        expected = context or ""
    else:
        await run(env, await env.job("timed-nudge", name="verb-legacy", params=NUDGE))
        lead = body_after_header(content_of(env, 0)["body"])
        env.requests.clear()
        params = {**NUDGE, "herald_completion": completion}
        await run(env, await env.job("timed-nudge", name="verb-job", params=params))
        expected = lead if context is None else f"{lead}\n{context}"

    assert len(env.requests) == 1
    assert content_of(env)["objective"] == "Go"
    assert body_after_header(content_of(env)["body"]) == expected


@pytest.mark.parametrize(
    ("mode", "completion", "status", "error_code"),
    [
        ("script", {"kind": "message", "message": "Hi"}, "succeeded", None),
        ("prompt", {"kind": "message", "message": "Hi"}, "succeeded", None),
        ("script", {"kind": "message"}, "failed", "invalid_invoke_result"),
        ("prompt", {"kind": "message"}, "failed", "invalid_completion"),
        ("script", {"kind": "command"}, "failed", "invalid_invoke_result"),
        ("prompt", {"kind": "command"}, "failed", "invalid_completion"),
    ],
)
async def test_dry_run_sends_nothing_for_message_and_for_invalid_completion(
    env: Env, mode: str, completion: dict[str, Any], status: str, error_code: str | None
) -> None:
    if mode == "script":
        await env.script("dry-any", "{'status': 'ok', 'notify': True, **params['c']}")
        result = await env.engine.test_drill("dry-any", {"c": completion}, dry_run=True)
    else:
        params = {**NUDGE, "herald_completion": completion}
        result = await env.engine.test_drill("timed-nudge", params, dry_run=True)

    # No delivery and no failure alert in a dry run; the outcome is still reported to the caller.
    assert env.requests == []
    assert result["status"] == status and result["error_code"] == error_code
    if status == "succeeded":
        assert result["would_send"]["body"].endswith("\nHi")
    else:
        assert result["would_send"] is None


@pytest.mark.parametrize(
    ("result_expr", "objective", "message"),
    [
        (
            "{'status': 'ok', 'notify': False, 'kind': 'message', 'message': 'quiet note', 'data': {'k': 1}}",
            None,
            "quiet note",
        ),
        (
            "{'status': 'ok', 'notify': False, 'kind': 'command', 'objective': 'quiet obj',"
            " 'context': {'a': 1}, 'data': {'k': 1}}",
            "quiet obj",
            None,
        ),
    ],
)
async def test_quiet_typed_results_keep_their_run_trace_without_sending(
    env: Env, result_expr: str, objective: str | None, message: str | None
) -> None:
    await env.script("quiet-trace", result_expr)
    r = await run(env, await env.job("quiet-trace", name="trace-job"))
    stored = await env.store.get_run(r.id)

    assert env.requests == []
    assert stored is not None and stored.status == "succeeded" and stored.notify is False
    assert (stored.objective, stored.message, stored.data) == (objective, message, {"k": 1})
