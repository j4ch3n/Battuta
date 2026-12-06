"""Gemini Decision API client for closed-set Herald triage decisions."""

from __future__ import annotations

import json
from typing import Any

import httpx

from battuta_herald.config import HeraldError
from battuta_herald.schemas import DecisionResult

DECISION_URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
DECISION_MODEL = "gemini-decision-1"
NOTIFY_THRESHOLD = 0.6
DEFAULT_DECISION_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_INPUT_BYTES = 65_536
_TRUNCATED_MARKER = "\n...[truncated]"
_UNAVAILABLE_STATUSES = frozenset({402, 404})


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


class DecisionClient:
    """Calls `gemini-decision-1` with one yes/no question and an optional urgency choice."""

    def __init__(
        self,
        api_key: str | None,
        *,
        timeout_seconds: float = DEFAULT_DECISION_TIMEOUT_SECONDS,
        max_input_bytes: int = DEFAULT_MAX_INPUT_BYTES,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if timeout_seconds <= 0:
            raise HeraldError("invalid_config", "decision timeout_seconds must be positive")
        if max_input_bytes <= 0:
            raise HeraldError("invalid_config", "decision max_input_bytes must be positive")
        self._api_key = api_key
        self._timeout_seconds = float(timeout_seconds)
        self._max_input_bytes = int(max_input_bytes)
        self._transport = transport

    def __repr__(self) -> str:
        configured = bool(self._api_key and self._api_key.strip())
        return f"DecisionClient(model={DECISION_MODEL!r}, configured={configured})"

    def _build_input(self, data: Any) -> str:
        try:
            data_json = json.dumps(data, ensure_ascii=False, default=str)
        except (TypeError, ValueError) as exc:
            raise HeraldError("decision_failed", f"Failed to serialize decision data: {exc}") from exc
        if len(data_json.encode("utf-8")) <= self._max_input_bytes:
            return data_json
        budget = self._max_input_bytes - len(_TRUNCATED_MARKER.encode("utf-8"))
        return _truncate_utf8_bytes(data_json, budget) + _TRUNCATED_MARKER

    def _build_body(self, question: str, true_when: str, false_when: str, data: Any) -> dict[str, Any]:
        return {
            "model": DECISION_MODEL,
            "input": [{"type": "text", "text": self._build_input(data)}],
            "questions": {
                "notify": {
                    "type": "noul",
                    "instructions": question,
                    "criteria": {"true_description": true_when, "false_description": false_when},
                }
            },
        }

    def _parse_answers(self, body: Any) -> DecisionResult:
        try:
            notify_probability = float(body["answers"]["notify"]["noul"])
            return DecisionResult(
                notify=notify_probability >= NOTIFY_THRESHOLD,
                notify_probability=notify_probability,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise HeraldError("decision_failed", f"Unexpected Gemini Decision response: {exc}") from exc

    async def decide(
        self,
        question: str,
        *,
        true_when: str,
        false_when: str,
        data: Any = None,
    ) -> DecisionResult:
        """Answer `question` for `data` and return a `DecisionResult`."""
        if not self._api_key or not self._api_key.strip():
            raise HeraldError("decision_unavailable", "GEMINI_API_KEY is not configured")
        for label, text in (("question", question), ("true_when", true_when), ("false_when", false_when)):
            if not isinstance(text, str) or not text.strip():
                raise HeraldError("decision_failed", f"Decision {label} must not be blank")

        body = self._build_body(question.strip(), true_when.strip(), false_when.strip(), data)
        headers = {"x-goog-api-key": self._api_key, "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=self._timeout_seconds, transport=self._transport) as client:
                response = await client.post(DECISION_URL, headers=headers, json=body)
        except httpx.TimeoutException as exc:
            raise HeraldError(
                "decision_failed",
                f"Gemini Decision API timed out after {self._timeout_seconds:g}s",
            ) from exc
        except httpx.HTTPError as exc:
            detail = _redact_secret(str(exc) or type(exc).__name__, self._api_key)
            raise HeraldError("decision_failed", f"Gemini Decision API failed: {detail}") from exc

        if response.status_code != 200:
            message = _error_message(response)
            code = "decision_unavailable" if response.status_code in _UNAVAILABLE_STATUSES else "decision_failed"
            detail = _redact_secret(f"Gemini Decision API returned {response.status_code}: {message}", self._api_key)
            raise HeraldError(code, detail)

        try:
            parsed_body = response.json()
        except ValueError as exc:
            raise HeraldError("decision_failed", "Gemini Decision API returned non-JSON body") from exc
        return self._parse_answers(parsed_body)


def _error_message(response: httpx.Response) -> str:
    try:
        error = response.json().get("error", {})
        return str(error.get("message") or "no message")
    except (ValueError, AttributeError):
        return "no message"
