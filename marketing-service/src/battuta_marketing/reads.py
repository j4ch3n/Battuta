"""Read tools: campaign spend and conversions for a window, keyword ideas, and a budget estimate.

Each reads Google Ads through AdLoop and changes nothing. A refusal raises ValueError before any Google call.
"""

from typing import Any

from adloop.ads.forecast import discover_keywords, estimate_budget

from battuta_marketing import landing, rows
from battuta_marketing.accounts import config_for, login_customer_id
from battuta_marketing.results import (
    AdLoopReport,
    CampaignSpend,
    ConversionCampaign,
    SearchTerm,
    SearchTermsReport,
    SignUpReport,
    SpendReport,
)
from battuta_marketing.values import parse_account_id, parse_day

# Only given options are passed on, so AdLoop's own defaults apply to the rest.
_IDEA_OPTIONS = ("geo_target_id", "language_id")
_ESTIMATE_OPTIONS = ("daily_budget", "geo_target_id", "language_id", "forecast_days")


def _window(arguments: dict[str, Any]) -> tuple[str, str]:
    start = parse_day(arguments.get("date_range_start"), "date_range_start")
    end = parse_day(arguments.get("date_range_end"), "date_range_end")
    if end < start:
        raise ValueError("date_range_end must not be before date_range_start")
    return start.isoformat(), end.isoformat()


def _total(values: list[int | float]) -> int | float:
    """The sum of the values, rounded to cents. A sum of no values is 0, an int, as it always has been."""
    return round(sum(values), 2)


def spend(arguments: dict[str, Any]) -> SpendReport:
    customer_id = parse_account_id(arguments.get("customer_id"), "customer_id")
    start, end = _window(arguments)
    config = config_for(customer_id, login_customer_id(arguments))
    metric_rows = rows.campaign_metrics(config, customer_id, start, end)
    totals: dict[str, dict[str, Any]] = {}
    for row in metric_rows:
        entry = totals.setdefault(str(row.id), {"id": row.id, "name": row.name, "spend": 0, "clicks": 0})
        entry["spend"] += row.cost_micros / 1_000_000
        entry["clicks"] += row.clicks
    campaigns = [
        CampaignSpend(id=entry["id"], name=entry["name"], spend=round(entry["spend"], 2), clicks=round(entry["clicks"]))
        for entry in totals.values()
    ]
    return SpendReport(
        customer_id=customer_id,
        campaigns=campaigns,
        total_spend=_total([campaign.spend for campaign in campaigns]),
        total_clicks=_total([campaign.clicks for campaign in campaigns]),
    )


def search_terms(arguments: dict[str, Any]) -> SearchTermsReport:
    """The search terms that triggered a campaign's ads in the window, with Google's status for each term: one entry
    per term, ad group and campaign, totalled over the window's daily rows, costliest first."""
    customer_id = parse_account_id(arguments.get("customer_id"), "customer_id")
    start, end = _window(arguments)
    config = config_for(customer_id, login_customer_id(arguments))
    term_rows = rows.search_terms(config, customer_id, start, end)
    totals: dict[tuple, dict[str, Any]] = {}
    for row in term_rows:
        key = (row.search_term, row.status, row.campaign_id, row.ad_group_id)
        entry = totals.setdefault(
            key,
            {
                "search_term": row.search_term,
                "status": row.status,
                "campaign_id": row.campaign_id,
                "campaign_name": row.campaign_name,
                "ad_group_id": row.ad_group_id,
                "ad_group_name": row.ad_group_name,
                "clicks": 0,
                "impressions": 0,
                "spend": 0.0,
                "google_recorded_conversions": 0.0,
            },
        )
        entry["clicks"] += row.clicks
        entry["impressions"] += row.impressions
        entry["spend"] += row.cost_micros / 1_000_000
        entry["google_recorded_conversions"] += row.conversions
    terms = [
        SearchTerm(
            **{
                **entry,
                "spend": round(entry["spend"], 2),
                "google_recorded_conversions": round(entry["google_recorded_conversions"], 2),
            }
        )
        for entry in totals.values()
    ]
    terms.sort(key=lambda term: term.spend, reverse=True)
    return SearchTermsReport(customer_id=customer_id, search_terms=terms)


def sign_up_count(arguments: dict[str, Any]) -> SignUpReport:
    """Conversions Google Ads records per campaign, and the landing page's own sign-up count. The two are never
    substituted for each other. The landing count covers all time unless landing_page_start_date is given."""
    start = arguments.get("landing_page_start_date")
    landing_start = None if start is None else parse_day(start, "landing_page_start_date")
    customer_id = parse_account_id(arguments.get("customer_id"), "customer_id")
    window_start, window_end = _window(arguments)
    config = config_for(customer_id, login_customer_id(arguments))
    metric_rows = rows.campaign_metrics(config, customer_id, window_start, window_end)
    totals: dict[str, dict[str, Any]] = {}
    for row in metric_rows:
        entry = totals.setdefault(str(row.id), {"id": row.id, "name": row.name, "google_recorded_conversions": 0})
        entry["google_recorded_conversions"] += row.conversions
    campaigns = [
        ConversionCampaign(
            id=entry["id"],
            name=entry["name"],
            google_recorded_conversions=round(entry["google_recorded_conversions"], 2),
        )
        for entry in totals.values()
    ]
    return SignUpReport(
        customer_id=customer_id,
        campaigns=campaigns,
        total_google_recorded_conversions=_total([campaign.google_recorded_conversions for campaign in campaigns]),
        landing_page_sign_ups=landing.read_sign_ups(landing_start),
    )


def keyword_ideas(arguments: dict[str, Any]) -> AdLoopReport:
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
    return AdLoopReport.model_validate(result)


def estimate(arguments: dict[str, Any]) -> AdLoopReport:
    customer_id = parse_account_id(arguments.get("customer_id"), "customer_id")
    options = {name: arguments[name] for name in _ESTIMATE_OPTIONS if name in arguments}
    result = estimate_budget(
        config_for(customer_id, login_customer_id(arguments)),
        keywords=arguments["keywords"],
        customer_id=customer_id,
        **options,
    )
    if "error" in result:
        raise ValueError(result["error"])
    return AdLoopReport.model_validate(result)
