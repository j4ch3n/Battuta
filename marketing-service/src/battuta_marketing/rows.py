"""Google Ads rows, in one place.

Every GAQL query the service runs is here, with the function that runs it and parses its rows into a typed model. AdLoop's
row dicts do not leave this module, so a change to a row's keys is made here and nowhere else.
"""

from typing import Any

from adloop.ads.gaql import execute_query
from adloop.config import AdLoopConfig
from pydantic import BaseModel, ConfigDict


class _Row(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CampaignRef(_Row):
    id: int | str
    name: str
    status: str


class CampaignStatusRow(_Row):
    id: int | str
    name: str
    status: str
    start_date: str
    end_date: str
    total_budget: float


class CampaignMetricRow(_Row):
    id: int | str
    name: str
    cost_micros: int
    clicks: int
    conversions: float


class SearchTermRow(_Row):
    search_term: str
    status: str
    campaign_id: int | str
    campaign_name: str
    ad_group_id: int | str
    ad_group_name: str
    clicks: int
    impressions: int
    cost_micros: int
    conversions: float


class BudgetRow(_Row):
    campaign_id: int | str
    campaign_budget: str
    total_budget: float
    total_budget_micros: int


class AdGroupRef(_Row):
    id: int | str
    status: str


class AdRow(_Row):
    id: int | str
    resource_name: str
    status: str


class AdContentRow(_Row):
    id: int | str
    resource_name: str
    status: str
    headlines: list[str]
    descriptions: list[str]
    final_urls: list[str]
    path1: str
    path2: str


class KeywordRow(_Row):
    resource_name: str
    text: str
    match_type: str
    status: str


class NegativeRow(_Row):
    resource_name: str
    text: str
    match_type: str
    negative: bool


class AdGroupState(_Row):
    """An ad group of a campaign. ads and keywords are set only by the whole-campaign read."""

    ad_group_id: int | str
    name: str
    status: str
    ads: list[AdRow] | None = None
    keywords: list[KeywordRow] | None = None


class CampaignState(_Row):
    campaign_id: int | str
    name: str
    status: str
    start_date: str
    end_date: str
    total_budget_micros: int | None
    bidding_strategy: str | None
    max_cpc_micros: int | None
    location_option: str | None
    location_ids: list[str]
    language_ids: list[str]
    ad_groups: list[AdGroupState]


class CampaignsByName(_Row):
    """The campaigns of one name, as a campaign-name lookup returns them."""

    campaigns: list[CampaignRef]


_CAMPAIGN_STATUS = """
    SELECT campaign.id, campaign.name, campaign.status, campaign.start_date_time, campaign.end_date_time,
           campaign_budget.total_amount_micros
    FROM campaign
    WHERE campaign.status != 'REMOVED'
"""
_CAMPAIGN_METRICS = (
    "SELECT campaign.id, campaign.name, metrics.cost_micros, metrics.clicks, metrics.conversions FROM campaign "
    "WHERE segments.date BETWEEN '{start}' AND '{end}'"
)
_SEARCH_TERMS = (
    "SELECT search_term_view.search_term, search_term_view.status, campaign.id, campaign.name, ad_group.id, "
    "ad_group.name, metrics.clicks, metrics.impressions, metrics.cost_micros, metrics.conversions "
    "FROM search_term_view WHERE segments.date BETWEEN '{start}' AND '{end}' ORDER BY metrics.cost_micros DESC"
)
_CAMPAIGN_REF = "SELECT campaign.id, campaign.name, campaign.status FROM campaign WHERE campaign.id = {campaign_id}"
_CAMPAIGN_BUDGET = (
    "SELECT campaign.id, campaign.campaign_budget, campaign_budget.total_amount_micros "
    "FROM campaign WHERE campaign.id = {campaign_id}"
)
_AD_GROUP_REF = "SELECT ad_group.id, ad_group.status FROM ad_group WHERE ad_group.id = {ad_group_id}"
_ADS = (
    "SELECT ad_group_ad.resource_name, ad_group_ad.ad.id, ad_group_ad.status, ad_group_ad.ad_group "
    "FROM ad_group_ad WHERE ad_group.id = {ad_group_id}"
)
_AD_CONTENTS = (
    "SELECT ad_group_ad.resource_name, ad_group_ad.ad.id, ad_group_ad.status, ad_group_ad.ad_group, "
    "ad_group_ad.ad.final_urls, ad_group_ad.ad.responsive_search_ad.headlines, "
    "ad_group_ad.ad.responsive_search_ad.descriptions, ad_group_ad.ad.responsive_search_ad.path1, "
    "ad_group_ad.ad.responsive_search_ad.path2 FROM ad_group_ad WHERE ad_group.id = {ad_group_id}"
)
_KEYWORDS = (
    "SELECT ad_group_criterion.resource_name, ad_group_criterion.keyword.text, "
    "ad_group_criterion.keyword.match_type, ad_group_criterion.status, ad_group_criterion.ad_group "
    "FROM ad_group_criterion WHERE ad_group.id = {ad_group_id}"
)
_NEGATIVES = (
    "SELECT campaign_criterion.resource_name, campaign_criterion.negative, campaign_criterion.keyword.text, "
    "campaign_criterion.keyword.match_type FROM campaign_criterion WHERE campaign.id = {campaign_id}"
)
_STATE_CAMPAIGN = (
    "SELECT campaign.id, campaign.name, campaign.status, campaign.start_date_time, "
    "campaign.end_date_time, campaign.bidding_strategy_type, campaign.target_spend.cpc_bid_ceiling_micros, "
    "campaign.geo_target_type_setting.positive_geo_target_type, campaign_budget.total_amount_micros "
    "FROM campaign WHERE campaign.id = {campaign_id}"
)
_STATE_AD_GROUPS = (
    "SELECT ad_group.id, ad_group.name, ad_group.status, ad_group.campaign FROM ad_group "
    "WHERE campaign.id = {campaign_id}"
)
_STATE_CRITERIA = (
    "SELECT campaign_criterion.campaign, campaign_criterion.location.geo_target_constant, "
    "campaign_criterion.language.language_constant FROM campaign_criterion WHERE campaign.id = {campaign_id}"
)
_FIND_BY_NAME = "SELECT campaign.id, campaign.name, campaign.status FROM campaign WHERE campaign.name = '{name}'"


def _last_part(resource: str) -> str:
    return resource.rsplit("/", 1)[-1]


def _texts(items: list[Any] | None) -> list[str]:
    """Headline and description entries as text, whether the read gave strings or dicts with a text key."""
    return [item["text"] if isinstance(item, dict) else item for item in items or []]


def campaign_status(config: AdLoopConfig, customer_id: str) -> list[CampaignStatusRow]:
    return [
        CampaignStatusRow(
            id=row["campaign.id"],
            name=row["campaign.name"],
            status=row["campaign.status"],
            start_date=str(row["campaign.start_date_time"])[:10],
            end_date=str(row["campaign.end_date_time"])[:10],
            total_budget=int(row["campaign_budget.total_amount_micros"]) / 1_000_000,
        )
        for row in execute_query(config, customer_id, _CAMPAIGN_STATUS)
    ]


def campaign_metrics(config: AdLoopConfig, customer_id: str, start: str, end: str) -> list[CampaignMetricRow]:
    return [
        CampaignMetricRow(
            id=row["campaign.id"],
            name=row["campaign.name"],
            cost_micros=row["metrics.cost_micros"],
            clicks=row["metrics.clicks"],
            conversions=row["metrics.conversions"],
        )
        for row in execute_query(config, customer_id, _CAMPAIGN_METRICS.format(start=start, end=end))
    ]


def search_terms(config: AdLoopConfig, customer_id: str, start: str, end: str) -> list[SearchTermRow]:
    return [
        SearchTermRow(
            search_term=row["search_term_view.search_term"],
            status=row["search_term_view.status"],
            campaign_id=row["campaign.id"],
            campaign_name=row["campaign.name"],
            ad_group_id=row["ad_group.id"],
            ad_group_name=row["ad_group.name"],
            clicks=row["metrics.clicks"],
            impressions=row["metrics.impressions"],
            cost_micros=row["metrics.cost_micros"],
            conversions=row["metrics.conversions"],
        )
        for row in execute_query(config, customer_id, _SEARCH_TERMS.format(start=start, end=end))
    ]


def campaign_ref(config: AdLoopConfig, customer_id: str, campaign_id: str) -> CampaignRef | None:
    rows = execute_query(config, customer_id, _CAMPAIGN_REF.format(campaign_id=campaign_id))
    if not rows:
        return None
    row = rows[0]
    return CampaignRef(id=row["campaign.id"], name=row["campaign.name"], status=row["campaign.status"])


def campaign_budget(config: AdLoopConfig, customer_id: str, campaign_id: str) -> BudgetRow | None:
    rows = execute_query(config, customer_id, _CAMPAIGN_BUDGET.format(campaign_id=campaign_id))
    if not rows:
        return None
    row = rows[0]
    total_micros = int(row["campaign_budget.total_amount_micros"])
    return BudgetRow(
        campaign_id=row["campaign.id"],
        campaign_budget=row["campaign.campaign_budget"],
        total_budget=total_micros / 1_000_000,
        total_budget_micros=total_micros,
    )


def ad_group_ref(config: AdLoopConfig, customer_id: str, ad_group_id: str) -> AdGroupRef | None:
    rows = execute_query(config, customer_id, _AD_GROUP_REF.format(ad_group_id=ad_group_id))
    found = [row for row in rows if str(row["ad_group.id"]) == ad_group_id]
    if not found:
        return None
    return AdGroupRef(id=found[0]["ad_group.id"], status=found[0]["ad_group.status"])


def ads(config: AdLoopConfig, customer_id: str, ad_group_id: str, names: list[str] | None) -> list[AdRow]:
    rows = execute_query(config, customer_id, _ADS.format(ad_group_id=ad_group_id))
    return [
        AdRow(id=row["ad_group_ad.ad.id"], resource_name=row["ad_group_ad.resource_name"], status=row["ad_group_ad.status"])
        for row in rows
        if _last_part(row["ad_group_ad.ad_group"]) == str(ad_group_id)
        and (names is None or row["ad_group_ad.resource_name"] in names)
    ]


def ad_contents(
    config: AdLoopConfig, customer_id: str, ad_group_id: str, names: list[str] | None
) -> list[AdContentRow]:
    """The ads of the group with their content, as an add compares them. REMOVED ads are left out."""
    rows = execute_query(config, customer_id, _AD_CONTENTS.format(ad_group_id=ad_group_id))
    return [
        AdContentRow(
            id=row["ad_group_ad.ad.id"],
            resource_name=row["ad_group_ad.resource_name"],
            status=row["ad_group_ad.status"],
            headlines=_texts(row["ad_group_ad.ad.responsive_search_ad.headlines"]),
            descriptions=_texts(row["ad_group_ad.ad.responsive_search_ad.descriptions"]),
            final_urls=list(row["ad_group_ad.ad.final_urls"] or []),
            path1=row["ad_group_ad.ad.responsive_search_ad.path1"] or "",
            path2=row["ad_group_ad.ad.responsive_search_ad.path2"] or "",
        )
        for row in rows
        if row["ad_group_ad.status"] != "REMOVED"
        and _last_part(row["ad_group_ad.ad_group"]) == str(ad_group_id)
        and (names is None or row["ad_group_ad.resource_name"] in names)
    ]


def keywords(config: AdLoopConfig, customer_id: str, ad_group_id: str, names: list[str] | None) -> list[KeywordRow]:
    rows = execute_query(config, customer_id, _KEYWORDS.format(ad_group_id=ad_group_id))
    return [
        KeywordRow(
            resource_name=row["ad_group_criterion.resource_name"],
            text=row["ad_group_criterion.keyword.text"],
            match_type=row["ad_group_criterion.keyword.match_type"],
            status=row["ad_group_criterion.status"],
        )
        for row in rows
        if _last_part(row["ad_group_criterion.ad_group"]) == str(ad_group_id)
        and (names is None or row["ad_group_criterion.resource_name"] in names)
    ]


def negatives(config: AdLoopConfig, customer_id: str, campaign_id: str, names: list[str] | None) -> list[NegativeRow]:
    rows = execute_query(config, customer_id, _NEGATIVES.format(campaign_id=campaign_id))
    return [
        NegativeRow(
            resource_name=row["campaign_criterion.resource_name"],
            text=row["campaign_criterion.keyword.text"],
            match_type=row["campaign_criterion.keyword.match_type"],
            negative=row["campaign_criterion.negative"],
        )
        for row in rows
        if names is None or row["campaign_criterion.resource_name"] in names
    ]


def campaign_state(config: AdLoopConfig, customer_id: str, campaign_id: int) -> CampaignState | None:
    """The campaign's settings, and its ad groups by name and status, as the campaign's own read sees them."""
    rows = execute_query(config, customer_id, _STATE_CAMPAIGN.format(campaign_id=campaign_id))
    if not rows:
        return None
    row = rows[0]
    # Each query's WHERE clause already names this campaign for Google. The check here keeps the read correct
    # for any rows the query returns, and it is what matches the ad group and criteria to this campaign.
    resource = f"customers/{customer_id}/campaigns/{campaign_id}"
    groups = execute_query(config, customer_id, _STATE_AD_GROUPS.format(campaign_id=campaign_id))
    criteria = execute_query(config, customer_id, _STATE_CRITERIA.format(campaign_id=campaign_id))
    criteria = [criterion for criterion in criteria if criterion["campaign_criterion.campaign"] == resource]
    return CampaignState(
        campaign_id=row["campaign.id"],
        name=row["campaign.name"],
        status=row["campaign.status"],
        start_date=str(row["campaign.start_date_time"])[:10],
        end_date=str(row["campaign.end_date_time"])[:10],
        total_budget_micros=row["campaign_budget.total_amount_micros"],
        bidding_strategy=row["campaign.bidding_strategy_type"],
        max_cpc_micros=row["campaign.target_spend.cpc_bid_ceiling_micros"],
        location_option=row["campaign.geo_target_type_setting.positive_geo_target_type"],
        location_ids=[
            criterion["campaign_criterion.location.geo_target_constant"].rsplit("/", 1)[-1]
            for criterion in criteria
            if criterion["campaign_criterion.location.geo_target_constant"]
        ],
        language_ids=[
            criterion["campaign_criterion.language.language_constant"].rsplit("/", 1)[-1]
            for criterion in criteria
            if criterion["campaign_criterion.language.language_constant"]
        ],
        ad_groups=[
            AdGroupState(ad_group_id=group["ad_group.id"], name=group["ad_group.name"], status=group["ad_group.status"])
            for group in groups
            if group["ad_group.campaign"] == resource
        ],
    )


def find_campaigns_by_name(config: AdLoopConfig, customer_id: str, name: str) -> list[CampaignRef]:
    escaped = name.replace("\\", "\\\\").replace("'", "\\'")
    return [
        CampaignRef(id=row["campaign.id"], name=row["campaign.name"], status=row["campaign.status"])
        for row in execute_query(config, customer_id, _FIND_BY_NAME.format(name=escaped))
    ]
