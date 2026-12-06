from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from battuta_herald.config import HeraldError
from battuta_herald.decision import DecisionClient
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


async def test_decision_client_raises_without_api_key() -> None:
    client = DecisionClient(api_key=None, model="gemini-2.5-flash")
    with pytest.raises(HeraldError) as exc:
        await client.decide("is this urgent?", {"subject": "hi"})
    assert exc.value.code == "decision_unavailable"

    blank_client = DecisionClient(api_key="   ", model="gemini-2.5-flash")
    with pytest.raises(HeraldError) as exc_blank:
        await blank_client.decide("is this urgent?", {"subject": "hi"})
    assert exc_blank.value.code == "decision_unavailable"


async def test_decision_client_structured_output_via_genai_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}
    expected = DecisionResult(
        notify=True,
        summary="Build failed on main",
        reason="CI workflow failed",
        urgency="urgent",
    )

    class FakeAsyncModels:
        async def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
            seen["model"] = model
            seen["contents"] = contents
            seen["config"] = config
            return SimpleNamespace(parsed=expected, text=expected.model_dump_json())

    class FakeGenAIClient:
        def __init__(self, *, api_key: str, http_options: Any = None) -> None:
            seen["api_key"] = api_key
            seen["http_options"] = http_options
            self.aio = SimpleNamespace(models=FakeAsyncModels(), aclose=self._aclose)

        async def _aclose(self) -> None:
            seen["aclosed"] = True

        def close(self) -> None:
            seen["closed"] = True

    monkeypatch.setattr("battuta_herald.decision.genai.Client", FakeGenAIClient)

    client = DecisionClient(api_key="gemini-secret-123", model="gemini-2.5-flash", timeout_seconds=12.0)
    assert "gemini-secret-123" not in repr(client)
    res = await client.decide(
        "Should we notify the owner?",
        {"repo": "battuta", "status": "failed"},
        urgency_hint="high",
    )

    assert res == expected
    assert seen["api_key"] == "gemini-secret-123"
    assert seen["model"] == "gemini-2.5-flash"
    assert seen["config"].response_mime_type == "application/json"
    schema = seen["config"].response_schema
    assert set(schema.properties.keys()) == {"notify", "summary", "reason", "urgency"}
    assert set(schema.required) == {"notify", "summary", "reason", "urgency"}
    assert "additionalProperties" not in schema.model_dump(exclude_none=True)
    assert seen["http_options"].timeout == 12000
    assert "high" in seen["contents"]
    assert "Should we notify the owner?" in seen["contents"]
    assert seen.get("aclosed") is True
    assert seen.get("closed") is True


async def test_decision_client_parses_json_text_when_parsed_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {
        "notify": False,
        "summary": "No action needed",
        "reason": "Routine heartbeat",
        "urgency": "normal",
    }

    class FakeAsyncModels:
        async def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
            return SimpleNamespace(parsed=None, text=json.dumps(payload))

    class FakeGenAIClient:
        def __init__(self, *, api_key: str, http_options: Any = None) -> None:
            self.aio = SimpleNamespace(models=FakeAsyncModels())

    monkeypatch.setattr("battuta_herald.decision.genai.Client", FakeGenAIClient)

    client = DecisionClient(api_key="gemini-secret", model="gemini-2.5-flash")
    res = await client.decide("Notify?", {"ok": True})
    assert res == DecisionResult(**payload)


async def test_decision_client_bounds_input_size(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_contents: list[str] = []

    class FakeAsyncModels:
        async def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
            captured_contents.append(contents)
            return SimpleNamespace(
                parsed=DecisionResult(notify=False, summary="ok", reason="bounded", urgency="normal")
            )

    class FakeGenAIClient:
        def __init__(self, *, api_key: str, http_options: Any = None) -> None:
            self.aio = SimpleNamespace(models=FakeAsyncModels())

    monkeypatch.setattr("battuta_herald.decision.genai.Client", FakeGenAIClient)

    client = DecisionClient(api_key="k", model="gemini-2.5-flash", max_input_bytes=1024)
    await client.decide("Evaluate this", {"blob": "🚀" * 10000})

    assert len(captured_contents) == 1
    assert len(captured_contents[0].encode("utf-8")) <= 1024


async def test_decision_client_handles_timeout_and_api_errors_without_leaking_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "AIzaSuperSecretKeyValue"

    class TimeoutAsyncModels:
        async def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
            await asyncio.sleep(1.0)

    class TimeoutClient:
        def __init__(self, *, api_key: str, http_options: Any = None) -> None:
            self.aio = SimpleNamespace(models=TimeoutAsyncModels())

    monkeypatch.setattr("battuta_herald.decision.genai.Client", TimeoutClient)
    client = DecisionClient(api_key=secret, model="gemini-2.5-flash", timeout_seconds=0.05)
    with pytest.raises(HeraldError) as timeout_exc:
        await client.decide("Evaluate", {"x": 1})
    assert timeout_exc.value.code == "decision_failed"
    assert secret not in timeout_exc.value.message

    class FailingAsyncModels:
        async def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
            raise RuntimeError(f"Upstream rejected key {secret}")

    class FailingClient:
        def __init__(self, *, api_key: str, http_options: Any = None) -> None:
            self.aio = SimpleNamespace(models=FailingAsyncModels())

    monkeypatch.setattr("battuta_herald.decision.genai.Client", FailingClient)
    client2 = DecisionClient(api_key=secret, model="gemini-2.5-flash")
    with pytest.raises(HeraldError) as fail_exc:
        await client2.decide("Evaluate", {"x": 1})
    assert fail_exc.value.code == "decision_failed"
    assert secret not in fail_exc.value.message
