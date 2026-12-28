from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from battuta_herald.assessment import GENERATE_ATTEMPTS, GENERATE_URL, AssessmentClient
from battuta_herald.config import HeraldError

_SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}


def _transport(responses: list[httpx.Response | Exception], seen: list[httpx.Request]) -> httpx.MockTransport:
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return httpx.MockTransport(handler)


def _envelope(text: str | None, *, status: str = "completed", steps: list[Any] | None = None) -> dict[str, Any]:
    """Synthetic documented Interactions response: a completed interaction whose final step is model_output."""
    if steps is None:
        content = [] if text is None else [{"type": "text", "text": text}]
        steps = [{"type": "user_input", "content": [{"type": "text", "text": "synthetic"}]}, {"type": "model_output", "content": content}]
    return {"id": "synthetic-1", "object": "interaction", "status": status, "steps": steps}


def _ok(obj: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json=_envelope(json.dumps(obj)))


def _client(responses: list[httpx.Response | Exception], seen: list[httpx.Request], model: str | None = "test-model") -> AssessmentClient:
    return AssessmentClient(
        "key-123",
        model,
        transport=_transport(responses, seen),
        backoff_seconds=(0.0,),
    )


async def test_request_uses_configured_model_schema_and_revision_header() -> None:
    seen: list[httpx.Request] = []
    result = await _client([_ok({"n": 3})], seen).assess("Pick a number", schema=_SCHEMA, data={"title": "x"})

    assert result == json.dumps({"n": 3})
    body = json.loads(seen[0].content)
    assert body["model"] == "test-model"
    assert body["response_format"] == {"type": "text", "mime_type": "application/json", "schema": _SCHEMA}
    assert "Pick a number" in body["input"] and '"title": "x"' in body["input"]
    assert seen[0].url == GENERATE_URL
    assert seen[0].headers["Authorization"] == "Bearer key-123"
    assert seen[0].headers["Api-Revision"]


async def test_text_request_sends_no_response_format() -> None:
    seen: list[httpx.Request] = []
    result = await _client([httpx.Response(200, json=_envelope("Hello there"))], seen).assess("Say hi")

    assert result == "Hello there"
    body = json.loads(seen[0].content)
    assert "response_format" not in body
    assert "Say hi" in body["input"]


async def test_missing_model_is_rejected_before_any_request() -> None:
    seen: list[httpx.Request] = []
    with pytest.raises(HeraldError) as exc:
        await _client([], seen, model=None).assess("p", schema=_SCHEMA)
    assert exc.value.code == "assessment_unavailable"
    assert seen == []


async def test_transient_failures_are_retried_up_to_three_attempts() -> None:
    seen: list[httpx.Request] = []
    responses: list[httpx.Response | Exception] = [
        httpx.Response(503),
        httpx.TimeoutException("slow"),
        _ok({"n": 1}),
    ]
    assert await _client(responses, seen).assess("p", schema=_SCHEMA) == _GOOD
    assert len(seen) == GENERATE_ATTEMPTS


async def test_transient_failure_on_every_attempt_raises_after_three_attempts() -> None:
    seen: list[httpx.Request] = []
    responses: list[httpx.Response | Exception] = [httpx.Response(429)] * GENERATE_ATTEMPTS
    with pytest.raises(HeraldError) as exc:
        await _client(responses, seen).assess("p", schema=_SCHEMA)
    assert exc.value.code == "assessment_failed"
    assert len(seen) == GENERATE_ATTEMPTS


async def test_client_error_is_not_retried() -> None:
    seen: list[httpx.Request] = []
    with pytest.raises(HeraldError) as exc:
        await _client([httpx.Response(400)], seen).assess("p", schema=_SCHEMA)
    assert exc.value.code == "assessment_failed"
    assert len(seen) == 1


_GOOD = json.dumps({"n": 1})
_MODEL_STEP = {"type": "model_output", "content": [{"type": "text", "text": _GOOD}]}
_SENTINEL = "SYNTHETIC-RAW-PAYLOAD-MARKER"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json=_envelope(_GOOD, status="error")),
        httpx.Response(200, json=_envelope(_GOOD, status="in_progress")),
        httpx.Response(200, json=_envelope(_GOOD, status="incomplete")),
        httpx.Response(200, json={"id": "synthetic-1", "steps": [_MODEL_STEP]}),
        httpx.Response(200, json=_envelope(None, steps=[_MODEL_STEP, {"type": "thought", "summary": []}])),
        httpx.Response(200, json=_envelope(None, steps=[{"type": "user_input", "content": [{"type": "text", "text": _GOOD}]}])),
        httpx.Response(200, json={"id": "synthetic-1", "status": "completed"}),
        httpx.Response(200, json=_envelope(None, steps=[])),
        httpx.Response(200, json=_envelope(None, steps="nope")),
        httpx.Response(200, json=_envelope(None, steps=["nope"])),
        httpx.Response(200, json=_envelope("")),
        httpx.Response(200, json=_envelope("   ")),
        httpx.Response(200, json=_envelope(None)),
        httpx.Response(200, json=_envelope(None, steps=[{"type": "model_output"}])),
        httpx.Response(200, json=_envelope(None, steps=[{"type": "model_output", "content": [{"type": "image", "data": "x"}]}])),
        httpx.Response(200, json=_envelope(None, steps=[{"type": "model_output", "content": [{"type": "text", "text": 5}]}])),
        httpx.Response(200, json={"output_text": _GOOD}),
        httpx.Response(200, json={"output_text": _GOOD, "status": "completed", "steps": []}),
        httpx.Response(200, json={"no_text": True}),
        httpx.Response(200, json=[_envelope(_GOOD)]),
        httpx.Response(200, json="text"),
        httpx.Response(200, content=b"<html>"),
        httpx.Response(200, content=b""),
    ],
)
async def test_unusable_model_output_is_an_assessment_failure(response: httpx.Response) -> None:
    seen: list[httpx.Request] = []
    with pytest.raises(HeraldError) as exc:
        await _client([response], seen).assess("p", schema=_SCHEMA)
    assert exc.value.code == "assessment_failed"
    assert len(seen) == 1


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json=_envelope(None, status="error", steps=[{"type": "model_output", "content": [{"type": "text", "text": _SENTINEL}]}])),
        httpx.Response(200, content=_SENTINEL.encode()),
        httpx.Response(200, json={"output_text": _SENTINEL}),
    ],
)
async def test_failure_message_does_not_echo_the_raw_payload(response: httpx.Response) -> None:
    with pytest.raises(HeraldError) as exc:
        await _client([response], []).assess("p", schema=_SCHEMA)
    assert _SENTINEL not in str(exc.value) and _SENTINEL not in repr(exc.value)


async def test_final_model_output_text_is_used_when_earlier_steps_exist() -> None:
    steps = [
        {"type": "thought", "summary": []},
        {"type": "model_output", "content": [{"type": "text", "text": json.dumps({"n": 9})}]},
    ]
    result = await _client([httpx.Response(200, json=_envelope(None, steps=steps))], []).assess("p", schema=_SCHEMA)
    assert result == json.dumps({"n": 9})


async def test_missing_api_key_is_unavailable() -> None:
    client = AssessmentClient(None, "test-model", transport=_transport([], []))
    with pytest.raises(HeraldError) as exc:
        await client.assess("p", schema=_SCHEMA)
    assert exc.value.code == "decision_unavailable"
