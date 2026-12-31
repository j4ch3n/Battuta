"""Each ad and keyword add reads its ad group first. A keyword add reports the requested keywords missing from the group and
drafts only those. An identical ad already in the group is reported in place. REMOVED ads and keywords count as absent.
Fake client only: no account, network or spend.
"""

import pytest
from fakes import campaign

from battuta_marketing import tools

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
CUSTOMER_ID = "1234567890"
AD_GROUP_ID = "555"
WATER_FILTER = {"text": "water filter", "match_type": "PHRASE"}
PURIFIER = {"text": "uk water purifier", "match_type": "EXACT"}
AD = {
    "headlines": ["Clean water", "Filter today", "Free delivery"],
    "descriptions": ["Certified filters for the whole home", "Order before 3pm"],
    "final_url": "https://example.com/filters",
    "path1": "water",
    "path2": "filters",
}


@pytest.fixture(autouse=True)
def reachable_landing_pages(monkeypatch):
    """AdLoop checks landing pages over HTTP. No page is fetched in tests."""
    monkeypatch.setattr("adloop.ads.write._validate_urls", lambda urls: ({}, {}))


@pytest.fixture
def account(fake_google):
    fake_google.campaigns = [campaign(1, "Water purifier - UK", "ENABLED", total_micros=500_000_000)]
    return fake_google


def keywords_request(keywords: list[dict], **changes) -> dict:
    return {
        "customer_id": ADS_ID,
        "ad_group_id": AD_GROUP_ID,
        "keywords": keywords,
        "owner_confirmed": True,
        **changes,
    }


def ad_request(**changes) -> dict:
    return {"customer_id": ADS_ID, "ad_group_id": AD_GROUP_ID, "owner_confirmed": True, **AD, **changes}


def created_keyword_texts(account) -> list[str]:
    return [row.ad_group_criterion.keyword.text for kind, row in account.created if kind == "ad_group_criterion"]


def set_status(account, field: str, status: str) -> None:
    """Marks every row of one created kind with a status, as Google would after a removal."""
    for kind, row in account.created:
        if kind == field:
            getattr(row, field).status = status


def test_keyword_add_reports_which_requested_keywords_are_missing_and_adds_only_those(account):
    tools.call_tool("ads_add_keywords", keywords_request([WATER_FILTER]))

    result = tools.call_tool("ads_add_keywords", keywords_request([WATER_FILTER, PURIFIER]))

    assert result["status"] == "CHANGED"
    assert result["missing_keywords"] == [PURIFIER]
    assert created_keyword_texts(account) == ["water filter", "uk water purifier"]


def test_keyword_preview_reports_the_missing_keywords_and_writes_nothing(account):
    tools.call_tool("ads_add_keywords", keywords_request([WATER_FILTER]))
    calls_before = len(account.calls)

    result = tools.call_tool("ads_add_keywords", keywords_request([WATER_FILTER, PURIFIER], owner_confirmed=False))

    assert result["status"] == "PREVIEW"
    assert result["missing_keywords"] == [PURIFIER]
    assert [(row["text"], row["match_type"]) for row in result["content"]["keywords"]] == [("uk water purifier", "EXACT")]
    assert "apply" not in account.calls[calls_before:]
    assert created_keyword_texts(account) == ["water filter"]


def test_keywords_already_in_the_group_are_reported_in_place_and_nothing_is_applied(account):
    tools.call_tool("ads_add_keywords", keywords_request([WATER_FILTER, PURIFIER]))

    result = tools.call_tool("ads_add_keywords", keywords_request([WATER_FILTER, PURIFIER]))

    assert result["status"] == "ALREADY_IN_PLACE"
    assert result["missing_keywords"] == []
    assert account.calls.count("apply") == 1
    assert created_keyword_texts(account) == ["water filter", "uk water purifier"]


def test_a_removed_keyword_is_not_counted_as_present_so_it_is_reported_missing(account):
    tools.call_tool("ads_add_keywords", keywords_request([WATER_FILTER]))
    set_status(account, "ad_group_criterion", "REMOVED")

    result = tools.call_tool("ads_add_keywords", keywords_request([WATER_FILTER]))

    assert result["status"] == "CHANGED"
    assert result["missing_keywords"] == [WATER_FILTER]
    assert account.calls.count("apply") == 2


def test_an_identical_ad_already_in_the_group_is_reported_in_place_with_its_content_read(account):
    tools.call_tool("ads_add_ads", ad_request())

    result = tools.call_tool("ads_add_ads", ad_request())

    assert result["status"] == "ALREADY_IN_PLACE"
    [ad] = result["google_read"]
    assert ad["headlines"] == AD["headlines"]
    assert ad["descriptions"] == AD["descriptions"]
    assert ad["final_urls"] == [AD["final_url"]]
    assert (ad["path1"], ad["path2"]) == ("water", "filters")
    assert account.calls.count("apply") == 1


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"headlines": ["Other headline", "Filter today", "Free delivery"]}, id="headline"),
        pytest.param({"final_url": "https://example.com/other"}, id="final-url"),
        pytest.param({"path1": "other"}, id="path1"),
    ],
)
def test_an_ad_that_differs_in_its_content_is_not_counted_as_present(changes, account):
    tools.call_tool("ads_add_ads", ad_request())

    result = tools.call_tool("ads_add_ads", ad_request(**changes))

    assert result["status"] == "CHANGED"
    assert account.calls.count("apply") == 2


def test_a_removed_ad_is_not_counted_as_present_so_the_same_ad_is_added_again(account):
    tools.call_tool("ads_add_ads", ad_request())
    set_status(account, "ad_group_ad", "REMOVED")

    result = tools.call_tool("ads_add_ads", ad_request())

    assert result["status"] == "CHANGED"
    assert account.calls.count("apply") == 2
