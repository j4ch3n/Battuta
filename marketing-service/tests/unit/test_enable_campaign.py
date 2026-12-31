"""Enable a campaign: the whole-campaign preview, the owner-yes sequence, and what it leaves alone.

The fake holds one campaign with its ad groups, ads, keywords and location and language criteria, as Google returns
them. Each test sets the statuses it needs, so the enable's reads, dry runs, applies and read backs run against
Google-shaped rows. The enable's own reads are the only Google calls without the yes; with the yes, each step is a dry
run, an apply and a read back.
"""

import pytest
from fakes import campaign
from google.ads.googleads.v25.services.types import google_ads_service as gas

from battuta_marketing import changes, tools

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
CUSTOMER = "1234567890"
CAMPAIGN_RESOURCE = f"customers/{CUSTOMER}/campaigns/1"
CAMPAIGN_NAME = "Water purifier - UK"


def request(**values) -> dict:
    return {"customer_id": ADS_ID, "campaign_id": 1, **values}


def yes() -> dict:
    return request(owner_confirmed=True)


def add_ad_group(google, group_id: int, status: str, name: str = "Water filters") -> None:
    row = gas.GoogleAdsRow()
    row.ad_group.resource_name = f"customers/{CUSTOMER}/adGroups/{group_id}"
    row.ad_group.id = group_id
    row.ad_group.name = name
    row.ad_group.status = status
    row.ad_group.campaign = CAMPAIGN_RESOURCE
    google.created.append(("ad_group", row))


def add_ad(google, group_id: int, ad_id: int, status: str) -> None:
    row = gas.GoogleAdsRow()
    row.ad_group_ad.resource_name = f"customers/{CUSTOMER}/adGroupAds/{group_id}~{ad_id}"
    row.ad_group_ad.ad_group = f"customers/{CUSTOMER}/adGroups/{group_id}"
    row.ad_group_ad.ad.id = ad_id
    row.ad_group_ad.status = status
    google.created.append(("ad_group_ad", row))


def add_keyword(google, group_id: int, criterion_id: int, text: str, status: str) -> None:
    row = gas.GoogleAdsRow()
    row.ad_group_criterion.resource_name = f"customers/{CUSTOMER}/adGroupCriteria/{group_id}~{criterion_id}"
    row.ad_group_criterion.ad_group = f"customers/{CUSTOMER}/adGroups/{group_id}"
    row.ad_group_criterion.keyword.text = text
    row.ad_group_criterion.keyword.match_type = "PHRASE"
    row.ad_group_criterion.status = status
    google.created.append(("ad_group_criterion", row))


def add_campaign_criterion(google, *, location: str | None = None, language: str | None = None) -> None:
    row = gas.GoogleAdsRow()
    row.campaign_criterion.resource_name = f"customers/{CUSTOMER}/campaignCriteria/{location or language}"
    row.campaign_criterion.campaign = CAMPAIGN_RESOURCE
    if location is not None:
        row.campaign_criterion.location.geo_target_constant = f"geoTargetConstants/{location}"
    if language is not None:
        row.campaign_criterion.language.language_constant = f"languageConstants/{language}"
    google.created.append(("campaign_criterion", row))


def statuses(read: dict) -> dict:
    return {
        "campaign": read["status"],
        "ad_groups": {group["ad_group_id"]: group["status"] for group in read["ad_groups"]},
        "ads": {ad["id"]: ad["status"] for group in read["ad_groups"] for ad in group["ads"]},
    }


@pytest.fixture
def account(fake_google):
    """A paused campaign with a location, a language and nothing else. Each test adds the ad groups and ads it needs."""
    fake_google.campaigns = [campaign(1, CAMPAIGN_NAME, "PAUSED", total_micros=500_000_000)]
    fake_google.campaigns[0].update(
        bidding_strategy_type="TARGET_SPEND", cpc_bid_ceiling_micros=1_500_000, location_option="PRESENCE"
    )
    add_campaign_criterion(fake_google, location="2826")
    add_campaign_criterion(fake_google, language="1000")
    return fake_google


@pytest.fixture
def drafted(monkeypatch):
    """Records each item the enable drafts, in order, as (entity type, entity id). The draft itself is unchanged."""
    order: list[tuple[str, str]] = []
    real_enable_entity = changes.enable_entity

    def spy(config, **kwargs):
        order.append((kwargs["entity_type"], kwargs["entity_id"]))
        return real_enable_entity(config, **kwargs)

    monkeypatch.setattr(changes, "enable_entity", spy)
    return order


def test_preview_reads_the_whole_campaign_as_google_holds_it(account):
    add_ad_group(account, 555, "PAUSED")
    add_ad(account, 555, 9001, "PAUSED")
    add_keyword(account, 555, 7001, "water filter", "ENABLED")

    result = tools.call_tool("ads_enable_campaign", request(owner_confirmed=False))

    assert result["status"] == "PREVIEW"
    before = result["google_before"]
    assert (before["campaign_id"], before["name"], before["status"]) == (1, CAMPAIGN_NAME, "PAUSED")
    assert before["total_budget_micros"] == 500_000_000
    assert before["bidding_strategy"] == "TARGET_SPEND"
    assert before["max_cpc_micros"] == 1_500_000
    assert before["location_option"] == "PRESENCE"
    assert before["location_ids"] == ["2826"]
    assert before["language_ids"] == ["1000"]
    [group] = before["ad_groups"]
    assert (group["ad_group_id"], group["status"]) == (555, "PAUSED")
    assert group["ads"] == [
        {"id": 9001, "resource_name": f"customers/{CUSTOMER}/adGroupAds/555~9001", "status": "PAUSED"}
    ]
    assert [(keyword["text"], keyword["status"]) for keyword in group["keywords"]] == [("water filter", "ENABLED")]


def test_preview_lists_exactly_what_the_enable_would_turn_on(account):
    add_ad_group(account, 555, "PAUSED", name="Filters")
    add_ad(account, 555, 9001, "PAUSED")
    add_ad(account, 555, 9002, "ENABLED")
    add_ad(account, 555, 9003, "REMOVED")
    add_ad_group(account, 556, "ENABLED", name="Enabled group")
    add_ad(account, 556, 9004, "PAUSED")
    add_ad_group(account, 557, "REMOVED", name="Removed group")
    add_ad(account, 557, 9005, "PAUSED")
    add_ad_group(account, 558, "PAUSED", name="Second paused group")

    result = tools.call_tool("ads_enable_campaign", request(owner_confirmed=False))

    assert result["content"] == [
        {"entity_type": "campaign", "entity_id": "1", "name": CAMPAIGN_NAME},
        {"entity_type": "ad_group", "entity_id": "555", "name": "Filters"},
        {"entity_type": "ad_group", "entity_id": "558", "name": "Second paused group"},
        {"entity_type": "ad", "entity_id": "555~9001", "ad_group_id": "555"},
        {"entity_type": "ad", "entity_id": "556~9004", "ad_group_id": "556"},
    ]


@pytest.mark.parametrize(
    "flag",
    [
        pytest.param({}, id="flag-missing"),
        pytest.param({"owner_confirmed": False}, id="flag-false"),
    ],
)
def test_without_the_owner_yes_the_enable_only_reads_and_writes_nothing(flag, account):
    add_ad_group(account, 555, "PAUSED")
    add_ad(account, 555, 9001, "PAUSED")

    result = tools.call_tool("ads_enable_campaign", request(**flag))

    assert result["status"] == "PREVIEW"
    assert set(account.calls) == {"search"}
    assert account.campaigns[0]["status"] == "PAUSED"


def test_the_yes_enables_the_campaign_then_its_ad_group_then_its_ads_in_order(account, drafted):
    add_ad_group(account, 555, "PAUSED")
    add_ad(account, 555, 9001, "PAUSED")
    add_ad(account, 555, 9002, "PAUSED")

    result = tools.call_tool("ads_enable_campaign", yes())

    assert result["status"] == "CHANGED"
    assert drafted == [("campaign", "1"), ("ad_group", "555"), ("ad", "555~9001"), ("ad", "555~9002")]
    assert account.calls[0] == "search"
    assert [call for call in account.calls if call in ("validate", "apply")] == ["validate", "apply"] * 4
    assert [step["step"]["entity_id"] for step in result["steps"]] == ["1", "555", "555~9001", "555~9002"]
    assert all(step["matches_request"] is True for step in result["steps"])
    assert result["matches_request"] is True
    assert statuses(result["read_back"]) == {
        "campaign": "ENABLED",
        "ad_groups": {555: "ENABLED"},
        "ads": {9001: "ENABLED", 9002: "ENABLED"},
    }


def test_already_enabled_and_removed_items_are_not_changed(account, drafted):
    add_ad_group(account, 555, "PAUSED")
    add_ad(account, 555, 9001, "PAUSED")
    add_ad(account, 555, 9005, "REMOVED")
    add_ad_group(account, 556, "ENABLED")
    add_ad(account, 556, 9002, "ENABLED")
    add_ad(account, 556, 9003, "PAUSED")
    add_ad_group(account, 557, "REMOVED")
    add_ad(account, 557, 9004, "PAUSED")

    result = tools.call_tool("ads_enable_campaign", yes())

    assert drafted == [("campaign", "1"), ("ad_group", "555"), ("ad", "555~9001"), ("ad", "556~9003")]
    assert statuses(result["read_back"]) == {
        "campaign": "ENABLED",
        "ad_groups": {555: "ENABLED", 556: "ENABLED", 557: "REMOVED"},
        "ads": {9001: "ENABLED", 9005: "REMOVED", 9002: "ENABLED", 9003: "ENABLED", 9004: "PAUSED"},
    }


def test_an_enabled_campaign_is_not_enabled_again_but_its_paused_ad_group_is(account, drafted):
    account.campaigns[0]["status"] = "ENABLED"
    add_ad_group(account, 555, "PAUSED")
    add_ad(account, 555, 9001, "PAUSED")

    result = tools.call_tool("ads_enable_campaign", yes())

    assert result["status"] == "CHANGED"
    assert drafted == [("ad_group", "555"), ("ad", "555~9001")]


def test_nothing_paused_means_nothing_is_applied(account):
    account.campaigns[0]["status"] = "ENABLED"
    add_ad_group(account, 555, "ENABLED")
    add_ad(account, 555, 9001, "ENABLED")

    result = tools.call_tool("ads_enable_campaign", yes())

    assert result["status"] == "NOTHING_TO_ENABLE"
    assert set(account.calls) == {"search"}
    assert result["read_back"]["status"] == "ENABLED"


@pytest.mark.parametrize("flag", [pytest.param({"owner_confirmed": True}, id="yes"), pytest.param({}, id="no-yes")])
def test_a_removed_campaign_is_refused_before_any_write(flag, account):
    account.campaigns[0]["status"] = "REMOVED"
    add_ad_group(account, 555, "PAUSED")

    with pytest.raises(ValueError):
        tools.call_tool("ads_enable_campaign", request(**flag))

    assert "validate" not in account.calls
    assert "apply" not in account.calls


def test_a_lost_apply_stops_the_sequence_and_a_repeat_reads_first_then_enables_the_rest(account):
    add_ad_group(account, 555, "PAUSED")
    add_ad(account, 555, 9001, "PAUSED")
    account.lose_response_after_apply = True
    try:
        first = tools.call_tool("ads_enable_campaign", yes())
    finally:
        account.lose_response_after_apply = False

    assert first["status"] != "CHANGED"
    assert account.calls.count("apply") == 1
    assert first["google_read"]["status"] == "ENABLED"
    assert first["google_read"]["ad_groups"][0]["status"] == "PAUSED"

    calls_before = len(account.calls)
    second = tools.call_tool("ads_enable_campaign", yes())

    assert account.calls[calls_before] == "search"
    assert second["status"] == "CHANGED"
    assert second["matches_request"] is True
    assert account.calls.count("apply") == 3


def test_a_read_after_an_apply_that_finds_nothing_is_unclear_and_stops(account, drafted, monkeypatch):
    add_ad_group(account, 555, "PAUSED")
    add_ad(account, 555, 9001, "PAUSED")
    real_read_ad_group = changes._read_ad_group
    monkeypatch.setattr(changes, "_read_ad_group", lambda *args: None)

    result = tools.call_tool("ads_enable_campaign", yes())

    assert result["status"] == "UNCLEAR"
    assert account.calls.count("apply") == 2
    assert result["google_read"] is not None

    monkeypatch.setattr(changes, "_read_ad_group", real_read_ad_group)
    repeat = tools.call_tool("ads_enable_campaign", yes())

    assert repeat["status"] == "CHANGED"
    assert drafted == [("campaign", "1"), ("ad_group", "555"), ("ad", "555~9001")]
