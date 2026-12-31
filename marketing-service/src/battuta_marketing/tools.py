"""The service's own tools. Each one calls AdLoop's query path; AdLoop's tool registry is never exposed."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from adloop.ads.gaql import execute_query

from battuta_marketing.accounts import ACCOUNT_ID_SCHEMA, account_id, config_for, login_customer_id
from battuta_marketing.campaigns import apply_search_campaign, create_search_campaign

# Google Ads is the only source of campaign state, so this reads it live and stores nothing.
CAMPAIGN_STATUS_QUERY = """
    SELECT campaign.id, campaign.name, campaign.status
    FROM campaign
    WHERE campaign.status != 'REMOVED'
"""


class UnknownToolError(LookupError):
    """The name is not one of this service's tools."""


def _campaign_status(arguments: dict[str, Any]) -> dict[str, Any]:
    customer_id = account_id(arguments.get("customer_id"), "customer_id")
    config = config_for(customer_id, login_customer_id(arguments))
    rows = execute_query(config, customer_id, CAMPAIGN_STATUS_QUERY)
    campaigns = [
        {"id": row["campaign.id"], "name": row["campaign.name"], "status": row["campaign.status"]}
        for row in rows
    ]
    return {"customer_id": customer_id, "campaigns": campaigns}


@dataclass(frozen=True)
class _Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], dict[str, Any]]


_TOOLS = (
    _Tool(
        name="ads_campaign_status",
        description="List a Google Ads account's campaigns (id, name, status), read live from Google. Read-only.",
        input_schema={
            "type": "object",
            "properties": {
                "customer_id": ACCOUNT_ID_SCHEMA,
                "login_customer_id": ACCOUNT_ID_SCHEMA,
            },
            "required": ["customer_id"],
            "additionalProperties": False,
        },
        handler=_campaign_status,
    ),
    _Tool(
        name="ads_create_search_campaign",
        description=(
            "Preview a paused Google Ads Search campaign with a total budget and an end date 3 to 90 days after "
            "its start date. Validates the request, dry-runs it with Google, and creates nothing. Returns a "
            "plan_id and the preview for the owner. A request without a total budget, start date or end date "
            "is refused."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "customer_id": ACCOUNT_ID_SCHEMA,
                "login_customer_id": ACCOUNT_ID_SCHEMA,
                "campaign_name": {"type": "string", "minLength": 1},
                "total_budget": {"type": "number", "exclusiveMinimum": 0},
                "start_date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
                "end_date": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
            },
            "required": ["customer_id", "campaign_name", "total_budget", "start_date", "end_date"],
            "additionalProperties": False,
        },
        handler=create_search_campaign,
    ),
    _Tool(
        name="ads_apply_search_campaign",
        description=(
            "Create the campaign previewed by ads_create_search_campaign, in Google Ads, paused. This is a live "
            "change that spends money: it needs the owner's yes in chat. Pass owner_confirmed true only after "
            "that yes. Refused unless the plan_id is pending and its dry run passed. The result is read back from Google."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "plan_id": {"type": "string", "minLength": 1},
                "owner_confirmed": {"type": "boolean"},
            },
            "required": ["plan_id", "owner_confirmed"],
            "additionalProperties": False,
        },
        handler=apply_search_campaign,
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
    return tool.handler(arguments or {})
