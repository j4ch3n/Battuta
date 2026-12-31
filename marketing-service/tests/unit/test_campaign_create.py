"""Creating a campaign: a total budget, an end date 3 to 90 days after the start, Maximise clicks with a CPC limit,
a location (United Kingdom unless given), a language (English unless given) and an ad group.

Preview (ads_create_search_campaign) dry-runs and creates nothing. Apply (ads_apply_search_campaign) is the
live change: it needs the owner's yes, reads the result back, and reads by name after an unclear outcome.
"""

import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from adloop.ads.currency import to_micros
from adloop.ads.write import confirm_and_apply
from adloop.safety.preview import get_plan
from fakes import campaign

from battuta_marketing import campaigns, inputs, settings, tools
from battuta_marketing.accounts import config_for

ADS_ID = "123-456-7890"
CUSTOMER_ID = "1234567890"
CAMPAIGN_NAME = "Water purifier - UK"
START = "2027-01-10"
TOTAL_BUDGET = 300
MAX_CPC = 1.5
UNITED_KINGDOM = "2826"
ENGLISH = "1000"


def end_after(days: int) -> str:
    return (date.fromisoformat(START) + timedelta(days=days)).isoformat()


def arguments(**changes) -> dict:
    """A valid request, with each keyword replacing a field; a value of None removes the field."""
    values = {
        "customer_id": ADS_ID,
        "campaign_name": CAMPAIGN_NAME,
        "total_budget": TOTAL_BUDGET,
        "start_date": START,
        "end_date": end_after(30),
        "max_cpc": MAX_CPC,
    }
    values.update(changes)
    return {key: value for key, value in values.items() if value is not None}


def create(arguments_: dict) -> dict:
    return tools.call_tool("ads_create_search_campaign", arguments_)


def apply(arguments_: dict) -> dict:
    return tools.call_tool("ads_apply_search_campaign", arguments_)


def create_and_apply(**changes) -> dict:
    plan_id = create(arguments(**changes))["plan_id"]
    return apply({"plan_id": plan_id, "owner_confirmed": True})


def campaign_resource(campaign_id: int) -> str:
    return f"customers/{CUSTOMER_ID}/campaigns/{campaign_id}"


def created(fake_google, field: str) -> list:
    return [row for kind, row in fake_google.created if kind == field]


def criterion_ids(fake_google, kind: str) -> list[str]:
    """The geo target or language IDs of the campaign criteria Google holds, in the order they were created."""
    criteria = [row.campaign_criterion for row in created(fake_google, "campaign_criterion")]
    if kind == "location":
        return [c.location.geo_target_constant.rsplit("/", 1)[-1] for c in criteria if c.location.geo_target_constant]
    return [c.language.language_constant.rsplit("/", 1)[-1] for c in criteria if c.language.language_constant]


@pytest.mark.parametrize(
    "request_arguments",
    [
        pytest.param(arguments(total_budget=None), id="no-total-budget"),
        pytest.param(arguments(end_date=None), id="no-end-date"),
        pytest.param(arguments(start_date=None), id="no-start-date"),
        pytest.param(arguments(total_budget=0), id="zero-total-budget"),
        pytest.param(arguments(total_budget=-5), id="negative-total-budget"),
        pytest.param(arguments(end_date=end_after(2)), id="end-two-days-after-start"),
        pytest.param(arguments(end_date=end_after(91)), id="end-91-days-after-start"),
        pytest.param(arguments(end_date=end_after(-1)), id="end-before-start"),
        pytest.param(arguments(end_date="2027-02-31"), id="impossible-end-date"),
        pytest.param(arguments(max_cpc=None), id="no-max-cpc"),
        pytest.param(arguments(max_cpc=0), id="zero-max-cpc"),
        pytest.param(arguments(max_cpc=-1), id="negative-max-cpc"),
        pytest.param(arguments(max_cpc="1.5"), id="max-cpc-not-a-number"),
        pytest.param(arguments(max_cpc=True), id="max-cpc-boolean"),
        pytest.param({**arguments(), "location": []}, id="explicitly-empty-location"),
        pytest.param({**arguments(), "location": ""}, id="empty-string-location"),
        pytest.param({**arguments(), "location": None}, id="null-location"),
        pytest.param({**arguments(), "location": UNITED_KINGDOM}, id="location-not-a-list"),
        pytest.param({**arguments(), "location": ["United Kingdom"]}, id="location-not-an-id"),
        pytest.param({**arguments(), "language_id": ""}, id="empty-language"),
        pytest.param({**arguments(), "language_id": None}, id="null-language"),
        pytest.param({**arguments(), "bidding_strategy": "MANUAL_CPC"}, id="bidding-strategy-not-a-field"),
        pytest.param(arguments(daily_budget=20), id="unknown-field-not-dropped"),
    ],
)
def test_request_that_breaks_a_rule_is_refused_before_google_is_called(request_arguments, fake_google):
    with pytest.raises(ValueError):
        create(request_arguments)

    assert fake_google.calls == []
    assert fake_google.configs == []


@pytest.mark.parametrize("days", [3, 90], ids=["three-days", "ninety-days"])
def test_end_date_at_either_edge_of_the_window_is_previewed(days, fake_google):
    result = create(arguments(end_date=end_after(days)))

    assert result["status"] == "READY_TO_APPLY"
    assert fake_google.calls == ["search", "validate"]


def test_create_previews_the_whole_campaign_and_creates_nothing(fake_google):
    result = create(arguments())

    assert result["status"] == "READY_TO_APPLY"
    assert result["preview"] == {
        "customer_id": CUSTOMER_ID,
        "campaign_name": CAMPAIGN_NAME,
        "campaign_type": "SEARCH",
        "total_budget": TOTAL_BUDGET,
        "start_date": START,
        "end_date": end_after(30),
        "bidding": {"strategy": "TARGET_SPEND", "max_cpc": MAX_CPC},
        "locations": [{"geo_target_id": UNITED_KINGDOM, "name": "United Kingdom"}],
        "location_option": "PRESENCE",
        "language": {"language_id": ENGLISH, "name": "English"},
        "ad_group_name": CAMPAIGN_NAME,
    }
    assert fake_google.calls == ["search", "validate"]
    assert fake_google.campaigns == []
    assert fake_google.created == []


def test_explicit_locations_and_language_are_previewed(fake_google):
    result = create(arguments(location=["2826", 2840], language_id="1001"))

    assert [location["geo_target_id"] for location in result["preview"]["locations"]] == ["2826", "2840"]
    assert result["preview"]["language"]["language_id"] == "1001"


def test_dry_run_rejection_stops_before_any_change(fake_google):
    fake_google.reject_validation = RuntimeError("INVALID_ARGUMENT: the request was rejected")

    result = create(arguments())

    assert result["status"] == "DRY_RUN_FAILED"
    assert fake_google.calls == ["search", "validate"]
    assert fake_google.campaigns == []


@pytest.mark.parametrize(
    "refused",
    [
        pytest.param(lambda plan: {"plan_id": plan}, id="owner-confirmation-missing"),
        pytest.param(lambda plan: {"plan_id": plan, "owner_confirmed": False}, id="owner-did-not-confirm"),
        pytest.param(lambda plan: {"plan_id": plan, "owner_confirmed": "true"}, id="confirmation-not-a-boolean"),
        pytest.param(lambda plan: {"plan_id": "0badplan", "owner_confirmed": True}, id="unknown-plan-id"),
        pytest.param(
            lambda plan: {"plan_id": plan, "owner_confirmed": True, "total_budget": 900},
            id="unknown-field-not-dropped",
        ),
    ],
)
def test_apply_is_refused_without_the_owner_yes_or_a_pending_plan(refused, fake_google):
    plan_id = create(arguments())["plan_id"]

    with pytest.raises(ValueError):
        apply(refused(plan_id))

    assert fake_google.calls == ["search", "validate"]
    assert fake_google.campaigns == []


def test_apply_is_refused_for_a_plan_whose_dry_run_has_not_passed(fake_google):
    campaigns.register()
    plan = campaigns._draft(inputs.CreateSearchCampaignInput.model_validate(arguments()))

    with pytest.raises(ValueError):
        apply({"plan_id": plan.plan_id, "owner_confirmed": True})

    assert fake_google.calls == []
    assert fake_google.campaigns == []


def test_live_apply_is_refused_by_adloop_until_a_dry_run_has_passed(fake_google):
    campaigns.register()
    plan = campaigns._draft(inputs.CreateSearchCampaignInput.model_validate(arguments()))
    config = config_for(CUSTOMER_ID, safety=campaigns.live_safety())

    refused = confirm_and_apply(config, plan_id=plan.plan_id, dry_run=False)

    assert refused["status"] == "DRY_RUN_REQUIRED"
    assert fake_google.calls == []


def test_apply_creates_reads_back_and_writes_the_audit_log_after_the_dry_run(fake_google):
    plan_id = create(arguments())["plan_id"]

    result = apply({"plan_id": plan_id, "owner_confirmed": True})

    assert fake_google.calls == ["search", "validate", "search", "apply", "search", "search", "search"]
    assert result["status"] == "CREATED"
    assert result["matches_request"] is True
    [campaign] = fake_google.campaigns
    assert campaign["status"] == "PAUSED"
    assert campaign["total_amount_micros"] == TOTAL_BUDGET * 1_000_000
    assert campaign["start_date_time"] == f"{START} 00:00:00"
    assert campaign["end_date_time"] == f"{end_after(30)} 23:59:59"
    entries = [json.loads(line) for line in Path(settings.load().audit_log_file).read_text().splitlines()]
    assert [entry["result"] for entry in entries] == ["dry_run_success", "success"]


def test_apply_sets_maximise_clicks_with_the_cpc_limit_on_the_campaign(fake_google):
    create_and_apply()

    [campaign] = fake_google.campaigns
    assert campaign["bidding_strategy_type"] == "TARGET_SPEND"
    assert campaign["cpc_bid_ceiling_micros"] == to_micros(MAX_CPC)


def test_location_defaults_to_the_united_kingdom_targeting_people_present(fake_google):
    create_and_apply()

    [campaign] = fake_google.campaigns
    assert campaign["location_option"] == "PRESENCE"
    assert criterion_ids(fake_google, "location") == [UNITED_KINGDOM]


def test_explicit_locations_and_language_are_created(fake_google):
    create_and_apply(location=["2826", 2840], language_id="1001")

    assert criterion_ids(fake_google, "location") == ["2826", "2840"]
    assert criterion_ids(fake_google, "language") == ["1001"]


def test_language_is_english_by_default(fake_google):
    create_and_apply()

    assert criterion_ids(fake_google, "language") == [ENGLISH]


def test_apply_creates_the_ad_group_in_the_same_atomic_mutate_and_returns_its_id(fake_google):
    result = create_and_apply()

    [campaign] = fake_google.campaigns
    [ad_group] = created(fake_google, "ad_group")
    assert fake_google.calls[:4] == ["search", "validate", "search", "apply"]
    assert result["ad_group_id"] == ad_group.ad_group.id
    assert ad_group.ad_group.campaign == campaign_resource(campaign["id"])
    assert ad_group.ad_group.name == CAMPAIGN_NAME
    assert ad_group.ad_group.type_.name == "SEARCH_STANDARD"


def test_read_back_reports_what_google_holds_for_each_setting(fake_google):
    result = create_and_apply()

    [campaign] = fake_google.campaigns
    assert result["read_back"] == {
        "campaign_id": campaign["id"],
        "name": CAMPAIGN_NAME,
        "status": "PAUSED",
        "start_date": START,
        "end_date": end_after(30),
        "total_budget_micros": TOTAL_BUDGET * 1_000_000,
        "bidding_strategy": "TARGET_SPEND",
        "max_cpc_micros": to_micros(MAX_CPC),
        "location_option": "PRESENCE",
        "location_ids": [UNITED_KINGDOM],
        "language_ids": [ENGLISH],
        "ad_groups": [{"ad_group_id": result["ad_group_id"], "name": CAMPAIGN_NAME, "status": "ENABLED"}],
    }
    assert result["matches_request"] is True


def test_a_plan_is_applied_once(fake_google):
    plan_id = create(arguments())["plan_id"]
    apply({"plan_id": plan_id, "owner_confirmed": True})

    with pytest.raises(ValueError):
        apply({"plan_id": plan_id, "owner_confirmed": True})

    assert fake_google.calls == ["search", "validate", "search", "apply", "search", "search", "search"]
    assert len(fake_google.campaigns) == 1


def test_unclear_outcome_is_read_from_google_by_name_and_not_retried(fake_google):
    plan_id = create(arguments())["plan_id"]
    fake_google.lose_response_after_apply = True

    result = apply({"plan_id": plan_id, "owner_confirmed": True})

    assert result["status"] == "UNKNOWN_OUTCOME"
    assert fake_google.calls == ["search", "validate", "search", "apply", "search"]
    [campaign] = fake_google.campaigns
    assert [found["id"] for found in result["google_read"]["campaigns"]] == [campaign["id"]]
    assert fake_google.searches[-1][1].endswith("campaign.name = 'Water purifier - UK'")

    with pytest.raises(ValueError):
        apply({"plan_id": plan_id, "owner_confirmed": True})

    assert fake_google.calls == ["search", "validate", "search", "apply", "search"]


@pytest.mark.parametrize("status", ["ENABLED", "PAUSED"])
def test_a_preview_returns_the_existing_campaign_of_the_same_name_and_creates_nothing(status, fake_google):
    fake_google.campaigns = [campaign(7, CAMPAIGN_NAME, status)]

    result = create(arguments())

    assert result["status"] == "ALREADY_IN_PLACE"
    assert result["google_read"] == {"campaigns": [{"id": 7, "name": CAMPAIGN_NAME, "status": status}]}
    assert "plan_id" not in result
    assert "matches_request" not in result
    assert fake_google.calls == ["search"]
    assert fake_google.campaigns == [campaign(7, CAMPAIGN_NAME, status)]


def test_a_preview_after_a_lost_create_returns_the_campaign_it_made_and_creates_nothing(fake_google):
    plan_id = create(arguments())["plan_id"]
    fake_google.lose_response_after_apply = True
    apply({"plan_id": plan_id, "owner_confirmed": True})
    [lost] = fake_google.campaigns
    calls_before = len(fake_google.calls)

    result = create(arguments())

    assert result["status"] == "ALREADY_IN_PLACE"
    assert result["google_read"] == {"campaigns": [{"id": lost["id"], "name": CAMPAIGN_NAME, "status": "PAUSED"}]}
    assert "plan_id" not in result
    assert fake_google.calls[calls_before:] == ["search"]
    assert fake_google.campaigns == [lost]


def test_a_removed_campaign_of_the_same_name_does_not_block_the_create(fake_google):
    fake_google.campaigns = [campaign(7, CAMPAIGN_NAME, "REMOVED")]

    result = create_and_apply()

    assert result["status"] == "CREATED"
    assert [found["status"] for found in fake_google.campaigns] == ["REMOVED", "PAUSED"]


def test_a_campaign_of_the_same_name_that_appears_after_the_preview_is_returned_and_not_created(fake_google):
    plan_id = create(arguments())["plan_id"]
    fake_google.campaigns = [campaign(7, CAMPAIGN_NAME, "ENABLED")]
    calls_before = len(fake_google.calls)

    result = apply({"plan_id": plan_id, "owner_confirmed": True})

    assert result["status"] == "ALREADY_IN_PLACE"
    assert result["google_read"] == {"campaigns": [{"id": 7, "name": CAMPAIGN_NAME, "status": "ENABLED"}]}
    assert "matches_request" not in result
    assert fake_google.calls[calls_before:] == ["search"]
    assert get_plan(plan_id) is None


@pytest.mark.parametrize("step", ["preview", "apply"])
def test_a_name_lookup_that_fails_raises_before_anything_is_created(step, fake_google):
    plan_id = create(arguments())["plan_id"] if step == "apply" else None
    calls_before = len(fake_google.calls)
    fake_google.error = RuntimeError("UNAVAILABLE: Google did not answer the search")

    with pytest.raises(RuntimeError):
        if step == "preview":
            create(arguments())
        else:
            apply({"plan_id": plan_id, "owner_confirmed": True})

    assert fake_google.calls[calls_before:] == ["search"]
    assert fake_google.campaigns == []
