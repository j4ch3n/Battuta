"""Read tools: campaign spend and conversions for a window, keyword ideas, and a budget estimate.

Each reads Google Ads through AdLoop and changes nothing. A refusal raises ValueError before any Google call.
"""

from collections.abc import Callable
from typing import Any

from adloop.ads.forecast import discover_keywords, estimate_budget
from adloop.ads.gaql import execute_query

from battuta_marketing import landing
from battuta_marketing.accounts import config_for, login_customer_id, reject_unknown_fields, require_fields
from battuta_marketing.values import parse_account_id, parse_day

_CAMPAIGN_METRICS = (
    "SELECT campaign.id, campaign.name, metrics.cost_micros, metrics.clicks, metrics.conversions FROM campaign "
    "WHERE segments.date BETWEEN '{start}' AND '{end}'"
)
_WINDOW_FIELDS = {"customer_id", "login_customer_id", "date_range_start", "date_range_end"}
_SIGN_UP_FIELDS = _WINDOW_FIELDS | {"landing_page_start_date"}
_SEARCH_TERMS = (
    "SELECT search_term_view.search_term, search_term_view.status, campaign.id, campaign.name, ad_group.id, "
    "ad_group.name, metrics.clicks, metrics.impressions, metrics.cost_micros, metrics.conversions "
    "FROM search_term_view WHERE segments.date BETWEEN '{start}' AND '{end}' ORDER BY metrics.cost_micros DESC"
)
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


def _window_totals(
    arguments: dict[str, Any], values: dict[str, Callable[[dict], float]], fields: set[str] = _WINDOW_FIELDS
) -> dict[str, Any]:
    """Each campaign's total of each named value across the window's daily rows, and the account totals."""
    reject_unknown_fields(arguments, fields)
    customer_id = parse_account_id(arguments.get("customer_id"), "customer_id")
    start, end = _window(arguments)
    config = config_for(customer_id, login_customer_id(arguments))
    rows = execute_query(config, customer_id, _CAMPAIGN_METRICS.format(start=start, end=end))

    totals: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = totals.setdefault(
            str(row["campaign.id"]),
            {"id": row["campaign.id"], "name": row["campaign.name"], **{key: 0 for key in values}},
        )
        for key, value_of in values.items():
            entry[key] += value_of(row)
    campaigns = [{**entry, **{key: round(entry[key], 2) for key in values}} for entry in totals.values()]
    return {
        "customer_id": customer_id,
        "campaigns": campaigns,
        **{f"total_{key}": round(sum(entry[key] for entry in campaigns), 2) for key in values},
    }


def spend(arguments: dict[str, Any]) -> dict[str, Any]:
    return _window_totals(
        arguments,
        {
            "spend": lambda row: int(row["metrics.cost_micros"]) / 1_000_000,
            "clicks": lambda row: int(row["metrics.clicks"]),
        },
    )


def search_terms(arguments: dict[str, Any]) -> dict[str, Any]:
    """The search terms that triggered a campaign's ads in the window, with Google's status for each term: one entry
    per term, ad group and campaign, totalled over the window's daily rows, costliest first."""
    reject_unknown_fields(arguments, _WINDOW_FIELDS)
    customer_id = parse_account_id(arguments.get("customer_id"), "customer_id")
    start, end = _window(arguments)
    config = config_for(customer_id, login_customer_id(arguments))
    rows = execute_query(config, customer_id, _SEARCH_TERMS.format(start=start, end=end))

    totals: dict[tuple, dict[str, Any]] = {}
    for row in rows:
        key = (
            row["search_term_view.search_term"],
            row["search_term_view.status"],
            row["campaign.id"],
            row["ad_group.id"],
        )
        entry = totals.setdefault(
            key,
            {
                "search_term": row["search_term_view.search_term"],
                "status": row["search_term_view.status"],
                "campaign_id": row["campaign.id"],
                "campaign_name": row["campaign.name"],
                "ad_group_id": row["ad_group.id"],
                "ad_group_name": row["ad_group.name"],
                "clicks": 0,
                "impressions": 0,
                "spend": 0.0,
                "google_recorded_conversions": 0.0,
            },
        )
        entry["clicks"] += int(row["metrics.clicks"])
        entry["impressions"] += int(row["metrics.impressions"])
        entry["spend"] += int(row["metrics.cost_micros"]) / 1_000_000
        entry["google_recorded_conversions"] += float(row["metrics.conversions"])
    terms = [
        {
            **entry,
            "spend": round(entry["spend"], 2),
            "google_recorded_conversions": round(entry["google_recorded_conversions"], 2),
        }
        for entry in totals.values()
    ]
    terms.sort(key=lambda term: term["spend"], reverse=True)
    return {"customer_id": customer_id, "search_terms": terms}


def sign_up_count(arguments: dict[str, Any]) -> dict[str, Any]:
    """Conversions Google Ads records per campaign, and the landing page's own sign-up count. The two are never
    substituted for each other. The landing count covers all time unless landing_page_start_date is given."""
    start = arguments.get("landing_page_start_date")
    landing_start = None if start is None else parse_day(start, "landing_page_start_date")
    totals = _window_totals(
        arguments,
        {"google_recorded_conversions": lambda row: float(row["metrics.conversions"])},
        _SIGN_UP_FIELDS,
    )
    return {**totals, "landing_page_sign_ups": landing.read_sign_ups(landing_start)}


def keyword_ideas(arguments: dict[str, Any]) -> dict[str, Any]:
    reject_unknown_fields(arguments, _KEYWORD_IDEA_FIELDS)
    customer_id = parse_account_id(arguments.get("customer_id"), "customer_id")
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
    customer_id = parse_account_id(arguments.get("customer_id"), "customer_id")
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
