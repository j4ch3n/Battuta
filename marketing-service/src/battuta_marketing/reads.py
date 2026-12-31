"""Read tools: campaign spend and conversions for a window, keyword ideas, and a budget estimate.

Each reads Google Ads through AdLoop and changes nothing. A refusal raises ValueError before any Google call.
"""

from datetime import date
from typing import Any

from adloop.ads.forecast import discover_keywords, estimate_budget

from battuta_marketing import landing, rows, settings
from battuta_marketing.accounts import config_for
from battuta_marketing.inputs import (
    EstimateInput,
    KeywordIdeasInput,
    SearchTermsInput,
    SignUpCountInput,
    SpendInput,
    WindowRequest,
)
from battuta_marketing.results import (
    AdLoopReport,
    CampaignSpend,
    ConversionCampaign,
    SearchTerm,
    SearchTermsReport,
    SignUpReport,
    SpendReport,
)

# Only options the caller gave are passed on, so AdLoop's own defaults apply to the rest. The geo target and language
# are never left to AdLoop's defaults: see _geo_and_language.
_ESTIMATE_OPTIONS = ("daily_budget", "forecast_days")


def _window(request: WindowRequest) -> tuple[str, str]:
    return request.date_range_start, request.date_range_end


def _total(values: list[int | float]) -> int | float:
    """The sum of the values, rounded to cents. A sum of no values is 0, an int, as it always has been."""
    return round(sum(values), 2)


def _given(request: Any, names: tuple[str, ...]) -> dict[str, Any]:
    """The options the caller gave, with the values as they were given."""
    return {name: getattr(request, name) for name in names if name in request.model_fields_set}


def _geo_and_language(request: Any) -> dict[str, str]:
    """The geo target and language sent to AdLoop: the caller's, or the service's defaults, the same ones campaign
    create uses."""
    defaults = settings.load()
    return {
        "geo_target_id": defaults.default_location[0] if request.geo_target_id is None else request.geo_target_id,
        "language_id": defaults.default_language_id if request.language_id is None else request.language_id,
    }


def spend(request: SpendInput) -> SpendReport:
    customer_id = request.customer_id
    start, end = _window(request)
    config = config_for(customer_id, request.login_customer_id)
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


def search_terms(request: SearchTermsInput) -> SearchTermsReport:
    """The search terms that triggered a campaign's ads in the window, with Google's status for each term: one entry
    per term, ad group and campaign, totalled over the window's daily rows, costliest first."""
    customer_id = request.customer_id
    start, end = _window(request)
    config = config_for(customer_id, request.login_customer_id)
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


def sign_up_count(request: SignUpCountInput) -> SignUpReport:
    """Conversions Google Ads records per campaign, and the landing page's own sign-up count. The two are never
    substituted for each other. The landing count covers all time unless landing_page_start_date is given."""
    start = request.landing_page_start_date
    landing_start = None if start is None else date.fromisoformat(start)
    customer_id = request.customer_id
    window_start, window_end = _window(request)
    config = config_for(customer_id, request.login_customer_id)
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


def keyword_ideas(request: KeywordIdeasInput) -> AdLoopReport:
    seeds = [text for text in request.seed_keywords if text.strip()]
    result = discover_keywords(
        config_for(request.customer_id, request.login_customer_id),
        seed_keywords=seeds,
        url=request.url,
        customer_id=request.customer_id,
        **_geo_and_language(request),
    )
    if "error" in result:
        raise ValueError(result["error"])
    return AdLoopReport.model_validate(result)


def estimate(request: EstimateInput) -> AdLoopReport:
    result = estimate_budget(
        config_for(request.customer_id, request.login_customer_id),
        keywords=[keyword.model_dump(exclude_unset=True) for keyword in request.keywords],
        customer_id=request.customer_id,
        **_given(request, _ESTIMATE_OPTIONS),
        **_geo_and_language(request),
    )
    if "error" in result:
        raise ValueError(result["error"])
    return AdLoopReport.model_validate(result)
