"""Repeats of enable, pause and budget are decided by what Google holds, in the same process and in a fresh one.

Each case loses the response of its first live call, so the change reaches Google and the caller gets no answer. The
repeat then reads Google first. The same-process case keeps the first call's process state; the fresh-process case
restarts the modules first, so only Google's state is left to decide.
"""

import pytest
from fakes import campaign
from google.ads.googleads.v25.services.types import google_ads_service as gas

from battuta_marketing import tools

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
CUSTOMER = "1234567890"
CAMPAIGN_RESOURCE = f"customers/{CUSTOMER}/campaigns/1"
PROCESS = pytest.mark.parametrize("fresh", [False, True], ids=["same-process", "fresh-process"])


def add_ad_group(google, group_id: int, status: str) -> None:
    row = gas.GoogleAdsRow()
    row.ad_group.resource_name = f"customers/{CUSTOMER}/adGroups/{group_id}"
    row.ad_group.id = group_id
    row.ad_group.name = "Water filters"
    row.ad_group.status = status
    row.ad_group.campaign = CAMPAIGN_RESOURCE
    google.created.append(("ad_group", row))


def lose_the_response(account, name: str, arguments: dict) -> dict:
    """One live call whose apply reaches Google but whose response is lost, so the outcome is unclear."""
    account.lose_response_after_apply = True
    try:
        result = tools.call_tool(name, arguments)
    finally:
        account.lose_response_after_apply = False
    assert result["status"] != "CHANGED"
    return result


def yes_for(campaign_id: int = 1, **values) -> dict:
    return {"customer_id": ADS_ID, "campaign_id": campaign_id, "owner_confirmed": True, **values}


@pytest.fixture
def paused_campaign(fake_google):
    fake_google.campaigns = [campaign(1, "Water purifier - UK", "PAUSED", total_micros=500_000_000)]
    return fake_google


@pytest.fixture
def enabled_campaign(fake_google):
    fake_google.campaigns = [campaign(1, "Water purifier - UK", "ENABLED", total_micros=500_000_000)]
    return fake_google


@PROCESS
def test_repeat_enable_of_a_campaign_with_nothing_paused_left_reports_nothing_to_enable(
    fresh, fresh_process, paused_campaign
):
    """The lost enable of the campaign reached Google. Its repeat reads the campaign and finds nothing PAUSED left."""
    lose_the_response(paused_campaign, "ads_enable_campaign", yes_for())
    if fresh:
        fresh_process()
    calls_before = len(paused_campaign.calls)

    result = tools.call_tool("ads_enable_campaign", yes_for())

    assert result["status"] == "NOTHING_TO_ENABLE"
    assert paused_campaign.calls[calls_before:] == ["search"] * 3
    assert paused_campaign.calls.count("apply") == 1


@PROCESS
def test_repeat_enable_turns_on_only_the_ad_group_still_paused(fresh, fresh_process, paused_campaign):
    """The lost enable of the campaign reached Google, and its PAUSED ad group did not. The repeat enables only that."""
    add_ad_group(paused_campaign, 555, "PAUSED")
    lose_the_response(paused_campaign, "ads_enable_campaign", yes_for())
    if fresh:
        fresh_process()
    calls_before = len(paused_campaign.calls)

    result = tools.call_tool("ads_enable_campaign", yes_for())

    new_calls = paused_campaign.calls[calls_before:]
    assert new_calls[0] == "search"
    assert [call for call in new_calls if call != "search"] == ["validate", "apply"]
    assert result["status"] == "CHANGED"
    assert [done["step"]["entity_type"] for done in result["steps"]] == ["ad_group"]
    assert result["matches_request"] is True


@PROCESS
def test_repeat_raise_total_budget_without_the_owner_yes_reads_the_total_and_applies_nothing(
    fresh, fresh_process, enabled_campaign
):
    """The lost raise to 900 reached Google. Its repeat without the yes reads the total first and sees it is not higher."""
    lose_the_response(enabled_campaign, "ads_raise_total_budget", yes_for(total_budget=900))
    if fresh:
        fresh_process()
    calls_before = len(enabled_campaign.calls)

    with pytest.raises(ValueError, match="higher than the current total"):
        tools.call_tool(
            "ads_raise_total_budget",
            {"customer_id": ADS_ID, "campaign_id": 1, "total_budget": 900, "owner_confirmed": False},
        )

    assert enabled_campaign.calls[calls_before:] == ["search"]
    assert enabled_campaign.calls.count("apply") == 1


@PROCESS
def test_repeat_raise_total_budget_to_the_same_total_refuses_and_applies_once(
    fresh, fresh_process, enabled_campaign
):
    """The lost raise to 900 reached Google. Its repeat reads the total, sees it is not higher, and applies nothing."""
    lose_the_response(enabled_campaign, "ads_raise_total_budget", yes_for(total_budget=900))
    if fresh:
        fresh_process()
    calls_before = len(enabled_campaign.calls)

    with pytest.raises(ValueError, match="higher than the current total"):
        tools.call_tool("ads_raise_total_budget", yes_for(total_budget=900))

    assert enabled_campaign.calls[calls_before:] == ["search"]
    assert enabled_campaign.calls.count("apply") == 1
    assert enabled_campaign.campaigns[0]["total_amount_micros"] == 900_000_000


@PROCESS
def test_repeat_pause_applies_again_and_reads_the_status_back(fresh, fresh_process, enabled_campaign):
    """The lost pause reached Google. Its repeat does not stop early on memory: it dry-runs, applies and reads back."""
    lose_the_response(enabled_campaign, "ads_pause_campaign", {"customer_id": ADS_ID, "campaign_id": 1})
    if fresh:
        fresh_process()
    calls_before = len(enabled_campaign.calls)

    result = tools.call_tool("ads_pause_campaign", {"customer_id": ADS_ID, "campaign_id": 1})

    assert enabled_campaign.calls[calls_before:] == ["search", "validate", "apply", "search"]
    assert result["status"] == "CHANGED"
    assert result["matches_request"] is True
    assert result["read_back"]["status"] == "PAUSED"
