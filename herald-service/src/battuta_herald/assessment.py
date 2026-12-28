"""Text and schema-constrained generation for Herald drills, sent through the local LiteLLM proxy."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from battuta_herald.config import LLM_PROXY_URL, HeraldError

GENERATE_URL = f"{LLM_PROXY_URL}/v1beta/interactions"
GENERATE_API_REVISION = "2026-05-20"
DEFAULT_GENERATE_TIMEOUT_SECONDS = 30.0
GENERATE_ATTEMPTS = 3
_RETRY_BACKOFF_SECONDS = (0.5, 1.0)
_TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504})


class AssessmentClient:
    """Asks the configured model for text, or for JSON constrained by a schema."""

    def __init__(
        self,
        api_key: str | None,
        model: str | None,
        *,
        timeout_seconds: float = DEFAULT_GENERATE_TIMEOUT_SECONDS,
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

    def _body(self, prompt: str, schema: dict[str, Any] | None, data: Any) -> dict[str, Any]:
        data_json = json.dumps(data, ensure_ascii=False, default=str)
        body: dict[str, Any] = {"model": self._model, "input": f"{prompt}\n\nData:\n{data_json}"}
        if schema is not None:
            body["response_format"] = {"type": "text", "mime_type": "application/json", "schema": schema}
        return body

    async def assess(self, prompt: str, *, schema: dict[str, Any] | None = None, data: Any = None) -> str:
        """Return the model's final text for `prompt` and `data`; with `schema`, JSON matching it."""
        if not self._api_key or not self._api_key.strip():
            raise HeraldError("decision_unavailable", "LITELLM_MASTER_KEY is not configured")
        if self._model is None:
            raise HeraldError("assessment_unavailable", "HERALD_ASSESSMENT_MODEL is not configured")
        if not isinstance(prompt, str) or not prompt.strip():
            raise HeraldError("invalid_input", "generation prompt must be a non-empty string")
        if schema is not None and (not isinstance(schema, dict) or schema.get("type") != "object"):
            raise HeraldError("invalid_input", "generation schema must be a JSON object schema")

        body = self._body(prompt.strip(), schema, data)
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Api-Revision": GENERATE_API_REVISION,
        }
        for attempt in range(GENERATE_ATTEMPTS):
            is_last = attempt == GENERATE_ATTEMPTS - 1
            try:
                async with httpx.AsyncClient(timeout=self._timeout_seconds, transport=self._transport) as client:
                    response = await client.post(GENERATE_URL, headers=headers, json=body)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if is_last:
                    raise HeraldError("assessment_failed", f"Generation request failed: {type(exc).__name__}") from exc
                await asyncio.sleep(self._backoff(attempt))
                continue
            if response.status_code in _TRANSIENT_STATUSES and not is_last:
                await asyncio.sleep(self._backoff(attempt))
                continue
            if response.status_code != 200:
                raise HeraldError(
                    "assessment_failed",
                    f"Generation request returned {response.status_code}",
                )
            return _final_output_text(response)
        raise HeraldError("assessment_failed", "Generation request exhausted its attempts")

    def _backoff(self, attempt: int) -> float:
        return self._backoff_seconds[min(attempt, len(self._backoff_seconds) - 1)] if self._backoff_seconds else 0.0


def _final_output_text(response: httpx.Response) -> str:
    """Return the text of the final `model_output` step of a completed interaction, else fail."""
    try:
        envelope = response.json()
    except ValueError as exc:
        raise HeraldError("assessment_failed", "Generation response was not JSON") from exc
    if not isinstance(envelope, dict) or envelope.get("status") != "completed":
        raise HeraldError("assessment_failed", "Generation response was not a completed interaction")
    steps = envelope.get("steps")
    if not isinstance(steps, list) or not steps:
        raise HeraldError("assessment_failed", "Generation response had no steps")
    final = steps[-1]
    if not isinstance(final, dict) or final.get("type") != "model_output":
        raise HeraldError("assessment_failed", "Generation response did not end with a model_output step")
    content = final.get("content")
    parts = [p.get("text") for p in content if isinstance(p, dict) and p.get("type") == "text"] if isinstance(content, list) else []
    if not parts or not all(isinstance(t, str) for t in parts) or not "".join(parts).strip():
        raise HeraldError("assessment_failed", "Generation model_output step had no text")
    return "".join(parts)
