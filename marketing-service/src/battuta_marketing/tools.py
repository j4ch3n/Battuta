"""The service's own tools. Each calls AdLoop's read, draft or live path; AdLoop's tool registry is never exposed."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from adloop.ads.gaql import execute_query

from battuta_marketing import changes, reads, startup
from battuta_marketing.accounts import ACCOUNT_ID_SCHEMA, config_for, login_customer_id
from battuta_marketing.values import parse_account_id
from battuta_marketing.campaigns import apply_search_campaign, create_search_campaign

# Google Ads is the only source of campaign state, so this reads it live and stores nothing.
CAMPAIGN_STATUS_QUERY = """
    SELECT campaign.id, campaign.name, campaign.status, campaign.start_date_time, campaign.end_date_time,
           campaign_budget.total_amount_micros
    FROM campaign
    WHERE campaign.status != 'REMOVED'
"""
_DAY_SCHEMA = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}
_ENTITY_ID_SCHEMA = {"type": ["integer", "string"]}
_OWNER_FLAG = {"type": "boolean"}
_CAMPAIGN = {"customer_id": ACCOUNT_ID_SCHEMA, "login_customer_id": ACCOUNT_ID_SCHEMA, "campaign_id": _ENTITY_ID_SCHEMA}
_MATCH_TYPE = {"type": "string", "enum": ["EXACT", "PHRASE", "BROAD"]}


class UnknownToolError(LookupError):
    """The name is not one of this service's tools."""


def _campaign_status(arguments: dict[str, Any]) -> dict[str, Any]:
    customer_id = parse_account_id(arguments.get("customer_id"), "customer_id")
    config = config_for(customer_id, login_customer_id(arguments))
    rows = execute_query(config, customer_id, CAMPAIGN_STATUS_QUERY)
    campaigns = [
        {
            "id": row["campaign.id"],
            "name": row["campaign.name"],
            "status": row["campaign.status"],
            "start_date": str(row["campaign.start_date_time"])[:10],
            "end_date": str(row["campaign.end_date_time"])[:10],
            "total_budget": int(row["campaign_budget.total_amount_micros"]) / 1_000_000,
        }
        for row in rows
    ]
    return {"customer_id": customer_id, "campaigns": campaigns}


@dataclass(frozen=True)
class _Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], dict[str, Any]]


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


_TOOLS = (
    _Tool(
        name="ads_campaign_status",
        description=(
            "List a Google Ads account's campaigns (id, name, status, start and end dates, total budget), "
            "read live from Google. Read-only."
        ),
        input_schema=_schema(
            {"customer_id": ACCOUNT_ID_SCHEMA, "login_customer_id": ACCOUNT_ID_SCHEMA}, ["customer_id"]
        ),
        handler=_campaign_status,
    ),
    _Tool(
        name="ads_create_search_campaign",
        description=(
            "Preview a paused Google Ads Search campaign with a total budget and an end date 3 to 90 days after "
            "its start date. The campaign bids Maximise clicks up to max_cpc, which is required. Location is a list "
            "of geo target IDs (default United Kingdom); language defaults to English. Validates the request, "
            "dry-runs it with Google, and creates nothing. Returns a plan_id and the preview for the owner. A request "
            "without a total budget, start date, end date or max CPC is refused. A campaign of that name that is not "
            "removed is already in the account: it is returned instead, with its settings not compared with the "
            "request, and nothing is created."
        ),
        input_schema=_schema(
            {
                "customer_id": ACCOUNT_ID_SCHEMA,
                "login_customer_id": ACCOUNT_ID_SCHEMA,
                "campaign_name": {"type": "string", "minLength": 1},
                "total_budget": {"type": "number", "exclusiveMinimum": 0},
                "start_date": _DAY_SCHEMA,
                "end_date": _DAY_SCHEMA,
                "max_cpc": {"type": "number", "exclusiveMinimum": 0},
                "location": {"type": "array", "minItems": 1, "items": _ENTITY_ID_SCHEMA},
                "language_id": _ENTITY_ID_SCHEMA,
            },
            ["customer_id", "campaign_name", "total_budget", "start_date", "end_date", "max_cpc"],
        ),
        handler=create_search_campaign,
    ),
    _Tool(
        name="ads_apply_search_campaign",
        description=(
            "Create the campaign previewed by ads_create_search_campaign, in Google Ads, paused. This is a live "
            "change that spends money: it needs the owner's yes in chat. Pass owner_confirmed true only after "
            "that yes. Refused unless the plan_id is pending and its dry run passed. A campaign of that name that is "
            "not removed, if already in the account, is returned instead and nothing is created. The result is read "
            "back from Google."
        ),
        input_schema=_schema(
            {"plan_id": {"type": "string", "minLength": 1}, "owner_confirmed": {"type": "boolean"}},
            ["plan_id", "owner_confirmed"],
        ),
        handler=apply_search_campaign,
    ),
    _Tool(
        name="ads_spend",
        description=(
            "Spend and clicks per campaign for a date window; spend is in the account currency. Read live from "
            "Google. Read-only."
        ),
        input_schema=_schema(
            {
                "customer_id": ACCOUNT_ID_SCHEMA,
                "login_customer_id": ACCOUNT_ID_SCHEMA,
                "date_range_start": _DAY_SCHEMA,
                "date_range_end": _DAY_SCHEMA,
            },
            ["customer_id", "date_range_start", "date_range_end"],
        ),
        handler=reads.spend,
    ),
    _Tool(
        name="ads_search_terms",
        description=(
            "Search terms that triggered a campaign's ads for a date window, each with Google's status for it "
            "(added or excluded), clicks, impressions, spend and conversions, read live from Google. Read-only."
        ),
        input_schema=_schema(
            {
                "customer_id": ACCOUNT_ID_SCHEMA,
                "login_customer_id": ACCOUNT_ID_SCHEMA,
                "date_range_start": _DAY_SCHEMA,
                "date_range_end": _DAY_SCHEMA,
            },
            ["customer_id", "date_range_start", "date_range_end"],
        ),
        handler=reads.search_terms,
    ),
    _Tool(
        name="ads_sign_up_count",
        description=(
            "Conversions per campaign for a date window that Google records, read live from Google. These are "
            "Google's conversions, not the landing page's sign-ups. Also returns the landing page's own sign-up "
            "count as landing_page_sign_ups, read over HTTPS: all time unless landing_page_start_date is given. The "
            "two are never substituted for each other. Read-only."
        ),
        input_schema=_schema(
            {
                "customer_id": ACCOUNT_ID_SCHEMA,
                "login_customer_id": ACCOUNT_ID_SCHEMA,
                "date_range_start": _DAY_SCHEMA,
                "date_range_end": _DAY_SCHEMA,
                "landing_page_start_date": _DAY_SCHEMA,
            },
            ["customer_id", "date_range_start", "date_range_end"],
        ),
        handler=reads.sign_up_count,
    ),
    _Tool(
        name="ads_keyword_ideas",
        description=(
            "Keyword ideas from Google Keyword Planner, from seed keywords, a web address, or both, with monthly "
            "searches and competition. Read-only."
        ),
        input_schema=_schema(
            {
                "customer_id": ACCOUNT_ID_SCHEMA,
                "login_customer_id": ACCOUNT_ID_SCHEMA,
                "seed_keywords": {"type": "array", "items": {"type": "string", "minLength": 1}},
                "url": {"type": "string"},
                "geo_target_id": {"type": "string"},
                "language_id": {"type": "string"},
            },
            ["customer_id"],
        ),
        handler=reads.keyword_ideas,
    ),
    _Tool(
        name="ads_estimate",
        description=(
            "Forecast clicks, cost and conversions for a set of keywords over a period, from Google's forecast. "
            "Creates nothing. Read-only."
        ),
        input_schema=_schema(
            {
                "customer_id": ACCOUNT_ID_SCHEMA,
                "login_customer_id": ACCOUNT_ID_SCHEMA,
                "keywords": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string", "minLength": 1},
                            "match_type": _MATCH_TYPE,
                            "max_cpc": {"type": "number", "minimum": 0},
                        },
                        "required": ["text"],
                        "additionalProperties": False,
                    },
                },
                "daily_budget": {"type": "number", "minimum": 0},
                "geo_target_id": {"type": "string"},
                "language_id": {"type": "string"},
                "forecast_days": {"type": "integer", "minimum": 1},
            },
            ["customer_id", "keywords"],
        ),
        handler=reads.estimate,
    ),
    _Tool(
        name="ads_enable_campaign",
        description=(
            "Enable a paused Google Ads campaign with its paused ad groups and paused ads. Each is dry-run with Google "
            "first, then applied and read back. Needs the owner's yes in chat before calling. Pass owner_confirmed "
            "true only after that yes. With owner_confirmed false it only reads the whole campaign and returns what it "
            "would enable, and changes nothing."
        ),
        input_schema=_schema(
            {**_CAMPAIGN, "owner_confirmed": _OWNER_FLAG}, ["customer_id", "campaign_id", "owner_confirmed"]
        ),
        handler=changes.enable_campaign,
    ),
    _Tool(
        name="ads_pause_campaign",
        description=(
            "Pause a Google Ads campaign. Dry-run with Google first, then applied and read back. This does not "
            "need the owner's yes, so it takes no owner_confirmed flag."
        ),
        input_schema=_schema(_CAMPAIGN, ["customer_id", "campaign_id"]),
        handler=changes.pause_campaign,
    ),
    _Tool(
        name="ads_raise_total_budget",
        description=(
            "Raise a Google Ads Search campaign's total budget. The new total must be higher than the current one. "
            "It does NOT check whether the campaign uses a shared budget. A campaign total budget is not shared "
            "across campaigns. "
            "Dry-run with Google first, then applied and read back. Needs the owner's yes in chat before calling. "
            "Pass owner_confirmed true only after that yes. With owner_confirmed false it only reads the campaign's "
            "current total and returns the current and new totals, and changes nothing."
        ),
        input_schema=_schema(
            {**_CAMPAIGN, "total_budget": {"type": "number", "exclusiveMinimum": 0}, "owner_confirmed": _OWNER_FLAG},
            ["customer_id", "campaign_id", "total_budget", "owner_confirmed"],
        ),
        handler=changes.raise_total_budget,
    ),
    _Tool(
        name="ads_add_ads",
        description=(
            "Add a paused Responsive Search Ad to an ad group. Dry-run with Google first, then created and read back. "
            "Needs the owner's yes in chat before calling. Pass owner_confirmed true only after that yes. With "
            "owner_confirmed false it only reads the ad group and returns the ad it would add, and changes nothing."
        ),
        input_schema=_schema(
            {
                "customer_id": ACCOUNT_ID_SCHEMA,
                "login_customer_id": ACCOUNT_ID_SCHEMA,
                "ad_group_id": _ENTITY_ID_SCHEMA,
                "headlines": {"type": "array", "items": {"type": "string", "minLength": 1}},
                "descriptions": {"type": "array", "items": {"type": "string", "minLength": 1}},
                "final_url": {"type": "string", "minLength": 1},
                "path1": {"type": "string"},
                "path2": {"type": "string"},
                "owner_confirmed": _OWNER_FLAG,
            },
            ["customer_id", "ad_group_id", "headlines", "descriptions", "final_url", "owner_confirmed"],
        ),
        handler=changes.add_ads,
    ),
    _Tool(
        name="ads_add_keywords",
        description=(
            "Add keywords to an ad group, each with its match type. Dry-run with Google first, then added and read "
            "back. "
            "Needs the owner's yes in chat before calling. Pass owner_confirmed true only after that yes. With "
            "owner_confirmed false it only reads the ad group and returns the keywords it would add, and changes "
            "nothing."
        ),
        input_schema=_schema(
            {
                "customer_id": ACCOUNT_ID_SCHEMA,
                "login_customer_id": ACCOUNT_ID_SCHEMA,
                "ad_group_id": _ENTITY_ID_SCHEMA,
                "keywords": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {"text": {"type": "string", "minLength": 1}, "match_type": _MATCH_TYPE},
                        "required": ["text", "match_type"],
                        "additionalProperties": False,
                    },
                },
                "owner_confirmed": _OWNER_FLAG,
            },
            ["customer_id", "ad_group_id", "keywords", "owner_confirmed"],
        ),
        handler=changes.add_keywords,
    ),
    _Tool(
        name="ads_add_negative_keywords",
        description=(
            "Add negative keywords to a campaign, with one match type for all of them. Dry-run with Google first, "
            "then added and read back. Needs the owner's yes in chat before calling. Pass owner_confirmed true only "
            "after that yes. With owner_confirmed false it only reads the campaign and returns the negative keywords "
            "it would add, and changes nothing."
        ),
        input_schema=_schema(
            {
                **_CAMPAIGN,
                "keywords": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
                "match_type": _MATCH_TYPE,
                "owner_confirmed": _OWNER_FLAG,
            },
            ["customer_id", "campaign_id", "keywords", "owner_confirmed"],
        ),
        handler=changes.add_negative_keywords,
    ),
)
_BY_NAME = {tool.name: tool for tool in _TOOLS}


def list_tools() -> list[dict[str, Any]]:
    return [
        {"name": tool.name, "description": tool.description, "inputSchema": tool.input_schema}
        for tool in _TOOLS
    ]


def call_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    tool = _BY_NAME.get(name)
    if tool is None:
        raise UnknownToolError(name)
    startup.start()
    return tool.handler(arguments or {})
