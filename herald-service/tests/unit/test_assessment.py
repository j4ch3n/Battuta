from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from battuta_herald.assessment import ASSESSMENT_ATTEMPTS, AssessmentClient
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


def _ok(obj: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"output_text": json.dumps(obj)})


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

    assert result == {"n": 3}
    body = json.loads(seen[0].content)
    assert body["model"] == "test-model"
    assert body["response_format"] == {"type": "text", "mime_type": "application/json", "schema": _SCHEMA}
    assert "Pick a number" in body["input"] and '"title": "x"' in body["input"]
    assert seen[0].headers["x-goog-api-key"] == "key-123"
    assert seen[0].headers["Api-Revision"]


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
    assert await _client(responses, seen).assess("p", schema=_SCHEMA) == {"n": 1}
    assert len(seen) == ASSESSMENT_ATTEMPTS


async def test_transient_failure_on_every_attempt_raises_after_three_attempts() -> None:
    seen: list[httpx.Request] = []
    responses: list[httpx.Response | Exception] = [httpx.Response(429)] * ASSESSMENT_ATTEMPTS
    with pytest.raises(HeraldError) as exc:
        await _client(responses, seen).assess("p", schema=_SCHEMA)
    assert exc.value.code == "assessment_failed"
    assert len(seen) == ASSESSMENT_ATTEMPTS


async def test_client_error_is_not_retried() -> None:
    seen: list[httpx.Request] = []
    with pytest.raises(HeraldError) as exc:
        await _client([httpx.Response(400)], seen).assess("p", schema=_SCHEMA)
    assert exc.value.code == "assessment_failed"
    assert len(seen) == 1


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={"no_text": True}),
        httpx.Response(200, json={"output_text": "not json"}),
        httpx.Response(200, json={"output_text": json.dumps([1, 2])}),
        httpx.Response(200, content=b"<html>"),
    ],
)
async def test_unusable_model_output_is_an_assessment_failure(response: httpx.Response) -> None:
    seen: list[httpx.Request] = []
    with pytest.raises(HeraldError) as exc:
        await _client([response], seen).assess("p", schema=_SCHEMA)
    assert exc.value.code == "assessment_failed"
    assert len(seen) == 1


async def test_missing_api_key_is_unavailable() -> None:
    client = AssessmentClient(None, "test-model", transport=_transport([], []))
    with pytest.raises(HeraldError) as exc:
        await client.assess("p", schema=_SCHEMA)
    assert exc.value.code == "decision_unavailable"
