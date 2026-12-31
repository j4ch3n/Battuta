"""A change applied whose read-back fails returns APPLIED_NOT_READ_BACK. A change whose outcome is unknown and whose read
also fails returns UNCLEAR. Each carries the error, and neither is a bare exception. Fake client only: no account,
network or spend.
"""

import pytest
from fakes import campaign

from battuta_marketing import changes, tools

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
AD_GROUP_ID = "555"
LIVE_TOOLS = [
    "ads_enable_campaign",
    "ads_pause_campaign",
    "ads_raise_total_budget",
    "ads_add_ads",
    "ads_add_keywords",
    "ads_add_negative_keywords",
]
REQUESTS = {
    "ads_enable_campaign": {"campaign_id": 1},
    "ads_pause_campaign": {"campaign_id": 1},
    "ads_raise_total_budget": {"campaign_id": 1, "total_budget": 900},
    "ads_add_ads": {
        "ad_group_id": AD_GROUP_ID,
        "headlines": ["Clean water", "Filter today", "Free delivery"],
        "descriptions": ["Certified filters for the whole home", "Order before 3pm"],
        "final_url": "https://example.com/filters",
    },
    "ads_add_keywords": {
        "ad_group_id": AD_GROUP_ID,
        "keywords": [{"text": "water filter", "match_type": "PHRASE"}],
    },
    "ads_add_negative_keywords": {"campaign_id": 1, "keywords": ["free"], "match_type": "PHRASE"},
}
CREATE = {
    "customer_id": ADS_ID,
    "campaign_name": "Water purifier - UK",
    "total_budget": 300,
    "start_date": "2027-01-10",
    "end_date": "2027-02-09",
    "max_cpc": 1.5,
}


@pytest.fixture(autouse=True)
def reachable_landing_pages(monkeypatch):
    """AdLoop checks landing pages over HTTP. No page is fetched in tests."""
    monkeypatch.setattr("adloop.ads.write._validate_urls", lambda urls: ({}, {}))


@pytest.fixture(autouse=True)
def no_unclear_records():
    """The unclear-outcome record is kept in memory for enable, pause, budget and negative keywords. Each test starts
    without one, so an exact check of the record is about this test alone."""
    changes._UNCLEAR.clear()
    yield
    changes._UNCLEAR.clear()


@pytest.fixture
def account(fake_google):
    fake_google.campaigns = [campaign(1, "Water purifier - UK", "ENABLED", total_micros=500_000_000)]
    return fake_google


def request(name: str) -> dict:
    values = {"customer_id": ADS_ID, **REQUESTS[name]}
    if name == "ads_pause_campaign":
        return values
    return {**values, "owner_confirmed": True}


def start_status(name: str) -> str:
    return "PAUSED" if name == "ads_enable_campaign" else "ENABLED"


@pytest.mark.parametrize("name", LIVE_TOOLS)
def test_an_apply_that_completes_but_cannot_be_read_back_is_applied_not_read_back(name, account):
    account.campaigns[0]["status"] = start_status(name)
    account.fail_reads_after_write = True

    result = tools.call_tool(name, request(name))

    assert result["status"] == "APPLIED_NOT_READ_BACK"
    assert "applied" in result["message"] and "could not be read back" in result["message"]
    assert "UNAVAILABLE" in result["read_error"]
    assert account.calls.count("apply") == 1


@pytest.mark.parametrize("name", LIVE_TOOLS)
def test_a_lost_apply_whose_read_also_fails_is_unclear_with_the_read_error(name, account):
    account.campaigns[0]["status"] = start_status(name)
    account.lose_response_after_apply = True
    account.fail_reads_after_write = True

    result = tools.call_tool(name, request(name))

    assert result["status"] == "UNCLEAR"
    assert "outcome is unknown" in result["message"]
    assert "UNAVAILABLE" in result["read_error"]
    assert result["google_read"] is None
    assert account.calls.count("apply") == 1


def test_a_created_campaign_whose_read_back_fails_is_applied_not_read_back(account):
    preview = tools.call_tool("ads_create_search_campaign", CREATE)
    account.fail_reads_after_write = True

    result = tools.call_tool("ads_apply_search_campaign", {"plan_id": preview["plan_id"], "owner_confirmed": True})

    assert result["status"] == "APPLIED_NOT_READ_BACK"
    assert result["campaign_id"] and result["ad_group_id"]
    assert len(account.campaigns) == 2
    assert account.calls.count("apply") == 1


def test_a_lost_campaign_create_whose_read_also_fails_is_unclear(account):
    preview = tools.call_tool("ads_create_search_campaign", CREATE)
    account.lose_response_after_apply = True
    account.fail_reads_after_write = True

    result = tools.call_tool("ads_apply_search_campaign", {"plan_id": preview["plan_id"], "owner_confirmed": True})

    assert result["status"] == "UNCLEAR"
    assert "UNAVAILABLE" in result["read_error"]
    assert account.calls.count("apply") == 1


def test_a_lost_keyword_add_keeps_no_record_and_its_repeat_reads_google_first(account):
    """An ad or keyword add has no in-memory record. Its repeat reads the ad group first and finds the keyword."""
    account.lose_response_after_apply = True
    first = tools.call_tool("ads_add_keywords", {**request("ads_add_keywords")})
    account.lose_response_after_apply = False

    assert first["status"] != "CHANGED"
    assert changes._UNCLEAR == set()
    calls_before = len(account.calls)

    second = tools.call_tool("ads_add_keywords", request("ads_add_keywords"))

    assert account.calls[calls_before] == "search"
    assert second["status"] == "ALREADY_IN_PLACE"
    assert account.calls.count("apply") == 1
