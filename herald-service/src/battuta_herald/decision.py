"""Gemini Decision API client for structured Herald triage decisions."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from google import genai
from google.genai import types
from pydantic import ValidationError

from battuta_herald.config import DEFAULT_DECISION_MODEL, HeraldError
from battuta_herald.schemas import DecisionResult

DEFAULT_DECISION_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_INPUT_BYTES = 65_536
_TRUNCATED_MARKER = "\n...[truncated]"


def _truncate_utf8_bytes(text: str, max_bytes: int) -> str:
    """Truncate `text` to at most `max_bytes` UTF-8 bytes without splitting code points."""
    if max_bytes <= 0 or not text:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _redact_secret(message: str, secret: str | None) -> str:
    if secret:
        return message.replace(secret, "[REDACTED]")
    return message


async def _close_genai_client(client: Any) -> None:
    aio = getattr(client, "aio", None)
    aclose = getattr(aio, "aclose", None)
    if callable(aclose):
        try:
            await aclose()
        except Exception:
            pass
    close = getattr(client, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


class DecisionClient:
    """Async Gemini Decision API client returning validated `DecisionResult` objects."""

    def __init__(
        self,
        api_key: str | None,
        model: str = DEFAULT_DECISION_MODEL,
        *,
        timeout_seconds: float = DEFAULT_DECISION_TIMEOUT_SECONDS,
        max_input_bytes: int = DEFAULT_MAX_INPUT_BYTES,
        client: Any | None = None,
    ) -> None:
        if not model or not model.strip():
            raise HeraldError("invalid_config", "decision model must not be blank")
        if timeout_seconds <= 0:
            raise HeraldError("invalid_config", "decision timeout_seconds must be positive")
        if max_input_bytes <= 0:
            raise HeraldError("invalid_config", "decision max_input_bytes must be positive")
        self._api_key = api_key
        self._model = model.strip()
        self._timeout_seconds = float(timeout_seconds)
        self._max_input_bytes = int(max_input_bytes)
        self._client = client

    def __repr__(self) -> str:
        configured = bool(self._api_key and self._api_key.strip())
        return f"DecisionClient(model={self._model!r}, configured={configured})"

    def _build_contents(self, prompt: str, data: Any, urgency_hint: str | None) -> str:
        try:
            data_json = json.dumps(data, ensure_ascii=False, default=str)
        except (TypeError, ValueError) as exc:
            raise HeraldError("decision_failed", f"Failed to serialize decision data: {exc}") from exc

        lines = [
            "Evaluate the following prompt and input data and return a JSON decision.",
            "",
            "Prompt:",
            prompt.strip(),
        ]
        if urgency_hint is not None and urgency_hint.strip():
            lines.extend(["", f"Urgency hint: {urgency_hint.strip()}"])
        lines.extend(["", "Data (JSON):", ""])
        prefix = "\n".join(lines)

        prefix_bytes = len(prefix.encode("utf-8"))
        if prefix_bytes >= self._max_input_bytes:
            return _truncate_utf8_bytes(prefix, self._max_input_bytes)

        remaining = self._max_input_bytes - prefix_bytes
        if len(data_json.encode("utf-8")) > remaining:
            marker_bytes = len(_TRUNCATED_MARKER.encode("utf-8"))
            if remaining > marker_bytes:
                data_json = _truncate_utf8_bytes(data_json, remaining - marker_bytes) + _TRUNCATED_MARKER
            else:
                data_json = _truncate_utf8_bytes(data_json, remaining)

        return _truncate_utf8_bytes(prefix + data_json, self._max_input_bytes)

    def _parse_response(self, response: Any) -> DecisionResult:
        parsed = getattr(response, "parsed", None)
        try:
            if isinstance(parsed, DecisionResult):
                return parsed
            if parsed is not None:
                return DecisionResult.model_validate(parsed)
            text = getattr(response, "text", None)
            if isinstance(text, str) and text.strip():
                return DecisionResult.model_validate_json(text)
        except ValidationError as exc:
            raise HeraldError(
                "decision_failed",
                _redact_secret(f"Invalid Gemini Decision response: {exc}", self._api_key),
            ) from exc
        raise HeraldError("decision_failed", "Gemini Decision API returned an empty response")

    async def decide(
        self,
        prompt: str,
        data: Any = None,
        *,
        urgency_hint: str | None = None,
    ) -> DecisionResult:
        """Evaluate `prompt` and `data` via Gemini structured output and return `DecisionResult`."""
        if self._client is None and (not self._api_key or not self._api_key.strip()):
            raise HeraldError("decision_unavailable", "GEMINI_API_KEY is not configured")
        if not isinstance(prompt, str) or not prompt.strip():
            raise HeraldError("decision_failed", "Decision prompt must not be blank")

        contents = self._build_contents(prompt, data, urgency_hint)
        timeout_ms = max(1, int(round(self._timeout_seconds * 1000)))
        decision_schema = types.Schema(
            type=types.Type.OBJECT,
            properties={
                "notify": types.Schema(type=types.Type.BOOLEAN),
                "summary": types.Schema(type=types.Type.STRING),
                "reason": types.Schema(type=types.Type.STRING),
                "urgency": types.Schema(
                    type=types.Type.STRING,
                    enum=["normal", "urgent"],
                ),
            },
            required=["notify", "summary", "reason", "urgency"],
        )
        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=decision_schema,
            temperature=0.0,
        )

        owns_client = self._client is None
        client = (
            genai.Client(
                api_key=self._api_key,
                http_options=types.HttpOptions(timeout=timeout_ms),
            )
            if owns_client
            else self._client
        )

        try:
            response = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=self._model,
                    contents=contents,
                    config=config,
                ),
                timeout=self._timeout_seconds,
            )
            return self._parse_response(response)
        except HeraldError:
            raise
        except TimeoutError as exc:
            raise HeraldError(
                "decision_failed",
                f"Gemini Decision API timed out after {self._timeout_seconds:g}s",
            ) from exc
        except Exception as exc:
            detail = _redact_secret(str(exc) or type(exc).__name__, self._api_key)
            raise HeraldError("decision_failed", f"Gemini Decision API failed: {detail}") from exc
        finally:
            if owns_client:
                await _close_genai_client(client)
