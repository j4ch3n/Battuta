"""Herald script drill that watches unread emails across connected `gog` accounts and notifies when one needs the owner."""

from __future__ import annotations

import json
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

_MAX_SEEN_IDS = 100
_MAX_LISTED = 10
_DEFAULT_QUERY = "is:unread"
_EMAIL_QUESTION = "Does this email need the owner's attention now?"
_EMAIL_TRUE = "a direct question or reply needed, a deadline, a billing or security alert, or an operational incident"
_EMAIL_FALSE = "newsletters, marketing, routine notifications, or low-priority noise"
_AUTH_ERROR_HINTS = (
    "auth",
    "token",
    "expired",
    "revoked",
    "invalid_grant",
    "oauth",
    "keyring",
    "unauthorized",
    "401",
    "login",
    "credential",
)


def _clean(value: Any, max_len: int) -> str:
    """Collapse control characters and whitespace, then cap to `max_len` code points."""
    flat = "".join(" " if unicodedata.category(ch) == "Cc" else ch for ch in str(value or ""))
    text = " ".join(flat.split())
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


_TEMPLATES = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    undefined=StrictUndefined,
    autoescape=False,
)
_TEMPLATES.filters["clean"] = _clean


def _is_auth_failure(text: str) -> bool:
    lowered = text.lower()
    return any(hint in lowered for hint in _AUTH_ERROR_HINTS)


def _extract_accounts(payload: Any) -> tuple[list[str], str | None]:
    if isinstance(payload, dict):
        entries = payload.get("accounts")
        if not isinstance(entries, list):
            return [], "Unexpected JSON object from gog auth list"
    elif isinstance(payload, list):
        entries = payload
    else:
        return [], f"Expected list or object from gog auth list, got {type(payload).__name__}"

    accounts: list[str] = []
    for entry in entries:
        if isinstance(entry, str):
            email = entry.strip()
            if email:
                accounts.append(email)
            continue
        if not isinstance(entry, dict):
            continue
        email = str(entry.get("email") or entry.get("account") or "").strip()
        if not email:
            continue
        status = str(entry.get("status") or "").strip().lower()
        if (
            entry.get("valid") is False
            or entry.get("authenticated") is False
            or entry.get("expired") is True
            or entry.get("error")
            or status in {"expired", "invalid", "error", "revoked"}
        ):
            return [], f"Google authentication expired or invalid for account {email}"
        services = entry.get("services")
        if isinstance(services, list) and services and "gmail" not in [str(s).lower() for s in services]:
            continue
        accounts.append(email)
    return accounts, None


def _extract_messages(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("threads", "messages", "items", "results", "data"):
            val = payload.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
    return []


async def invoke(ctx: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Discover all connected `gog` accounts and batch any newly arrived emails."""
    try:
        auth_res = await ctx.run_cmd(["gog", "auth", "list", "--check", "--json", "--no-input"])
    except OSError as exc:
        return {
            "status": "error",
            "error_code": "gog_missing",
            "message": f"Failed to execute gog CLI: {exc}",
        }

    if auth_res.returncode != 0:
        detail = (auth_res.stderr or auth_res.stdout or "gog auth list --check failed").strip()
        return {
            "status": "error",
            "error_code": "auth_expired",
            "message": detail,
        }

    try:
        auth_payload = json.loads(auth_res.stdout or "[]")
    except json.JSONDecodeError as exc:
        return {
            "status": "error",
            "error_code": "gog_invalid_output",
            "message": f"Invalid JSON from gog auth list: {exc}",
        }

    accounts, auth_err = _extract_accounts(auth_payload)
    if auth_err is not None:
        return {"status": "error", "error_code": "auth_expired", "message": auth_err}

    requested_accounts = params.get("accounts")
    if isinstance(requested_accounts, list) and requested_accounts:
        allow = {str(a).strip() for a in requested_accounts if str(a).strip()}
        accounts = [a for a in accounts if a in allow]

    if not accounts:
        return {
            "status": "error",
            "error_code": "auth_expired",
            "message": "No connected Google accounts with Gmail access found via gog auth list",
        }

    query = str(params.get("query") or _DEFAULT_QUERY).strip()
    max_results = int(params.get("max_results") or 20)

    pending_cursors: dict[str, dict[str, Any]] = {}
    new_emails: list[dict[str, Any]] = []
    accounts_with_new: list[str] = []

    for account in accounts:
        cmd = [
            "gog",
            "--readonly",
            "--no-input",
            "--account",
            account,
            "gmail",
            "search",
            query,
            "--max",
            str(max_results),
            "--json",
            "--wrap-untrusted",
        ]
        try:
            search_res = await ctx.run_cmd(cmd)
        except OSError as exc:
            return {
                "status": "error",
                "error_code": "gog_missing",
                "message": f"Failed to execute gog gmail search for {account}: {exc}",
            }

        if search_res.returncode != 0:
            detail = (
                search_res.stderr or search_res.stdout or f"gog gmail search failed for {account}"
            ).strip()
            return {
                "status": "error",
                "error_code": "auth_expired" if _is_auth_failure(detail) else "gog_failed",
                "message": detail,
            }

        try:
            search_payload = json.loads(search_res.stdout or "[]")
        except json.JSONDecodeError as exc:
            return {
                "status": "error",
                "error_code": "gog_invalid_output",
                "message": f"Invalid JSON from gog gmail search for {account}: {exc}",
            }

        items = _extract_messages(search_payload)
        cursor_key = f"cursor:{account}"
        prev_cursor = await ctx.state.get(cursor_key)
        seen_ids: list[str] = []
        if isinstance(prev_cursor, dict) and isinstance(prev_cursor.get("seen_ids"), list):
            seen_ids = [str(x) for x in prev_cursor["seen_ids"]]
        seen_set = set(seen_ids)

        account_new_ids: list[str] = []
        for item in items:
            msg_id = str(item.get("id") or item.get("threadId") or item.get("messageId") or "").strip()
            if not msg_id or msg_id in seen_set:
                continue
            seen_set.add(msg_id)
            account_new_ids.append(msg_id)
            new_emails.append({**item, "account": account, "id": msg_id})

        if account_new_ids:
            accounts_with_new.append(account)
            merged_seen = (account_new_ids + seen_ids)[:_MAX_SEEN_IDS]
            pending_cursors[cursor_key] = {
                "seen_ids": merged_seen,
                "last_id": account_new_ids[0],
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }

    notified: list[tuple[float, dict[str, Any]]] = []
    for email in new_emails:
        data = {key: email.get(key) for key in ("account", "from", "subject", "snippet", "date")}
        decision = await ctx.decide(
            _EMAIL_QUESTION,
            true_when=_EMAIL_TRUE,
            false_when=_EMAIL_FALSE,
            data=data,
        )
        if decision.notify:
            notified.append((decision.notify_probability, email))
    notified.sort(key=lambda pair: pair[0], reverse=True)

    if not ctx.dry_run:
        for cursor_key, cursor_val in pending_cursors.items():
            await ctx.state.set(cursor_key, cursor_val)

    if not notified:
        return {
            "status": "ok",
            "notify": False,
            "message": "No new unread emails need attention.",
            "data": {"count": len(new_emails), "accounts": accounts, "notified": []},
        }

    listed = [
        {
            "account": email["account"],
            "sender": _clean(email.get("from") or "unknown sender", 120),
            "subject": _clean(email.get("subject") or "(no subject)", 120),
            "snippet": _clean(email.get("snippet"), 160),
        }
        for _, email in notified[:_MAX_LISTED]
    ]
    message = _TEMPLATES.get_template("notify.j2").render(
        count=len(notified),
        seen=len(new_emails),
        accounts_with_new=len(accounts_with_new),
        emails=listed,
        more=len(notified) - len(listed),
        not_notified=len(new_emails) - len(notified),
    )
    return {
        "status": "ok",
        "notify": True,
        "objective": f"{len(notified)} email(s) need attention across {len(accounts_with_new)} account(s)",
        "message": message,
        "data": {
            "count": len(new_emails),
            "accounts": accounts,
            "notified": [email["id"] for _, email in notified],
        },
    }
