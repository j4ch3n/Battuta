"""Herald script drill that reports each configured campaign's spend and clicks for a day.

It drafts negative keywords as text only, for the owner to review. It never adds a keyword and calls no live tool.
"""

from __future__ import annotations

import json
import unicodedata
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

# ctx.run_cmd has no stdin, so the JSON arguments go through a positional argument, never into the shell text.
_CLI_SCRIPT = 'printf "%s" "$1" | battuta-marketing call "$2"'
_TIMEOUT = 60
_MAX_LISTED = 10
_TERM_MAX = 80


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


async def _call(ctx: Any, tool: str, arguments: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Run one marketing tool. Returns (result, None), or (None, reason) when the read failed."""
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
    return None, f"{tool} failed ({kind or 'no result'})"


def _negative_drafts(search_terms: Any, campaign_id: str) -> list[str]:
    """Search terms that spent money and recorded no Google sign-ups, once each, never blank."""
    drafts: list[str] = []
    seen: set[str] = set()
    for row in search_terms or []:
        if str(row.get("campaign_id")) != campaign_id or not row.get("spend") or row.get("google_recorded_conversions"):
            continue
        term = _clean(row.get("search_term"), _TERM_MAX)
        if not term or term.lower() in seen:
            continue
        seen.add(term.lower())
        drafts.append(term)
    return drafts


def _campaign_report(
    campaign_id: str,
    spend: dict[str, Any] | None,
    spend_failure: str | None,
    terms: dict[str, Any] | None,
    terms_failure: str | None,
) -> dict[str, Any]:
    report: dict[str, Any] = {
        "campaign_id": campaign_id,
        "name": "",
        "spend": None,
        "clicks": None,
        "terms_read": terms is not None,
        "drafts": [],
        "more": 0,
        "unreadable": [failure for failure in (spend_failure, terms_failure) if failure],
    }
    if spend is not None:
        row = next((c for c in spend.get("campaigns") or [] if str(c.get("id")) == campaign_id), None)
        report["name"] = _clean(row.get("name"), 120) if row else ""
        report["spend"] = round(float(row["spend"]), 2) if row else 0.0
        report["clicks"] = int(row["clicks"]) if row else 0
    if terms is not None:
        drafts = _negative_drafts(terms.get("search_terms"), campaign_id)
        report["drafts"] = drafts[:_MAX_LISTED]
        report["more"] = max(0, len(drafts) - _MAX_LISTED)
    return report


async def invoke(ctx: Any, params: dict[str, Any]) -> dict[str, Any]:
    customer_id = str(params.get("customer_id") or "").strip()
    campaign_ids = [str(item).strip() for item in params.get("campaign_ids") or [] if str(item).strip()]
    if not customer_id or not campaign_ids:
        return {
            "status": "error",
            "error_code": "missing_params",
            "message": "customer_id and campaign_ids are required",
        }

    yesterday = (date.today() - timedelta(days=1)).isoformat()
    start = str(params.get("date_range_start") or yesterday)
    end = str(params.get("date_range_end") or start)
    window = {"customer_id": customer_id, "date_range_start": start, "date_range_end": end}
    # Both reads cover the whole account, so each is made once and filtered to each configured campaign.
    spend, spend_failure = await _call(ctx, "ads_spend", window)
    terms, terms_failure = await _call(ctx, "ads_search_terms", window)

    campaigns = [
        _campaign_report(campaign_id, spend, spend_failure, terms, terms_failure) for campaign_id in campaign_ids
    ]
    message = _TEMPLATES.get_template("daily-report.j2").render(
        customer_id=customer_id,
        start=start,
        end=end,
        campaigns=campaigns,
    )
    return {
        "status": "ok",
        "notify": True,
        "kind": "message",
        "message": message,
        "data": {"start": start, "end": end, "campaigns": campaigns},
    }
