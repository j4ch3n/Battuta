"""The service's own tools. Each calls AdLoop's read, draft or live path; AdLoop's tool registry is never exposed."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from battuta_marketing import ads, budget, inputs, keywords, reads, rows, settings, startup, status
from battuta_marketing.accounts import config_for
from battuta_marketing.campaigns import create_search_campaign
from battuta_marketing.results import CampaignStatusReport


class UnknownToolError(LookupError):
    """The name is not one of this service's tools."""


def _campaign_status(request: inputs.CampaignStatusInput) -> CampaignStatusReport:
    config = config_for(request.customer_id, request.login_customer_id)
    return CampaignStatusReport(customer_id=request.customer_id, campaigns=rows.campaign_status(config, request.customer_id))


@dataclass(frozen=True)
class _Tool:
    name: str
    description: str
    request: type[BaseModel]
    handler: Callable[[Any], BaseModel]


_TOOLS = (
    _Tool(
        name="ads_campaign_status",
        description=(
            "List a Google Ads account's campaigns (id, name, status, start and end dates, total budget), "
            "read live from Google. Read-only."
        ),
        request=inputs.CampaignStatusInput,
        handler=_campaign_status,
    ),
    _Tool(
        name="ads_create_search_campaign",
        description=(
            "Preview or create a paused Google Ads Search campaign with a total budget and an end date 3 to 90 days "
            "after its start date. It bids Maximise clicks up to "
            "max_cpc, which is required. Location is a list of geo target IDs (default United Kingdom); language "
            "defaults to English. Each call looks up the name, validates the request and dry-runs it with Google. "
            "With owner_confirmed false it creates nothing and returns the preview for the owner. With owner_confirmed "
            "true it creates the campaign in the same call, paused, and reads it back from Google; pass true only "
            "after the owner's yes in chat for these exact parameters. A request without owner_confirmed, or without "
            "a total budget, start date, end date or max CPC, is refused. Keywords are not part of this tool: add them "
            "afterwards with ads_add_keywords. A campaign of that name that is not removed is already in the account: "
            "it is returned instead, with its settings not compared with the request, and nothing is created."
        ),
        request=inputs.CreateSearchCampaignInput,
        handler=create_search_campaign,
    ),
    _Tool(
        name="ads_spend",
        description=(
            "Spend and clicks per campaign for a date window; spend is in the account currency. Read live from "
            "Google. Read-only."
        ),
        request=inputs.SpendInput,
        handler=reads.spend,
    ),
    _Tool(
        name="ads_search_terms",
        description=(
            "Search terms that triggered a campaign's ads for a date window, each with Google's status for it "
            "(added or excluded), clicks, impressions, spend and conversions, read live from Google. Read-only."
        ),
        request=inputs.SearchTermsInput,
        handler=reads.search_terms,
    ),
    _Tool(
        name="ads_sign_up_count",
        description=(
            "Conversions per campaign for a date window that Google records, read live from Google. These are "
            "Google's conversions, not the landing page's sign-ups. Also returns the sign-up total of the project named "
            "by project as landing_page_sign_ups, counted in its landing page's database: all time unless "
            "landing_page_start_date is given. Without a project the total is UNREADABLE. The two are never "
            "substituted for each other. Read-only."
        ),
        request=inputs.SignUpCountInput,
        handler=reads.sign_up_count,
    ),
    _Tool(
        name="ads_budget_check",
        description=(
            "Check a campaign's spend against its total budget. Spend is Google's for the campaign from its start date "
            "to today, and the ratio is spend over the total budget. Verdict OK below 0.8, WARN from 0.8 to below 1.0, "
            "PAUSE at 1.0 or more. UNREADABLE, with no ratio, when the total budget is 0 or missing, the campaign is "
            "not in the account, or Google cannot be read. Also returns the campaign's status, such as PAUSED. Read "
            "live from Google. Read-only."
        ),
        request=inputs.BudgetCheckInput,
        handler=reads.budget_check,
    ),
    _Tool(
        name="ads_test_result",
        description=(
            "Judge a campaign's test. Clicks are Google's for the campaign from its start date to today; sign-ups are "
            "the sign-up total of the project named by project, from the same start date, never Google's conversions. "
            "The sign-up rate is sign-ups over clicks. Verdict NOT_ENOUGH_CLICKS below 100 clicks; otherwise CONTINUE at "
            "a rate of 0.05 or more, OWNER_DECIDES from 0.02 to below 0.05, STOP_OR_CHANGE below 0.02. UNREADABLE, with "
            "no verdict, when no project is named, the project's count or Google's clicks cannot be read. Read-only."
        ),
        request=inputs.AdTestResultInput,
        handler=reads.ad_test_result,
    ),
    _Tool(
        name="ads_keyword_ideas",
        description=(
            "Keyword ideas from Google Keyword Planner, from seed keywords, a web address, or both, with monthly "
            "searches and competition. Geo target defaults to United Kingdom ("
            f"{settings.DEFAULT_LOCATION[0]}) and language to English ({settings.DEFAULT_LANGUAGE_ID}) when omitted. "
            "Read-only."
        ),
        request=inputs.KeywordIdeasInput,
        handler=reads.keyword_ideas,
    ),
    _Tool(
        name="ads_estimate",
        description=(
            "Forecast clicks, cost and conversions for a set of keywords over a period, from Google's forecast. "
            "Geo target defaults to United Kingdom ("
            f"{settings.DEFAULT_LOCATION[0]}) and language to English ({settings.DEFAULT_LANGUAGE_ID}) when omitted. "
            "Creates nothing. Read-only."
        ),
        request=inputs.EstimateInput,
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
        request=inputs.EnableCampaignInput,
        handler=status.enable_campaign,
    ),
    _Tool(
        name="ads_pause_campaign",
        description=(
            "Pause a Google Ads campaign. Dry-run with Google first, then applied and read back. This does not "
            "need the owner's yes, so it takes no owner_confirmed flag."
        ),
        request=inputs.PauseCampaignInput,
        handler=status.pause_campaign,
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
        request=inputs.RaiseTotalBudgetInput,
        handler=budget.raise_total_budget,
    ),
    _Tool(
        name="ads_add_ads",
        description=(
            "Add a paused Responsive Search Ad to an ad group. Dry-run with Google first, then created and read back. "
            "Needs the owner's yes in chat before calling. Pass owner_confirmed true only after that yes. With "
            "owner_confirmed false it only reads the ad group and returns the ad it would add, and changes nothing."
        ),
        request=inputs.AddAdsInput,
        handler=ads.add_ads,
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
        request=inputs.AddKeywordsInput,
        handler=keywords.add_keywords,
    ),
    _Tool(
        name="ads_add_negative_keywords",
        description=(
            "Add negative keywords to a campaign, with one match type for all of them. Dry-run with Google first, "
            "then added and read back. Needs the owner's yes in chat before calling. Pass owner_confirmed true only "
            "after that yes. With owner_confirmed false it only reads the campaign and returns the negative keywords "
            "it would add, and changes nothing."
        ),
        request=inputs.AddNegativeKeywordsInput,
        handler=keywords.add_negative_keywords,
    ),
)
_BY_NAME = {tool.name: tool for tool in _TOOLS}


def list_tools() -> list[dict[str, Any]]:
    return [
        {"name": tool.name, "description": tool.description, "inputSchema": inputs.tool_schema(tool.request)}
        for tool in _TOOLS
    ]


def missing_account(name: str, arguments: dict[str, Any]) -> bool:
    """True when the tool needs a Google Ads account and the call gives no customer_id, or a blank one. An unknown tool
    is not this check's concern: call_tool refuses it."""
    tool = _BY_NAME.get(name)
    if tool is None or not issubclass(tool.request, inputs.AccountRequest):
        return False
    customer_id = arguments.get("customer_id")
    return customer_id is None or (isinstance(customer_id, str) and not customer_id.strip())


def call_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    tool = _BY_NAME.get(name)
    if tool is None:
        raise UnknownToolError(name)
    startup.start()
    # The contract is checked before any handler runs. The handler gets the validated model.
    request = tool.request.model_validate(arguments or {})
    # The only place a result becomes JSON. Fields a result does not set are left out (see results.py).
    return tool.handler(request).model_dump(mode="json", exclude_unset=True)
