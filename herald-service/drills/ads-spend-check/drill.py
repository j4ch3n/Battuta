"""Herald script drill that checks each configured campaign's budget with the marketing CLI.

WARN warns once per campaign. PAUSE pauses the campaign, the one change allowed without the owner's yes. A campaign that
is already PAUSED is skipped, so it stays silent. An unreadable Google read is reported and never pauses anything.
"""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

# ctx.run_cmd has no stdin, so the JSON arguments go through a positional argument, never into the shell text.
_CLI_SCRIPT = 'printf "%s" "$1" | battuta-marketing call "$2"'
_TIMEOUT = 60


def _clean(value: Any, max_len: int) -> str:
    """Collapse control characters and whitespace, then cap to `max_len` code points."""
    flat = "".join(" " if unicodedata.category(ch) == "Cc" else ch for ch in str(value or ""))
    text = " ".join(flat.split())
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


def _percent(value: Any) -> str:
    return "unknown" if value is None else f"{float(value):.1%}"


_TEMPLATES = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    undefined=StrictUndefined,
    autoescape=False,
)
_TEMPLATES.filters["clean"] = _clean
_TEMPLATES.filters["percent"] = _percent


async def _call(ctx: Any, tool: str, arguments: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Run one marketing tool. Returns (result, None), or (None, reason) when the call failed."""
    try:
        res = await ctx.run_cmd(["sh", "-c", _CLI_SCRIPT, "sh", json.dumps(arguments), tool], timeout=_TIMEOUT)
    except OSError:
        return None, f"{tool} could not run"
    try:
        payload = json.loads(res.stdout or "")
    except ValueError:
        payload = None
    if res.returncode == 0 and isinstance(payload, dict) and "error" not in payload:
        return payload, None
    error = payload.get("error") if isinstance(payload, dict) else None
    kind = error.get("type") if isinstance(error, dict) else None
    if kind == "NotLinked":
        return None, f"{tool} not linked: run battuta-project ads link <project> <customer_id>"
    return None, f"{tool} failed ({kind or 'no result'})"


async def _check_campaign(ctx: Any, customer_id: str, campaign_id: str) -> dict[str, Any] | None:
    """Judge one campaign's budget and act on the verdict. Returns the notice to send, or None for silence."""
    key = f"warned:{campaign_id}"
    check, failure = await _call(ctx, "ads_budget_check", {"customer_id": customer_id, "campaign_id": campaign_id})
    if check is not None and check.get("status") == "PAUSED":
        return None  # already paused: nothing is spending, so no verdict, no notice and no pause
    verdict = check.get("verdict") if check is not None else None
    if verdict not in ("OK", "WARN", "PAUSE"):
        reason = failure or check.get("read_error") or "no verdict"
        return {"campaign_id": campaign_id, "action": "unreadable", "reason": reason}

    notice: dict[str, Any] = {"campaign_id": campaign_id, "ratio": check.get("ratio")}
    if verdict == "OK":
        if not ctx.dry_run:
            await ctx.state.delete(key)
        return None
    if verdict == "WARN":
        if await ctx.state.get(key):
            return None
        if not ctx.dry_run:
            await ctx.state.set(key, True)
        return {**notice, "action": "warn"}

    if ctx.dry_run:
        return {**notice, "action": "would_pause"}
    paused, failure = await _call(ctx, "ads_pause_campaign", {"customer_id": customer_id, "campaign_id": campaign_id})
    if failure is not None:
        return {**notice, "action": "pause_failed", "reason": failure}
    status = paused.get("status")
    if status == "ALREADY_IN_PLACE":
        return None  # still over budget from an earlier run; the earlier notice stands
    if status == "CHANGED":
        return {**notice, "action": "paused"}
    return {**notice, "action": "pause_unconfirmed", "reason": str(status)}


async def invoke(ctx: Any, params: dict[str, Any]) -> dict[str, Any]:
    customer_id = str(params.get("customer_id") or "").strip()
    campaign_ids = [str(item).strip() for item in params.get("campaign_ids") or [] if str(item).strip()]
    if not customer_id or not campaign_ids:
        return {
            "status": "error",
            "error_code": "missing_params",
            "message": "customer_id and campaign_ids are required",
        }

    actions: list[dict[str, Any]] = []
    for campaign_id in campaign_ids:
        notice = await _check_campaign(ctx, customer_id, campaign_id)
        if notice is not None:
            actions.append(notice)
    data = {"checked": len(campaign_ids), "actions": actions}
    if not actions:
        return {"status": "ok", "notify": False, "data": data}
    message = _TEMPLATES.get_template("spend-check.j2").render(customer_id=customer_id, actions=actions)
    return {"status": "ok", "notify": True, "kind": "message", "message": message, "data": data}
