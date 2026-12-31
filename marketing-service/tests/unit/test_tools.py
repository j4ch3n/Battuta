"""The service exposes only its own tools, and each one reads Google Ads through AdLoop's query path."""

import asyncio

import pytest
from fakes import campaign_row

from battuta_marketing import tools

ADS_ID = "123-456-7890"


def adloop_tool_names() -> set[str]:
    from adloop.server import mcp

    return {tool.name for tool in asyncio.run(mcp.list_tools())}


def test_exposed_tools_do_not_include_adloop_tools():
    exposed = {tool["name"] for tool in tools.list_tools()}

    assert exposed
    assert exposed.isdisjoint(adloop_tool_names())


@pytest.mark.parametrize("name", ["run_gaql", "update_campaign", "get_campaign_performance"])
def test_adloop_tool_names_cannot_be_called(name, fake_google):
    with pytest.raises(tools.UnknownToolError):
        tools.call_tool(name, {"customer_id": ADS_ID})

    assert fake_google.searches == []


EXPECTED_TOOLS = {
    "ads_campaign_status",
    "ads_create_search_campaign",
    "ads_apply_search_campaign",
    "ads_spend",
    "ads_search_terms",
    "ads_sign_up_count",
    "ads_budget_check",
    "ads_test_result",
    "ads_keyword_ideas",
    "ads_estimate",
    "ads_enable_campaign",
    "ads_pause_campaign",
    "ads_raise_total_budget",
    "ads_add_ads",
    "ads_add_keywords",
    "ads_add_negative_keywords",
}


def test_exposed_tools_are_exactly_the_service_tools():
    assert {tool["name"] for tool in tools.list_tools()} == EXPECTED_TOOLS


def test_campaign_status_is_the_only_status_tool():
    assert [name for name in EXPECTED_TOOLS if "status" in name] == ["ads_campaign_status"]


def test_campaign_status_reads_live_campaigns_from_google(fake_google):
    fake_google.rows = [
        campaign_row(
            1,
            "Water purifier - UK",
            "ENABLED",
            start_date_time="2027-01-10 00:00:00",
            end_date_time="2027-02-09 23:59:59",
            total_amount_micros=300_000_000,
        ),
        campaign_row(2, "Old test", "PAUSED"),
    ]

    result = tools.call_tool("ads_campaign_status", {"customer_id": ADS_ID})

    assert result == {
        "customer_id": "1234567890",
        "campaigns": [
            {
                "id": 1,
                "name": "Water purifier - UK",
                "status": "ENABLED",
                "start_date": "2027-01-10",
                "end_date": "2027-02-09",
                "total_budget": 300.0,
            },
            {
                "id": 2,
                "name": "Old test",
                "status": "PAUSED",
                "start_date": "2027-01-10",
                "end_date": "2027-02-09",
                "total_budget": 0.0,
            },
        ],
    }
    assert [customer for customer, _ in fake_google.searches] == ["1234567890"]


def test_login_customer_id_reaches_the_adloop_client(fake_google):
    tools.call_tool("ads_campaign_status", {"customer_id": ADS_ID, "login_customer_id": "987-654-3210"})

    assert fake_google.configs[0].ads.login_customer_id == "9876543210"


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"customer_id": ""},
        {"customer_id": "12345"},
        {"customer_id": "abc-def-ghij"},
        {"customer_id": ADS_ID, "login_customer_id": "12"},
    ],
)
def test_invalid_account_ids_are_refused_before_google_is_called(arguments, fake_google):
    with pytest.raises(ValueError):
        tools.call_tool("ads_campaign_status", arguments)

    assert fake_google.searches == []


def test_google_failure_is_raised_not_reported_as_no_campaigns(fake_google):
    fake_google.error = RuntimeError("UNAVAILABLE")

    with pytest.raises(RuntimeError):
        tools.call_tool("ads_campaign_status", {"customer_id": ADS_ID})
