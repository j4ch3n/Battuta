"""Each tool's example arguments validate against its input schema, and a campaign can be created and enabled through
call_tool with every call's arguments checked against the schema first, as the MCP host checks them.

call_tool itself does not check arguments against the schema, so these tests are what catch a schema that refuses
what the handler needs.
"""

import jsonschema
import pytest

from battuta_marketing import tools

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
LOGIN_ID = "987-654-3210"
CAMPAIGN_NAME = "Water purifier - UK"
WINDOW = {"date_range_start": "2026-12-01", "date_range_end": "2026-12-31"}
AD = {
    "headlines": ["Clean water", "Filter today", "Free delivery"],
    "descriptions": ["Certified filters for the whole home", "Order before 3pm"],
    "final_url": "https://example.com/filters",
    "path1": "water",
    "path2": "filters",
}
KEYWORDS = [{"text": "water filter", "match_type": "PHRASE"}, {"text": "uk water purifier", "match_type": "EXACT"}]
CAMPAIGN = {"customer_id": ADS_ID, "login_customer_id": LOGIN_ID, "campaign_id": 1}

# One full argument set per tool, with every optional field.
EXAMPLES = {
    "ads_campaign_status": {"customer_id": ADS_ID, "login_customer_id": LOGIN_ID},
    "ads_create_search_campaign": {
        "customer_id": ADS_ID,
        "login_customer_id": LOGIN_ID,
        "campaign_name": CAMPAIGN_NAME,
        "total_budget": 300,
        "start_date": "2027-01-10",
        "end_date": "2027-02-09",
        "max_cpc": 1.5,
        "location": ["2826"],
        "language_id": "1000",
        "owner_confirmed": False,
    },
    "ads_spend": {"customer_id": ADS_ID, "login_customer_id": LOGIN_ID, **WINDOW},
    "ads_search_terms": {"customer_id": ADS_ID, "login_customer_id": LOGIN_ID, **WINDOW},
    "ads_sign_up_count": {
        "customer_id": ADS_ID,
        "login_customer_id": LOGIN_ID,
        **WINDOW,
        "landing_page_start_date": "2026-12-01",
    },
    "ads_budget_check": CAMPAIGN,
    "ads_test_result": CAMPAIGN,
    "ads_keyword_ideas": {
        "customer_id": ADS_ID,
        "login_customer_id": LOGIN_ID,
        "seed_keywords": ["water filter"],
        "url": "https://example.com/filters",
        "geo_target_id": "2826",
        "language_id": "1000",
    },
    "ads_estimate": {
        "customer_id": ADS_ID,
        "login_customer_id": LOGIN_ID,
        "keywords": [{"text": "water filter", "match_type": "PHRASE", "max_cpc": 1.5}],
        "daily_budget": 5,
        "geo_target_id": "2826",
        "language_id": "1000",
        "forecast_days": 30,
    },
    "ads_enable_campaign": {**CAMPAIGN, "owner_confirmed": True},
    "ads_pause_campaign": CAMPAIGN,
    "ads_raise_total_budget": {**CAMPAIGN, "total_budget": 900, "owner_confirmed": True},
    "ads_add_ads": {
        "customer_id": ADS_ID,
        "login_customer_id": LOGIN_ID,
        "ad_group_id": "555",
        **AD,
        "owner_confirmed": True,
    },
    "ads_add_keywords": {
        "customer_id": ADS_ID,
        "login_customer_id": LOGIN_ID,
        "ad_group_id": "555",
        "keywords": KEYWORDS,
        "owner_confirmed": True,
    },
    "ads_add_negative_keywords": {
        **CAMPAIGN,
        "keywords": ["free", "cheap"],
        "match_type": "PHRASE",
        "owner_confirmed": True,
    },
}


def schema_of(name: str) -> dict:
    return next(tool["inputSchema"] for tool in tools.list_tools() if tool["name"] == name)


def call(name: str, arguments: dict) -> dict:
    """Checks the arguments against the tool's schema, as the host does, then calls the tool."""
    jsonschema.Draft202012Validator(schema_of(name)).validate(arguments)
    return tools.call_tool(name, arguments)


@pytest.fixture
def reachable_landing_pages(monkeypatch):
    """AdLoop checks landing pages over HTTP. No page is fetched in tests."""
    monkeypatch.setattr("adloop.ads.write._validate_urls", lambda urls: ({}, {}))


def test_there_is_one_example_for_each_exposed_tool():
    assert set(EXAMPLES) == {tool["name"] for tool in tools.list_tools()}


@pytest.mark.parametrize("name", sorted(EXAMPLES))
def test_example_arguments_validate_against_the_tool_schema(name):
    jsonschema.Draft202012Validator(schema_of(name)).validate(EXAMPLES[name])


def test_a_campaign_is_created_and_enabled_through_schema_checked_calls(fake_google, reachable_landing_pages):
    create_arguments = {
        "customer_id": ADS_ID,
        "campaign_name": CAMPAIGN_NAME,
        "total_budget": 300,
        "start_date": "2027-01-10",
        "end_date": "2027-02-09",
        "max_cpc": 1.5,
    }
    preview = call("ads_create_search_campaign", {**create_arguments, "owner_confirmed": False})
    applied = call("ads_create_search_campaign", {**create_arguments, "owner_confirmed": True})
    ad = call(
        "ads_add_ads",
        {"customer_id": ADS_ID, "ad_group_id": applied["ad_group_id"], **AD, "owner_confirmed": True},
    )
    keywords = call(
        "ads_add_keywords",
        {"customer_id": ADS_ID, "ad_group_id": applied["ad_group_id"], "keywords": KEYWORDS, "owner_confirmed": True},
    )
    enabled = call(
        "ads_enable_campaign",
        {"customer_id": ADS_ID, "campaign_id": applied["campaign_id"], "owner_confirmed": True},
    )

    assert [result["status"] for result in (preview, applied, ad, keywords, enabled)] == [
        "READY_TO_APPLY",
        "CREATED",
        "CHANGED",
        "CHANGED",
        "CHANGED",
    ]
    create_calls = ["search", "validate", "search", "apply", "search", "search", "search"]
    assert fake_google.calls[:9] == ["search", "validate"] + create_calls
    assert [call_name for call_name in fake_google.calls if call_name != "search"] == ["validate"] + ["validate", "apply"] * 5
    [campaign] = fake_google.campaigns
    assert campaign["status"] == "ENABLED"
    [ad_row] = [row for kind, row in fake_google.created if kind == "ad_group_ad"]
    assert ad_row.ad_group_ad.status.name == "ENABLED"
