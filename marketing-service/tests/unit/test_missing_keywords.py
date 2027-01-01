"""Each ad and keyword add reads its ad group first. A keyword add reports the requested keywords missing from the group and
drafts only those. An identical ad already in the group is reported in place. REMOVED ads and keywords count as absent.
A negative keyword add reads its campaign first, in every process, and drafts only the negative keywords the campaign
does not hold. Fake client only: no account, network or spend.
"""

import pytest
from fakes import campaign
from google.ads.googleads.v25.enums import types as enum_types
from google.ads.googleads.v25.services.types import google_ads_service as gas

from battuta_marketing import rows, tools
from battuta_marketing.accounts import config_for

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
CUSTOMER_ID = "1234567890"
AD_GROUP_ID = "555"
DESK_LAMP = {"text": "desk lamp", "match_type": "PHRASE"}
UK_DESK_LAMP = {"text": "uk desk lamp", "match_type": "EXACT"}
AD = {
    "headlines": ["Bright light", "Filter today", "Free delivery"],
    "descriptions": ["Certified filters for the whole home", "Order before 3pm"],
    "final_url": "https://example.com/filters",
    "path1": "lamp",
    "path2": "filters",
}


@pytest.fixture(autouse=True)
def reachable_landing_pages(monkeypatch):
    """AdLoop checks landing pages over HTTP. No page is fetched in tests."""
    monkeypatch.setattr("adloop.ads.write._validate_urls", lambda urls: ({}, {}))


@pytest.fixture
def account(fake_google):
    fake_google.campaigns = [campaign(1, "Desk lamp - UK", "ENABLED", total_micros=500_000_000)]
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
    tools.call_tool("ads_add_keywords", keywords_request([DESK_LAMP]))

    result = tools.call_tool("ads_add_keywords", keywords_request([DESK_LAMP, UK_DESK_LAMP]))

    assert result["status"] == "CHANGED"
    assert result["missing_keywords"] == [UK_DESK_LAMP]
    assert created_keyword_texts(account) == ["desk lamp", "uk desk lamp"]


def test_keyword_preview_reports_the_missing_keywords_and_writes_nothing(account):
    tools.call_tool("ads_add_keywords", keywords_request([DESK_LAMP]))
    calls_before = len(account.calls)

    result = tools.call_tool("ads_add_keywords", keywords_request([DESK_LAMP, UK_DESK_LAMP], owner_confirmed=False))

    assert result["status"] == "PREVIEW"
    assert result["missing_keywords"] == [UK_DESK_LAMP]
    assert [(row["text"], row["match_type"]) for row in result["content"]["keywords"]] == [("uk desk lamp", "EXACT")]
    assert "apply" not in account.calls[calls_before:]
    assert created_keyword_texts(account) == ["desk lamp"]


def test_keywords_already_in_the_group_are_reported_in_place_and_nothing_is_applied(account):
    tools.call_tool("ads_add_keywords", keywords_request([DESK_LAMP, UK_DESK_LAMP]))

    result = tools.call_tool("ads_add_keywords", keywords_request([DESK_LAMP, UK_DESK_LAMP]))

    assert result["status"] == "ALREADY_IN_PLACE"
    assert result["missing_keywords"] == []
    assert account.calls.count("apply") == 1
    assert created_keyword_texts(account) == ["desk lamp", "uk desk lamp"]


def test_a_removed_keyword_is_not_counted_as_present_so_it_is_reported_missing(account):
    tools.call_tool("ads_add_keywords", keywords_request([DESK_LAMP]))
    set_status(account, "ad_group_criterion", "REMOVED")

    result = tools.call_tool("ads_add_keywords", keywords_request([DESK_LAMP]))

    assert result["status"] == "CHANGED"
    assert result["missing_keywords"] == [DESK_LAMP]
    assert account.calls.count("apply") == 2


def test_an_identical_ad_already_in_the_group_is_reported_in_place_with_its_content_read(account):
    tools.call_tool("ads_add_ads", ad_request())

    result = tools.call_tool("ads_add_ads", ad_request())

    assert result["status"] == "ALREADY_IN_PLACE"
    [ad] = result["google_read"]
    assert ad["headlines"] == AD["headlines"]
    assert ad["descriptions"] == AD["descriptions"]
    assert ad["final_urls"] == [AD["final_url"]]
    assert (ad["path1"], ad["path2"]) == ("lamp", "filters")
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


NEGATIVE_FREE = {"text": "free", "match_type": "PHRASE"}
NEGATIVE_CHEAP = {"text": "cheap", "match_type": "PHRASE"}


def negatives_request(keywords: list[str]) -> dict:
    return {
        "customer_id": ADS_ID,
        "campaign_id": 1,
        "keywords": keywords,
        "match_type": "PHRASE",
        "owner_confirmed": True,
    }


def created_negative_texts(account) -> list[str]:
    return [row.campaign_criterion.keyword.text for kind, row in account.created if kind == "campaign_criterion"]


def test_a_repeat_in_a_fresh_process_adds_nothing_for_a_negative_keyword_google_already_holds(account, fresh_process):
    """A lost negative add reached Google. Its repeat in a fresh process reads the campaign first and finds the keyword,
    so nothing is drafted or applied again."""
    account.lose_response_after_apply = True
    first = tools.call_tool("ads_add_negative_keywords", negatives_request(["free"]))
    account.lose_response_after_apply = False
    assert first["status"] != "CHANGED"
    fresh_process()
    calls_before = len(account.calls)

    second = tools.call_tool("ads_add_negative_keywords", negatives_request(["free"]))

    assert account.calls[calls_before] == "search"
    assert "validate" not in account.calls[calls_before:]
    assert "apply" not in account.calls[calls_before:]
    assert second["status"] == "ALREADY_IN_PLACE"
    assert second["missing_keywords"] == []
    assert created_negative_texts(account) == ["free"]


def test_a_fresh_process_adds_only_the_negative_keywords_google_does_not_hold(account, fresh_process):
    tools.call_tool("ads_add_negative_keywords", negatives_request(["free"]))
    fresh_process()

    result = tools.call_tool("ads_add_negative_keywords", negatives_request(["free", "cheap"]))

    assert result["status"] == "CHANGED"
    assert result["missing_keywords"] == [NEGATIVE_CHEAP]
    assert created_negative_texts(account) == ["free", "cheap"]
    assert account.calls.count("apply") == 2


def negatives_preview(keywords: list[str]) -> dict:
    return {**negatives_request(keywords), "owner_confirmed": False}


def test_a_negative_keyword_preview_reports_the_missing_keywords_and_writes_nothing(account):
    result = tools.call_tool("ads_add_negative_keywords", negatives_preview(["free", "cheap"]))

    assert result["status"] == "PREVIEW"
    assert result["missing_keywords"] == [NEGATIVE_FREE, NEGATIVE_CHEAP]
    assert account.calls[0] == "search"
    assert set(account.calls) == {"search"}
    assert account.created == []


def test_a_negative_keyword_preview_reports_only_the_keywords_the_campaign_does_not_hold(account):
    tools.call_tool("ads_add_negative_keywords", negatives_request(["free"]))
    calls_before = len(account.calls)

    result = tools.call_tool("ads_add_negative_keywords", negatives_preview(["free", "cheap"]))

    assert result["status"] == "PREVIEW"
    assert result["missing_keywords"] == [NEGATIVE_CHEAP]
    assert "apply" not in account.calls[calls_before:]
    assert account.calls.count("apply") == 1
    assert created_negative_texts(account) == ["free"]


def test_a_negative_keyword_preview_with_every_keyword_held_previews_nothing_to_add(account):
    tools.call_tool("ads_add_negative_keywords", negatives_request(["free"]))

    result = tools.call_tool("ads_add_negative_keywords", negatives_preview(["free"]))

    assert result["status"] == "PREVIEW"
    assert result["content"] == {"keywords": []}
    assert result["missing_keywords"] == []
    assert account.calls.count("apply") == 1


def test_the_owner_yes_after_a_negative_keyword_preview_adds_what_the_preview_reported(account):
    preview = tools.call_tool("ads_add_negative_keywords", negatives_preview(["free", "cheap"]))
    calls_before = len(account.calls)

    result = tools.call_tool("ads_add_negative_keywords", negatives_request(["free", "cheap"]))

    assert preview["status"] == "PREVIEW"
    assert result["status"] == "CHANGED"
    assert result["missing_keywords"] == [NEGATIVE_FREE, NEGATIVE_CHEAP]
    assert [call for call in account.calls[calls_before:] if call != "search"] == ["validate", "apply"]
    assert created_negative_texts(account) == ["free", "cheap"]


def test_the_negatives_read_returns_only_the_campaigns_negative_keywords(fake_google):
    """Google returns every criterion of the campaign: location, language and device criteria, a negative location and
    one negative keyword. The read returns only the negative keyword."""
    location, language, device, negative_location, negative = (gas.GoogleAdsRow() for _ in range(5))
    location.campaign_criterion.resource_name = f"customers/{CUSTOMER_ID}/campaignCriteria/2826"
    location.campaign_criterion.location.geo_target_constant = "geoTargetConstants/2826"
    language.campaign_criterion.resource_name = f"customers/{CUSTOMER_ID}/campaignCriteria/1000"
    language.campaign_criterion.language.language_constant = "languageConstants/1000"
    device.campaign_criterion.resource_name = f"customers/{CUSTOMER_ID}/campaignCriteria/30001"
    device.campaign_criterion.device.type_ = enum_types.DeviceEnum.Device.MOBILE
    negative_location.campaign_criterion.resource_name = f"customers/{CUSTOMER_ID}/campaignCriteria/2276"
    negative_location.campaign_criterion.negative = True
    negative_location.campaign_criterion.location.geo_target_constant = "geoTargetConstants/2276"
    negative.campaign_criterion.resource_name = f"customers/{CUSTOMER_ID}/campaignCriteria/9001"
    negative.campaign_criterion.negative = True
    negative.campaign_criterion.keyword.text = "free"
    negative.campaign_criterion.keyword.match_type = enum_types.KeywordMatchTypeEnum.KeywordMatchType.PHRASE
    fake_google.rows = [location, language, device, negative_location, negative]

    found = rows.negatives(config_for(CUSTOMER_ID), CUSTOMER_ID, "1", None)

    assert [(row.text, row.match_type, row.negative) for row in found] == [("free", "PHRASE", True)]
