"""Strict agent-mail HTTP delivery client and UTF-16 truncation helpers."""

from __future__ import annotations

import re
import uuid
from typing import Any, Literal

import httpx

from battuta_herald.config import HeraldError

MAX_PROJECT_LENGTH = 200
MAX_OBJECTIVE_LENGTH = 2000
MAX_BODY_LENGTH = 4000
DEFAULT_MAIL_TIMEOUT_SECONDS = 15.0

_ROLE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def truncate_utf16(text: str, max_units: int = MAX_BODY_LENGTH) -> str:
    """Truncate `text` to at most `max_units` UTF-16 code units without splitting surrogate pairs."""
    if max_units <= 0 or not text:
        return ""
    if len(text) * 2 <= max_units:
        return text

    units = 0
    end_idx = 0
    for idx, ch in enumerate(text):
        ch_units = 2 if ord(ch) > 0xFFFF else 1
        if units + ch_units > max_units:
            break
        units += ch_units
        end_idx = idx + 1
    return text[:end_idx]


def _redact_secret(message: str, secret: str | None) -> str:
    if secret:
        return message.replace(secret, "[REDACTED]")
    return message


def _require_non_blank_truncated(value: str, *, field_name: str, max_units: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise HeraldError("invalid_mail_payload", f"{field_name} must contain non-whitespace text")
    truncated = truncate_utf16(value.strip(), max_units)
    if not truncated or not truncated.strip():
        raise HeraldError("invalid_mail_payload", f"{field_name} must contain non-whitespace text")
    return truncated


class AgentMailClient:
    """Delivers strict `agent-mail` messages from Herald to `cos` or `manager`."""

    def __init__(
        self,
        supabase_url: str | None,
        secret_key: str | None,
        *,
        sender_role: str = "herald",
        http_client: httpx.AsyncClient | None = None,
        timeout_seconds: float = DEFAULT_MAIL_TIMEOUT_SECONDS,
    ) -> None:
        if not _ROLE_PATTERN.fullmatch(sender_role):
            raise HeraldError("invalid_mail_payload", f"Invalid sender_role: {sender_role!r}")
        if timeout_seconds <= 0:
            raise HeraldError("invalid_config", "mail timeout_seconds must be positive")
        self._supabase_url = (supabase_url or "").strip().rstrip("/")
        self._secret_key = secret_key or ""
        self._sender_role = sender_role
        self._http_client = http_client
        self._timeout_seconds = float(timeout_seconds)

    def __repr__(self) -> str:
        configured = bool(self._supabase_url and self._secret_key.strip())
        return (
            f"AgentMailClient(sender_role={self._sender_role!r}, "
            f"supabase_url={self._supabase_url!r}, configured={configured})"
        )

    async def send(
        self,
        recipient_role: Literal["cos", "manager"],
        *,
        project: str,
        objective: str,
        body: str | None = None,
        delivery: Literal["queue", "steer"] = "queue",
    ) -> dict[str, Any]:
        """Send a strict `{project, objective[, body]}` mail message via `agent-mail`."""
        if recipient_role not in ("cos", "manager"):
            raise HeraldError("invalid_mail_payload", f"Unsupported recipient_role: {recipient_role!r}")
        if delivery not in ("queue", "steer"):
            raise HeraldError("invalid_mail_payload", f"Unsupported delivery mode: {delivery!r}")

        clean_project = _require_non_blank_truncated(
            project, field_name="project", max_units=MAX_PROJECT_LENGTH
        )
        clean_objective = _require_non_blank_truncated(
            objective, field_name="objective", max_units=MAX_OBJECTIVE_LENGTH
        )

        content: dict[str, str] = {
            "project": clean_project,
            "objective": clean_objective,
        }
        if body is not None and body.strip():
            clean_body = truncate_utf16(body, MAX_BODY_LENGTH)
            if not clean_body.strip():
                clean_body = truncate_utf16(body.strip(), MAX_BODY_LENGTH)
            content["body"] = clean_body

        if not self._supabase_url or not self._secret_key.strip():
            raise HeraldError(
                "mail_unavailable",
                "SUPABASE_URL and SUPABASE_SECRET_KEY are required for agent-mail delivery",
            )

        url = f"{self._supabase_url}/functions/v1/agent-mail"
        headers = {
            "apikey": self._secret_key,
            "Authorization": f"Bearer {self._secret_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "operation": "send",
            "sender_role": self._sender_role,
            "recipient_role": recipient_role,
            "conversation_id": str(uuid.uuid4()),
            "message_type": "chat",
            "content": content,
            "response_due_minutes": None,
            "delivery": delivery,
        }

        try:
            if self._http_client is not None:
                response = await self._http_client.post(url, json=payload, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
                    response = await client.post(url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            detail = _redact_secret(str(exc) or type(exc).__name__, self._secret_key)
            raise HeraldError("mail_failed", f"Agent mail request failed: {detail}") from exc

        if response.status_code >= 400:
            detail = f"HTTP {response.status_code}"
            try:
                err_body = response.json()
                if isinstance(err_body, dict) and err_body.get("error"):
                    detail = f"HTTP {response.status_code}: {err_body['error']}"
            except ValueError:
                if response.text:
                    detail = f"HTTP {response.status_code}: {response.text[:300]}"
            raise HeraldError("mail_failed", _redact_secret(detail, self._secret_key))

        try:
            data = response.json()
        except ValueError as exc:
            raise HeraldError("mail_failed", "Agent mail response was not valid JSON") from exc

        if not isinstance(data, dict):
            raise HeraldError("mail_failed", "Agent mail response was not a JSON object")
        if data.get("error"):
            raise HeraldError(
                "mail_failed",
                _redact_secret(f"Agent mail error: {data['error']}", self._secret_key),
            )
        return data
