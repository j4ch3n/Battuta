"""Structured JSON assessments from a configured Gemini model for Herald drills."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from battuta_herald.config import HeraldError

ASSESSMENT_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
ASSESSMENT_API_REVISION = "2026-05-20"
DEFAULT_ASSESSMENT_TIMEOUT_SECONDS = 30.0
ASSESSMENT_ATTEMPTS = 3
_RETRY_BACKOFF_SECONDS = (0.5, 1.0)
_TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504})


class AssessmentClient:
    """Asks the configured model for a JSON object that matches a schema."""

    def __init__(
        self,
        api_key: str | None,
        model: str | None,
        *,
        timeout_seconds: float = DEFAULT_ASSESSMENT_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
        backoff_seconds: tuple[float, ...] = _RETRY_BACKOFF_SECONDS,
    ) -> None:
        if timeout_seconds <= 0:
            raise HeraldError("invalid_config", "assessment timeout_seconds must be positive")
        self._api_key = api_key
        self._model = model.strip() if model and model.strip() else None
        self._timeout_seconds = float(timeout_seconds)
        self._transport = transport
        self._backoff_seconds = backoff_seconds

    def __repr__(self) -> str:
        return f"AssessmentClient(model={self._model!r}, configured={bool(self._api_key and self._model)})"

    def _body(self, prompt: str, schema: dict[str, Any], data: Any) -> dict[str, Any]:
        data_json = json.dumps(data, ensure_ascii=False, default=str)
        return {
            "model": self._model,
            "input": f"{prompt}\n\nData:\n{data_json}",
            "response_format": {"type": "text", "mime_type": "application/json", "schema": schema},
        }

    async def assess(self, prompt: str, *, schema: dict[str, Any], data: Any = None) -> dict[str, Any]:
        """Return the model's JSON object for `prompt` and `data`, retried on transient failures."""
        if not self._api_key or not self._api_key.strip():
            raise HeraldError("decision_unavailable", "GEMINI_API_KEY is not configured")
        if self._model is None:
            raise HeraldError("assessment_unavailable", "HERALD_ASSESSMENT_MODEL is not configured")
        if not isinstance(prompt, str) or not prompt.strip():
            raise HeraldError("invalid_input", "assessment prompt must be a non-empty string")
        if not isinstance(schema, dict) or schema.get("type") != "object":
            raise HeraldError("invalid_input", "assessment schema must be a JSON object schema")

        body = self._body(prompt.strip(), schema, data)
        headers = {
            "x-goog-api-key": self._api_key,
            "Content-Type": "application/json",
            "Api-Revision": ASSESSMENT_API_REVISION,
        }
        for attempt in range(ASSESSMENT_ATTEMPTS):
            is_last = attempt == ASSESSMENT_ATTEMPTS - 1
            try:
                async with httpx.AsyncClient(timeout=self._timeout_seconds, transport=self._transport) as client:
                    response = await client.post(ASSESSMENT_URL, headers=headers, json=body)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if is_last:
                    raise HeraldError("assessment_failed", f"Assessment request failed: {type(exc).__name__}") from exc
                await asyncio.sleep(self._backoff(attempt))
                continue
            if response.status_code in _TRANSIENT_STATUSES and not is_last:
                await asyncio.sleep(self._backoff(attempt))
                continue
            if response.status_code != 200:
                raise HeraldError(
                    "assessment_failed",
                    f"Assessment request returned {response.status_code}",
                )
            return _parse_object(response)
        raise HeraldError("assessment_failed", "Assessment request exhausted its attempts")

    def _backoff(self, attempt: int) -> float:
        return self._backoff_seconds[min(attempt, len(self._backoff_seconds) - 1)] if self._backoff_seconds else 0.0


def _final_output_text(envelope: Any) -> str:
    """Return the text of the final `model_output` step of a completed interaction, else fail."""
    if not isinstance(envelope, dict) or envelope.get("status") != "completed":
        raise HeraldError("assessment_failed", "Assessment response was not a completed interaction")
    steps = envelope.get("steps")
    if not isinstance(steps, list) or not steps:
        raise HeraldError("assessment_failed", "Assessment response had no steps")
    final = steps[-1]
    if not isinstance(final, dict) or final.get("type") != "model_output":
        raise HeraldError("assessment_failed", "Assessment response did not end with a model_output step")
    content = final.get("content")
    parts = [p.get("text") for p in content if isinstance(p, dict) and p.get("type") == "text"] if isinstance(content, list) else []
    if not parts or not all(isinstance(t, str) for t in parts) or not "".join(parts).strip():
        raise HeraldError("assessment_failed", "Assessment model_output step had no text")
    return "".join(parts)


def _parse_object(response: httpx.Response) -> dict[str, Any]:
    try:
        envelope = response.json()
    except ValueError as exc:
        raise HeraldError("assessment_failed", "Assessment response was not JSON") from exc
    text = _final_output_text(envelope)
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        raise HeraldError("assessment_failed", "Assessment output was not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise HeraldError("assessment_failed", "Assessment output was not a JSON object")
    return parsed
