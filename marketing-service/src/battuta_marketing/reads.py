"""Read tools: campaign spend and conversions for a window, keyword ideas, and a budget estimate.

Each reads Google Ads through AdLoop and changes nothing. A refusal raises ValueError before any Google call.
"""

from collections.abc import Callable
from typing import Any

from adloop.ads.forecast import discover_keywords, estimate_budget
from adloop.ads.gaql import execute_query

from battuta_marketing.accounts import account_id, config_for, login_customer_id, reject_unknown_fields, require_fields
from battuta_marketing.campaigns import parse_day

_CAMPAIGN_METRICS = (
    "SELECT campaign.id, campaign.name, metrics.cost_micros, metrics.conversions FROM campaign "
    "WHERE segments.date BETWEEN '{start}' AND '{end}'"
)
_WINDOW_FIELDS = {"customer_id", "login_customer_id", "date_range_start", "date_range_end"}
_KEYWORD_IDEA_FIELDS = {"customer_id", "login_customer_id", "seed_keywords", "url", "geo_target_id", "language_id"}
_ESTIMATE_FIELDS = {
    "customer_id",
    "login_customer_id",
    "keywords",
    "daily_budget",
    "geo_target_id",
    "language_id",
    "forecast_days",
}
# Only given options are passed on, so AdLoop's own defaults apply to the rest.
_IDEA_OPTIONS = ("geo_target_id", "language_id")
_ESTIMATE_OPTIONS = ("daily_budget", "geo_target_id", "language_id", "forecast_days")


def _window(arguments: dict[str, Any]) -> tuple[str, str]:
    start = parse_day(arguments.get("date_range_start"), "date_range_start")
    end = parse_day(arguments.get("date_range_end"), "date_range_end")
    if end < start:
        raise ValueError("date_range_end must not be before date_range_start")
    return start.isoformat(), end.isoformat()


def _window_totals(arguments: dict[str, Any], value_of: Callable[[dict], float], key: str) -> dict[str, Any]:
    """Each campaign's total of one value across the window's daily rows, and the account total."""
    reject_unknown_fields(arguments, _WINDOW_FIELDS)
    customer_id = account_id(arguments.get("customer_id"), "customer_id")
    start, end = _window(arguments)
    config = config_for(customer_id, login_customer_id(arguments))
    rows = execute_query(config, customer_id, _CAMPAIGN_METRICS.format(start=start, end=end))

    totals: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = totals.setdefault(
            str(row["campaign.id"]), {"id": row["campaign.id"], "name": row["campaign.name"], key: 0}
        )
        entry[key] += value_of(row)
    campaigns = [{**entry, key: round(entry[key], 2)} for entry in totals.values()]
    return {
        "customer_id": customer_id,
        "campaigns": campaigns,
        f"total_{key}": round(sum(entry[key] for entry in campaigns), 2),
    }


def spend(arguments: dict[str, Any]) -> dict[str, Any]:
    return _window_totals(arguments, lambda row: int(row["metrics.cost_micros"]) / 1_000_000, "spend")


def sign_up_count(arguments: dict[str, Any]) -> dict[str, Any]:
    """Conversions Google Ads records per campaign: the sign-ups, when sign-ups are the tracked conversion."""
    return _window_totals(arguments, lambda row: float(row["metrics.conversions"]), "conversions")


def keyword_ideas(arguments: dict[str, Any]) -> dict[str, Any]:
    reject_unknown_fields(arguments, _KEYWORD_IDEA_FIELDS)
    customer_id = account_id(arguments.get("customer_id"), "customer_id")
    seeds = [text for text in (arguments.get("seed_keywords") or []) if isinstance(text, str) and text.strip()]
    url = arguments.get("url") or ""
    if not seeds and not url:
        raise ValueError("seed_keywords or url required: keyword ideas start from keywords, a web address, or both")
    options = {name: arguments[name] for name in _IDEA_OPTIONS if name in arguments}
    result = discover_keywords(
        config_for(customer_id, login_customer_id(arguments)),
        seed_keywords=seeds,
        url=url,
        customer_id=customer_id,
        **options,
    )
    if "error" in result:
        raise ValueError(result["error"])
    return result


def estimate(arguments: dict[str, Any]) -> dict[str, Any]:
    reject_unknown_fields(arguments, _ESTIMATE_FIELDS)
    customer_id = account_id(arguments.get("customer_id"), "customer_id")
    require_fields(arguments, ["keywords"])
    options = {name: arguments[name] for name in _ESTIMATE_OPTIONS if name in arguments}
    result = estimate_budget(
        config_for(customer_id, login_customer_id(arguments)),
        keywords=arguments["keywords"],
        customer_id=customer_id,
        **options,
    )
    if "error" in result:
        raise ValueError(result["error"])
    return result
