"""Ads and keywords added to the ad group that campaign create returned.

The chain: preview and owner-confirmed apply of a Search campaign, then the ad_group_id from the apply result, then
ads_add_ads and ads_add_keywords with that ad_group_id. Each add reads Google before it drafts and shows the content it
drafted. Without the owner's yes it previews and writes nothing; only the yes applies. Fake client only: no account,
network or spend.
"""

import pytest
from fakes import campaign

from battuta_marketing import ads, keywords, tools

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
CUSTOMER_ID = "1234567890"
HEADLINES = ["Clean water", "Filter today", "Free delivery"]
OTHER_HEADLINES = ["Water filters", "Same day", "Trusted brand"]
DESCRIPTIONS = ["Certified filters for the whole home", "Order before 3pm"]
FINAL_URL = "https://example.com/filters"
PATH1 = "water"
PATH2 = "filters"
KEYWORDS = [{"text": "water filter", "match_type": "PHRASE"}, {"text": "uk water purifier", "match_type": "EXACT"}]
MORE_KEYWORDS = [{"text": "rain water filter", "match_type": "BROAD"}]


@pytest.fixture(autouse=True)
def reachable_landing_pages(monkeypatch):
    """AdLoop checks landing pages over HTTP. No page is fetched in tests."""
    monkeypatch.setattr("adloop.ads.write._validate_urls", lambda urls: ({}, {}))


@pytest.fixture
def account(fake_google):
    fake_google.campaigns = [campaign(1, "Water purifier - UK", "ENABLED", total_micros=500_000_000)]
    return fake_google


def create_campaign(account) -> int:
    """Campaign create: a preview, then the owner-confirmed apply. Returns the ad_group_id the apply result gives."""
    preview = tools.call_tool(
        "ads_create_search_campaign",
        {
            "customer_id": ADS_ID,
            "campaign_name": "Water filters - UK",
            "total_budget": 300,
            "start_date": "2027-01-10",
            "end_date": "2027-02-09",
            "max_cpc": 1.5,
        },
    )
    assert preview["status"] == "READY_TO_APPLY"
    applied = tools.call_tool("ads_apply_search_campaign", {"plan_id": preview["plan_id"], "owner_confirmed": True})
    assert applied["status"] == "CREATED"
    return applied["ad_group_id"]


def ads_request(ad_group_id, **changes) -> dict:
    values = {
        "customer_id": ADS_ID,
        "ad_group_id": ad_group_id,
        "headlines": HEADLINES,
        "descriptions": DESCRIPTIONS,
        "final_url": FINAL_URL,
        "path1": PATH1,
        "path2": PATH2,
        "owner_confirmed": True,
    }
    return {**values, **changes}


def keywords_request(ad_group_id, keywords=KEYWORDS, **changes) -> dict:
    return {
        "customer_id": ADS_ID,
        "ad_group_id": ad_group_id,
        "keywords": keywords,
        "owner_confirmed": True,
        **changes,
    }


def created(account, field: str) -> list:
    return [row for kind, row in account.created if kind == field]


def texts(items: list) -> list[str]:
    """Headline and description entries as text, whether AdLoop returned them as strings or as pinned dicts."""
    return [item["text"] if isinstance(item, dict) else item for item in items]


def test_ad_and_keywords_land_in_the_ad_group_that_campaign_create_returned(account):
    ad_group_id = create_campaign(account)

    ads = tools.call_tool("ads_add_ads", ads_request(ad_group_id))
    keywords = tools.call_tool("ads_add_keywords", keywords_request(ad_group_id))

    assert ads["status"] == "CHANGED"
    assert keywords["status"] == "CHANGED"
    group = f"customers/{CUSTOMER_ID}/adGroups/{ad_group_id}"
    assert [row.ad_group.id for row in created(account, "ad_group")] == [ad_group_id]
    assert [row.ad_group_ad.ad_group for row in created(account, "ad_group_ad")] == [group]
    assert [row.ad_group_criterion.ad_group for row in created(account, "ad_group_criterion")] == [group, group]


def test_ad_preview_shows_its_own_headlines_descriptions_url_and_paths(account):
    ad_group_id = create_campaign(account)

    result = tools.call_tool("ads_add_ads", ads_request(ad_group_id))

    content = result["content"]
    assert texts(content["headlines"]) == HEADLINES
    assert texts(content["descriptions"]) == DESCRIPTIONS
    assert content["final_url"] == FINAL_URL
    assert content["path1"] == PATH1
    assert content["path2"] == PATH2


def test_keyword_preview_shows_its_own_text_and_match_type(account):
    ad_group_id = create_campaign(account)

    result = tools.call_tool("ads_add_keywords", keywords_request(ad_group_id))

    assert sorted((row["text"], row["match_type"]) for row in result["content"]["keywords"]) == [
        ("uk water purifier", "EXACT"),
        ("water filter", "PHRASE"),
    ]


@pytest.mark.parametrize(
    "name, request_for, module, draft_name",
    [
        pytest.param("ads_add_ads", ads_request, ads, "draft_responsive_search_ad", id="ads"),
        pytest.param("ads_add_keywords", keywords_request, keywords, "draft_keywords", id="keywords"),
    ],
)
def test_each_add_reads_google_before_it_drafts(name, request_for, module, draft_name, account, monkeypatch):
    """The draft is recorded in the same ordered call trace as the Google calls, so the read must come before it."""
    ad_group_id = create_campaign(account)
    real_draft = getattr(module, draft_name)

    def spy_draft(*args, **kwargs):
        account.calls.append("draft")
        return real_draft(*args, **kwargs)

    monkeypatch.setattr(module, draft_name, spy_draft)
    calls_before = len(account.calls)

    result = tools.call_tool(name, request_for(ad_group_id))

    new_calls = account.calls[calls_before:]
    assert new_calls.index("search") < new_calls.index("draft") < new_calls.index("validate")
    assert result["google_before"] is not None


def test_keyword_add_reads_back_what_google_held_before_it(account):
    ad_group_id = create_campaign(account)
    first = tools.call_tool("ads_add_keywords", keywords_request(ad_group_id))
    assert first["status"] == "CHANGED"

    second = tools.call_tool("ads_add_keywords", keywords_request(ad_group_id, keywords=MORE_KEYWORDS))

    assert second["status"] == "CHANGED"
    assert sorted((row["text"], row["match_type"]) for row in second["google_before"]) == [
        ("uk water purifier", "EXACT"),
        ("water filter", "PHRASE"),
    ]


def test_ad_add_reads_back_the_ads_google_held_before_it(account):
    ad_group_id = create_campaign(account)
    first = tools.call_tool("ads_add_ads", ads_request(ad_group_id))
    assert first["status"] == "CHANGED"

    # Different headlines: an identical ad already in the group is reported in place, not added again.
    second = tools.call_tool("ads_add_ads", ads_request(ad_group_id, headlines=OTHER_HEADLINES))

    assert second["status"] == "CHANGED"
    assert [ad["resource_name"] for ad in second["google_before"]] == [first["result"]["resource_name"]]


@pytest.mark.parametrize(
    "name, request_for",
    [
        pytest.param("ads_add_ads", ads_request, id="ads"),
        pytest.param("ads_add_keywords", keywords_request, id="keywords"),
    ],
)
@pytest.mark.parametrize(
    "refusal",
    [
        pytest.param({"owner_confirmed": "true"}, id="flag-string"),
        pytest.param({"owner_confirmed": None}, id="flag-null"),
    ],
)
def test_each_add_is_refused_for_a_flag_that_is_not_true_or_false_after_create(name, request_for, refusal, account):
    ad_group_id = create_campaign(account)
    calls_before = len(account.calls)
    created_before = len(account.created)
    request = {key: value for key, value in request_for(ad_group_id).items() if key != "owner_confirmed"}

    with pytest.raises(ValueError):
        tools.call_tool(name, {**request, **refusal})

    assert account.calls[calls_before:] == []
    assert len(account.created) == created_before


def test_preview_of_ad_and_keywords_shows_their_content_and_writes_nothing(account):
    ad_group_id = create_campaign(account)
    calls_before = len(account.calls)

    ads = tools.call_tool("ads_add_ads", {**ads_request(ad_group_id), "owner_confirmed": False})
    keywords = tools.call_tool("ads_add_keywords", {**keywords_request(ad_group_id), "owner_confirmed": False})

    assert ads["status"] == keywords["status"] == "PREVIEW"
    assert texts(ads["content"]["headlines"]) == HEADLINES
    assert texts(ads["content"]["descriptions"]) == DESCRIPTIONS
    assert ads["content"]["final_url"] == FINAL_URL
    assert ads["content"]["path1"] == PATH1
    assert ads["content"]["path2"] == PATH2
    assert sorted((row["text"], row["match_type"]) for row in keywords["content"]["keywords"]) == [
        ("uk water purifier", "EXACT"),
        ("water filter", "PHRASE"),
    ]
    new_calls = account.calls[calls_before:]
    assert "validate" not in new_calls
    assert "apply" not in new_calls
    assert created(account, "ad_group_ad") == []
    assert created(account, "ad_group_criterion") == []


def test_yes_after_preview_applies_each_add_into_the_group_create_returned(account):
    ad_group_id = create_campaign(account)
    tools.call_tool("ads_add_ads", {**ads_request(ad_group_id), "owner_confirmed": False})
    tools.call_tool("ads_add_keywords", {**keywords_request(ad_group_id), "owner_confirmed": False})
    assert account.calls.count("apply") == 1  # the campaign create only: the previews applied nothing
    calls_before = len(account.calls)

    ads = tools.call_tool("ads_add_ads", ads_request(ad_group_id))
    keywords = tools.call_tool("ads_add_keywords", keywords_request(ad_group_id))

    assert ads["status"] == keywords["status"] == "CHANGED"
    group = f"customers/{CUSTOMER_ID}/adGroups/{ad_group_id}"
    assert [row.ad_group_ad.ad_group for row in created(account, "ad_group_ad")] == [group]
    assert [row.ad_group_criterion.ad_group for row in created(account, "ad_group_criterion")] == [group, group]
    assert account.calls[calls_before:].count("apply") == 2
