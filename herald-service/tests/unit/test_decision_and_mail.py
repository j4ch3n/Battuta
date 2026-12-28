from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from battuta_herald.config import HeraldError
from battuta_herald.decision import DECISION_URL, DecisionClient
from battuta_herald.mail import AgentMailClient, truncate_utf16
from battuta_herald.schemas import DecisionResult


def _utf16_units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def test_truncate_utf16_handles_surrogate_pair_emojis() -> None:
    text = "🚀" * 2500  # 5000 UTF-16 code units
    out = truncate_utf16(text, 4000)
    assert _utf16_units(out) == 4000
    assert len(out) == 2000


@pytest.mark.parametrize(
    ("text", "max_units", "expected"),
    [
        ("", 100, ""),
        ("hello", 0, ""),
        ("hello", -5, ""),
        ("hello", 10, "hello"),
        ("a🚀b", 2, "a"),
        ("🚀", 1, ""),
        ("é中🚀", 3, "é中"),
        ("é中🚀", 4, "é中🚀"),
    ],
)
def test_truncate_utf16_preserves_surrogate_pair_boundaries(
    text: str, max_units: int, expected: str
) -> None:
    out = truncate_utf16(text, max_units)
    assert out == expected
    assert _utf16_units(out) <= max(0, max_units)


async def test_agent_mail_client_emits_only_schema_allowed_keys() -> None:
    captured: dict[str, Any] = {}
    captured_headers: dict[str, str] = {}
    captured_url = ""

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal captured_url
        captured_url = str(req.url)
        captured_headers.update(dict(req.headers))
        captured.update(json.loads(req.content))
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = AgentMailClient("https://sb.test/", "sb_secret_token", http_client=http_client)
        result = await client.send("cos", project="battuta", objective="Dream", body="Run dream")

    assert result == {"ok": True}
    assert captured_url == "https://sb.test/functions/v1/agent-mail"
    assert captured_headers["apikey"] == "sb_secret_token"
    assert captured_headers["authorization"] == "Bearer sb_secret_token"
    assert captured["operation"] == "send"
    assert captured["sender_role"] == "herald"
    assert captured["recipient_role"] == "cos"
    assert captured["message_type"] == "chat"
    assert captured["delivery"] == "queue"
    assert captured["response_due_minutes"] is None
    assert str(uuid.UUID(captured["conversation_id"])) == captured["conversation_id"]
    assert set(captured["content"].keys()) == {"project", "objective", "body"}
    assert captured["content"] == {
        "project": "battuta",
        "objective": "Dream",
        "body": "Run dream",
    }


@pytest.mark.parametrize("blank_body", [None, "", "   ", "\n\t  "])
async def test_agent_mail_client_omits_blank_or_none_body(blank_body: str | None) -> None:
    captured: dict[str, Any] = {}
    transport = httpx.MockTransport(
        lambda req: (
            captured.update(json.loads(req.content)),
            httpx.Response(200, json={"data": {"id": "abc123def456"}}),
        )[1]
    )
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = AgentMailClient("https://sb.test", "secret", http_client=http_client)
        await client.send("manager", project="battuta", objective="Check status", body=blank_body, delivery="steer")

    assert captured["recipient_role"] == "manager"
    assert captured["delivery"] == "steer"
    assert set(captured["content"].keys()) == {"project", "objective"}
    assert "body" not in captured["content"]


async def test_agent_mail_client_truncates_fields_to_utf16_limits() -> None:
    captured: dict[str, Any] = {}
    transport = httpx.MockTransport(
        lambda req: (
            captured.update(json.loads(req.content)),
            httpx.Response(200, json={"ok": True}),
        )[1]
    )
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = AgentMailClient("https://sb.test", "secret", http_client=http_client)
        await client.send(
            "cos",
            project="a" + ("🚀" * 150),
            objective="b" + ("🚀" * 1500),
            body="c" + ("🚀" * 2500),
        )

    assert _utf16_units(captured["content"]["project"]) <= 200
    assert _utf16_units(captured["content"]["objective"]) <= 2000
    assert _utf16_units(captured["content"]["body"]) <= 4000
    # Odd prefix 'a'/'b'/'c' + surrogate pairs must round down cleanly to odd UTF-16 units.
    assert _utf16_units(captured["content"]["project"]) == 199
    assert _utf16_units(captured["content"]["objective"]) == 1999
    assert _utf16_units(captured["content"]["body"]) == 3999


@pytest.mark.parametrize(
    ("project", "objective"),
    [
        ("", "Valid objective"),
        ("   ", "Valid objective"),
        ("battuta", ""),
        ("battuta", " \n\t "),
    ],
)
async def test_agent_mail_client_rejects_blank_project_or_objective(
    project: str, objective: str
) -> None:
    client = AgentMailClient("https://sb.test", "secret")
    with pytest.raises(HeraldError) as exc:
        await client.send("cos", project=project, objective=objective, body="hello")
    assert exc.value.code == "invalid_mail_payload"


async def test_agent_mail_client_missing_credentials_and_http_errors_scrub_secret() -> None:
    unconfigured = AgentMailClient("", "")
    with pytest.raises(HeraldError) as exc:
        await unconfigured.send("cos", project="battuta", objective="Ping", body="")
    assert exc.value.code == "mail_unavailable"

    secret = "super-secret-supabase-key"
    transport = httpx.MockTransport(
        lambda req: httpx.Response(500, json={"error": f"boom with {secret}"})
    )
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = AgentMailClient("https://sb.test", secret, http_client=http_client)
        assert secret not in repr(client)
        with pytest.raises(HeraldError) as err:
            await client.send("cos", project="battuta", objective="Ping", body="Body")
    assert err.value.code == "mail_failed"
    assert secret not in err.value.message


async def test_agent_mail_client_uses_fresh_conversation_uuid_per_send() -> None:
    conv_ids: list[str] = []
    transport = httpx.MockTransport(
        lambda req: (
            conv_ids.append(json.loads(req.content)["conversation_id"]),
            httpx.Response(200, json={"ok": True}),
        )[1]
    )
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = AgentMailClient("https://sb.test", "secret", http_client=http_client)
        await client.send("cos", project="battuta", objective="One", body="1")
        await client.send("cos", project="battuta", objective="Two", body="2")

    assert len(conv_ids) == 2
    assert conv_ids[0] != conv_ids[1]



def _decision_transport(
    status: int = 200,
    body: dict[str, Any] | None = None,
    *,
    seen: list[httpx.Request] | None = None,
    exc: Exception | None = None,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if exc is not None:
            raise exc
        return httpx.Response(status, json=body if body is not None else {})

    return httpx.MockTransport(handler)


def _noul_body(probability: float) -> dict[str, Any]:
    return {"answers": {"notify": {"type": "noul", "noul": probability, "confidence": probability}}}


async def _decide(client: DecisionClient) -> DecisionResult:
    return await client.decide(
        "Does this need attention?",
        true_when="a deadline",
        false_when="a newsletter",
        data={"subject": "Invoice due"},
    )


async def test_request_is_single_noul_question() -> None:
    seen: list[httpx.Request] = []
    client = DecisionClient("key-123", transport=_decision_transport(body=_noul_body(0.9), seen=seen))
    await _decide(client)
    body = json.loads(seen[0].content)
    assert seen[0].url == DECISION_URL
    assert body["model"] == "decision"
    assert body["state"] == '{"subject": "Invoice due"}'
    assert body["questions"] == {
        "notify": {
            "type": "noul",
            "instructions": "Does this need attention?",
            "criteria": {"true": "a deadline", "false": "a newsletter"},
        }
    }
    assert seen[0].headers["Authorization"] == "Bearer key-123"


@pytest.mark.parametrize(("probability", "expected"), [(0.6, True), (0.59, False)])
async def test_threshold_is_0_6(probability: float, expected: bool) -> None:
    client = DecisionClient("key", transport=_decision_transport(body=_noul_body(probability)))
    result = await _decide(client)
    assert result.notify is expected
    assert result.notify_probability == probability


async def test_missing_key_is_unavailable() -> None:
    with pytest.raises(HeraldError) as exc:
        await _decide(DecisionClient(None))
    assert exc.value.code == "decision_unavailable"


@pytest.mark.parametrize(("status", "code"), [(402, "decision_unavailable"), (404, "decision_unavailable"), (500, "decision_failed")])
async def test_http_errors_map_to_herald_codes(status: int, code: str) -> None:
    client = DecisionClient("key", transport=_decision_transport(status=status, body={"error": {"message": "boom"}}))
    with pytest.raises(HeraldError) as exc:
        await _decide(client)
    assert exc.value.code == code


async def test_error_message_redacts_key() -> None:
    client = DecisionClient(
        "secret-key-xyz",
        transport=_decision_transport(exc=httpx.ConnectError("failed with secret-key-xyz")),
    )
    with pytest.raises(HeraldError) as exc:
        await _decide(client)
    assert exc.value.code == "decision_failed"
    assert "secret-key-xyz" not in exc.value.message


async def test_timeout_is_decision_failed() -> None:
    client = DecisionClient("key", transport=_decision_transport(exc=httpx.ReadTimeout("slow")))
    with pytest.raises(HeraldError) as exc:
        await _decide(client)
    assert exc.value.code == "decision_failed"


async def test_oversized_data_is_truncated_within_limit() -> None:
    seen: list[httpx.Request] = []
    client = DecisionClient(
        "key",
        max_input_bytes=200,
        transport=_decision_transport(body=_noul_body(0.1), seen=seen),
    )
    await client.decide("q?", true_when="t", false_when="f", data={"text": "x" * 5000})
    text = json.loads(seen[0].content)["state"]
    assert len(text.encode("utf-8")) <= 200
    assert text.endswith("...[truncated]")


async def test_blank_question_rejected() -> None:
    client = DecisionClient("key", transport=_decision_transport(body=_noul_body(0.9)))
    with pytest.raises(HeraldError) as exc:
        await client.decide("   ", true_when="t", false_when="f")
    assert exc.value.code == "decision_failed"
