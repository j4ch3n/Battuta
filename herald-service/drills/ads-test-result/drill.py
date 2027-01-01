"""Herald script drill that reports each configured campaign's test verdict from the marketing CLI.

The verdict is judged by the marketing service on Google's clicks and the sign-up total of the project named by `project`.
Nothing is changed in Google. No verdict is judged without a project named, which keeps the check off by default, and an
unreadable read gives no verdict.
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
_VERDICTS = ("NOT_ENOUGH_CLICKS", "CONTINUE", "OWNER_DECIDES", "STOP_OR_CHANGE")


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


def _verdict_report(campaign_id: str, result: dict[str, Any] | None, failure: str | None) -> dict[str, Any]:
    verdict = result.get("verdict") if result is not None else None
    if verdict not in _VERDICTS:
        reason = failure or (result or {}).get("read_error") or "no verdict"
        return {"campaign_id": campaign_id, "verdict": None, "reason": reason}
    sign_ups = (result.get("landing_page_sign_ups") or {}).get("sign_ups")
    return {
        "campaign_id": campaign_id,
        "verdict": verdict,
        "clicks": result.get("clicks"),
        "sign_ups": sign_ups,
        "rate": result.get("rate"),
        "reason": None,
    }


async def invoke(ctx: Any, params: dict[str, Any]) -> dict[str, Any]:
    customer_id = str(params.get("customer_id") or "").strip()
    campaign_ids = [str(item).strip() for item in params.get("campaign_ids") or [] if str(item).strip()]
    if not customer_id or not campaign_ids:
        return {
            "status": "error",
            "error_code": "missing_params",
            "message": "customer_id and campaign_ids are required",
        }

    project = str(params.get("project") or "").strip()
    campaigns: list[dict[str, Any]] = []
    for campaign_id in campaign_ids:
        if not project:
            # Off by default: no verdict is judged without the project whose sign-up total it needs.
            campaigns.append(_verdict_report(campaign_id, None, "no project was named, so no verdict was judged"))
            continue
        arguments = {"customer_id": customer_id, "campaign_id": campaign_id, "project": project}
        result, failure = await _call(ctx, "ads_test_result", arguments)
        campaigns.append(_verdict_report(campaign_id, result, failure))
    message = _TEMPLATES.get_template("test-result.j2").render(customer_id=customer_id, campaigns=campaigns)
    return {"status": "ok", "notify": True, "kind": "message", "message": message, "data": {"campaigns": campaigns}}
