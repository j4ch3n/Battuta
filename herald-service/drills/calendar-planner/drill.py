"""Herald script drill: daily review of today's Google Calendar events, planning pre and post event messages."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

_DEFAULT_LEAD_MINUTES = 15
_POST_DELAY_MINUTES = 10
_PRE_QUESTION = "Does the owner need a message before this event?"
_PRE_TRUE = "a meeting, call, or commitment the owner should prepare for, or a nervous or important occasion"
_POST_QUESTION = "Does the owner need a follow-up after this event?"
_POST_TRUE = "a meeting, call, or commitment where an outcome is likely worth asking about"
_FALSE_CRITERIA = "a passive hold or low-stakes block"
_EVALUATED_STATE_KEY = "evaluated_events"
_PRUNE_HORIZON = timedelta(hours=24)
_MAX_EVALUATED_ENTRIES = 500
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


def _render(name: str, **context: Any) -> str:
    return _TEMPLATES.get_template(name).render(**context)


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
        if isinstance(services, list) and services and "calendar" not in [str(s).lower() for s in services]:
            continue
        accounts.append(email)
    return accounts, None


def _extract_events(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("events", "items", "results", "data"):
            val = payload.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
    return []


def _parse_event_time(value: Any) -> tuple[datetime, str] | None:
    raw_dt: str | None = None
    if isinstance(value, dict):
        dt_val = value.get("dateTime")
        if isinstance(dt_val, str) and dt_val.strip():
            raw_dt = dt_val.strip()
    elif isinstance(value, str) and "T" in value:
        raw_dt = value.strip()

    if not raw_dt:
        return None

    normalized = raw_dt[:-1] + "+00:00" if raw_dt.endswith("Z") else raw_dt
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed, raw_dt


def _job_name_for_event(account: str, event_id: str, start_utc_iso: str, phase: str) -> str:
    digest = hashlib.sha256(f"{account}:{event_id}:{start_utc_iso}".encode("utf-8")).hexdigest()[:16]
    return f"cal-{phase}-{digest}"


def _prune_evaluated(raw_state: Any, cutoff: datetime) -> dict[str, str]:
    if not isinstance(raw_state, dict):
        return {}
    kept: list[tuple[datetime, str, str]] = []
    for key, raw_start in raw_state.items():
        if not isinstance(key, str) or not isinstance(raw_start, str):
            continue
        try:
            parsed = datetime.fromisoformat(raw_start)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        parsed_utc = parsed.astimezone(timezone.utc)
        if parsed_utc >= cutoff:
            kept.append((parsed_utc, key, parsed_utc.isoformat()))
    kept.sort(key=lambda item: item[0], reverse=True)
    return {key: iso for _, key, iso in kept[:_MAX_EVALUATED_ENTRIES]}


async def invoke(ctx: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Inspect upcoming calendar events across all `gog` accounts and schedule nudges."""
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
            "message": "No connected Google accounts with Calendar access found via gog auth list",
        }

    raw_lead = params.get("lead_minutes")
    lead_minutes = _DEFAULT_LEAD_MINUTES if raw_lead is None else int(raw_lead)
    days_param = params.get("days")
    range_flags = ["--days", str(int(days_param))] if days_param is not None else ["--today"]

    now = datetime.now(timezone.utc)
    evaluated_state = _prune_evaluated(
        await ctx.state.get(_EVALUATED_STATE_KEY),
        now - _PRUNE_HORIZON,
    )
    updated_evaluated = dict(evaluated_state)
    candidates: list[dict[str, Any]] = []

    for account in accounts:
        cmd = [
            "gog",
            "--readonly",
            "--no-input",
            "--account",
            account,
            "calendar",
            "events",
            *range_flags,
            "--json",
            "--wrap-untrusted",
        ]
        try:
            events_res = await ctx.run_cmd(cmd)
        except OSError as exc:
            return {
                "status": "error",
                "error_code": "gog_missing",
                "message": f"Failed to execute gog calendar events for {account}: {exc}",
            }

        if events_res.returncode != 0:
            detail = (
                events_res.stderr or events_res.stdout or f"gog calendar events failed for {account}"
            ).strip()
            return {
                "status": "error",
                "error_code": "auth_expired" if _is_auth_failure(detail) else "gog_failed",
                "message": detail,
            }

        try:
            events_payload = json.loads(events_res.stdout or "[]")
        except json.JSONDecodeError as exc:
            return {
                "status": "error",
                "error_code": "gog_invalid_output",
                "message": f"Invalid JSON from gog calendar events for {account}: {exc}",
            }

        for event in _extract_events(events_payload):
            if str(event.get("status") or "").strip().lower() == "cancelled":
                continue
            parsed_start = _parse_event_time(event.get("start"))
            if parsed_start is None:
                continue
            start_dt, start_raw = parsed_start
            parsed_end = _parse_event_time(event.get("end"))
            end_dt, end_raw = parsed_end if parsed_end is not None else (start_dt, start_raw)
            if end_dt.astimezone(timezone.utc) <= now:
                continue
            event_id = str(event.get("id") or f"{start_raw}:{event.get('summary', '')}").strip()
            candidates.append(
                {
                    "account": account,
                    "event_id": event_id,
                    "title": str(event.get("summary") or event.get("title") or "Untitled event"),
                    "start_dt": start_dt,
                    "start_raw": start_raw,
                    "end_dt": end_dt,
                    "end_raw": end_raw,
                    "location": str(event.get("location") or ""),
                    "attendees_count": len(event.get("attendees") or []),
                }
            )

    planned: list[dict[str, Any]] = []
    evaluated_count = 0
    for cand in candidates:
        start_utc = cand["start_dt"].astimezone(timezone.utc)
        end_utc = cand["end_dt"].astimezone(timezone.utc)
        event_key = f"{cand['account']}:{cand['event_id']}:{start_utc.isoformat()}"
        if event_key in evaluated_state:
            continue

        evaluated_count += 1
        data = {
            "account": cand["account"],
            "event_id": cand["event_id"],
            "title": cand["title"],
            "start": cand["start_raw"],
            "end": cand["end_raw"],
            "location": cand["location"],
            "attendees_count": cand["attendees_count"],
        }
        pre = await ctx.decide(_PRE_QUESTION, true_when=_PRE_TRUE, false_when=_FALSE_CRITERIA, data=data)
        post = await ctx.decide(_POST_QUESTION, true_when=_POST_TRUE, false_when=_FALSE_CRITERIA, data=data)
        updated_evaluated[event_key] = start_utc.isoformat()

        jobs: list[tuple[str, datetime, str]] = []
        if pre.notify and start_utc > now:
            pre_at = max(start_utc - timedelta(minutes=lead_minutes), now)
            pre_msg = _render(
                "pre.j2",
                title=cand["title"],
                start_time=cand["start_dt"].strftime("%H:%M"),
                location=cand["location"],
            )
            jobs.append(("pre", pre_at, pre_msg))
        if post.notify:
            post_at = end_utc + timedelta(minutes=_POST_DELAY_MINUTES)
            post_msg = _render("post.j2", title=cand["title"], end_time=cand["end_dt"].strftime("%H:%M"))
            jobs.append(("post", post_at, post_msg))

        for phase, run_at, message in jobs:
            job_payload = {
                "name": _job_name_for_event(cand["account"], cand["event_id"], start_utc.isoformat(), phase),
                "drill_id": "timed-nudge",
                "params": {"event": cand["title"], "message": message, "starts_at": cand["start_raw"]},
                "schedule": {"type": "once", "run_at": run_at.isoformat()},
                "idempotency_key": f"calendar-{phase}:{event_key}",
            }
            entry = {
                "account": cand["account"],
                "title": cand["title"],
                "phase": phase,
                "run_at": run_at.isoformat(),
            }
            if ctx.dry_run:
                planned.append(entry)
                continue
            scheduled = await ctx.schedule(job_payload)
            if str(scheduled.get("action") or "created") == "created":
                planned.append({**entry, "job_id": scheduled.get("id")})

    if not ctx.dry_run and updated_evaluated != evaluated_state:
        await ctx.state.set(
            _EVALUATED_STATE_KEY,
            _prune_evaluated(updated_evaluated, now - _PRUNE_HORIZON),
        )

    if not planned:
        return {
            "status": "ok",
            "notify": False,
            "message": "No calendar messages planned for today.",
            "data": {"accounts": accounts, "evaluated": evaluated_count, "planned": []},
        }

    return {
        "status": "ok",
        "notify": True,
        "objective": f"Planned {len(planned)} calendar message(s) for today",
        "message": _render("summary.j2", planned=planned),
        "data": {"accounts": accounts, "evaluated": evaluated_count, "planned": planned},
    }
