"""Herald script_prompt plugin that watches new emails across all connected `gog` accounts."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

_MAX_SEEN_IDS = 500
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

    query = str(params.get("query") or "newer_than:1d").strip()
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

    if not ctx.dry_run:
        for cursor_key, cursor_val in pending_cursors.items():
            await ctx.state.set(cursor_key, cursor_val)

    if not new_emails:
        return {
            "status": "ok",
            "notify": False,
            "message": "No new emails.",
            "data": {"count": 0, "accounts": accounts, "emails": []},
        }

    summary_lines = [
        f"Found {len(new_emails)} new email(s) across {len(accounts_with_new)} account(s):"
    ]
    for email in new_emails[:20]:
        sender = str(email.get("from") or "unknown sender")
        subject = str(email.get("subject") or "(no subject)")
        summary_lines.append(f"- [{email['account']}] {sender}: {subject}")

    return {
        "status": "ok",
        "notify": True,
        "objective": f"New emails across {len(accounts_with_new)} account(s) ({len(new_emails)} total)",
        "message": "\n".join(summary_lines),
        "data": {
            "count": len(new_emails),
            "accounts": accounts,
            "emails": new_emails,
        },
    }
