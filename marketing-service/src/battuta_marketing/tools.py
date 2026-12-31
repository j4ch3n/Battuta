"""The service's own tools. Each one calls AdLoop's query path; AdLoop's tool registry is never exposed."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from adloop.ads.gaql import execute_query
from adloop.config import AdLoopConfig, AdsConfig

# Google Ads customer IDs are ten digits, written with or without dashes.
_ACCOUNT_ID = re.compile(r"\d{3}-?\d{3}-?\d{4}")
_ACCOUNT_ID_SCHEMA = {"type": "string", "pattern": _ACCOUNT_ID.pattern}

# Google Ads is the only source of campaign state, so this reads it live and stores nothing.
CAMPAIGN_STATUS_QUERY = """
    SELECT campaign.id, campaign.name, campaign.status
    FROM campaign
    WHERE campaign.status != 'REMOVED'
"""


class UnknownToolError(LookupError):
    """The name is not one of this service's tools."""


def _account_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not _ACCOUNT_ID.fullmatch(value):
        raise ValueError(f"{field} must be a ten-digit Google Ads account ID")
    return value.replace("-", "")


def _campaign_status(arguments: dict[str, Any]) -> dict[str, Any]:
    customer_id = _account_id(arguments.get("customer_id"), "customer_id")
    login = arguments.get("login_customer_id")
    login_customer_id = "" if login is None else _account_id(login, "login_customer_id")
    config = AdLoopConfig(ads=AdsConfig(customer_id=customer_id, login_customer_id=login_customer_id))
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
                "customer_id": _ACCOUNT_ID_SCHEMA,
                "login_customer_id": _ACCOUNT_ID_SCHEMA,
            },
            "required": ["customer_id"],
            "additionalProperties": False,
        },
        handler=_campaign_status,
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
