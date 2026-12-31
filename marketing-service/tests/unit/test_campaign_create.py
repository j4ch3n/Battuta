"""Creating a campaign: a total budget and an end date 3 to 90 days after the start.

Preview (ads_create_search_campaign) dry-runs and creates nothing. Apply (ads_apply_search_campaign) is the
live change: it needs the owner's yes, reads the result back, and reads by name after an unclear outcome.
"""

import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from adloop.ads.write import confirm_and_apply

from battuta_marketing import campaigns, tools
from battuta_marketing.accounts import config_for

ADS_ID = "123-456-7890"
CUSTOMER_ID = "1234567890"
START = "2027-01-10"
TOTAL_BUDGET = 300


def end_after(days: int) -> str:
    return (date.fromisoformat(START) + timedelta(days=days)).isoformat()


def arguments(**changes) -> dict:
    """A valid request, with each keyword replacing a field; a value of None removes the field."""
    values = {
        "customer_id": ADS_ID,
        "campaign_name": "Water purifier - UK",
        "total_budget": TOTAL_BUDGET,
        "start_date": START,
        "end_date": end_after(30),
    }
    values.update(changes)
    return {key: value for key, value in values.items() if value is not None}


def create(arguments_: dict) -> dict:
    return tools.call_tool("ads_create_search_campaign", arguments_)


def apply(arguments_: dict) -> dict:
    return tools.call_tool("ads_apply_search_campaign", arguments_)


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
    assert fake_google.calls == ["validate"]


def test_create_dry_runs_and_previews_but_creates_nothing(fake_google):
    result = create(arguments())

    assert result["status"] == "READY_TO_APPLY"
    assert result["preview"] == {
        "customer_id": CUSTOMER_ID,
        "campaign_name": "Water purifier - UK",
        "total_budget": TOTAL_BUDGET,
        "start_date": START,
        "end_date": end_after(30),
    }
    assert fake_google.calls == ["validate"]
    assert fake_google.campaigns == []


def test_dry_run_rejection_stops_before_any_change(fake_google):
    fake_google.reject_validation = RuntimeError("INVALID_ARGUMENT: the request was rejected")

    result = create(arguments())

    assert result["status"] == "DRY_RUN_FAILED"
    assert fake_google.calls == ["validate"]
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

    assert fake_google.calls == ["validate"]
    assert fake_google.campaigns == []


def test_apply_is_refused_for_a_plan_whose_dry_run_has_not_passed(fake_google):
    campaigns.register()
    plan = campaigns._draft(campaigns.parse_create_request(arguments()))

    with pytest.raises(ValueError):
        apply({"plan_id": plan.plan_id, "owner_confirmed": True})

    assert fake_google.calls == []
    assert fake_google.campaigns == []


def test_live_apply_is_refused_by_adloop_until_a_dry_run_has_passed(fake_google):
    campaigns.register()
    plan = campaigns._draft(campaigns.parse_create_request(arguments()))
    config = config_for(CUSTOMER_ID, safety=campaigns.live_safety())

    refused = confirm_and_apply(config, plan_id=plan.plan_id, dry_run=False)

    assert refused["status"] == "DRY_RUN_REQUIRED"
    assert fake_google.calls == []


def test_apply_creates_reads_back_and_writes_the_audit_log_after_the_dry_run(fake_google):
    plan_id = create(arguments())["plan_id"]

    result = apply({"plan_id": plan_id, "owner_confirmed": True})

    assert fake_google.calls == ["validate", "apply", "search"]
    assert result["status"] == "CREATED"
    assert result["matches_request"] is True
    [campaign] = fake_google.campaigns
    assert campaign["status"] == "PAUSED"
    assert campaign["total_amount_micros"] == TOTAL_BUDGET * 1_000_000
    assert campaign["start_date_time"] == f"{START} 00:00:00"
    assert campaign["end_date_time"] == f"{end_after(30)} 23:59:59"
    entries = [json.loads(line) for line in Path(campaigns.AUDIT_LOG_FILE).read_text().splitlines()]
    assert [entry["result"] for entry in entries] == ["dry_run_success", "success"]


def test_a_plan_is_applied_once(fake_google):
    plan_id = create(arguments())["plan_id"]
    apply({"plan_id": plan_id, "owner_confirmed": True})

    with pytest.raises(ValueError):
        apply({"plan_id": plan_id, "owner_confirmed": True})

    assert fake_google.calls == ["validate", "apply", "search"]
    assert len(fake_google.campaigns) == 1


def test_unclear_outcome_is_read_from_google_by_name_and_not_retried(fake_google):
    plan_id = create(arguments())["plan_id"]
    fake_google.lose_response_after_apply = True

    result = apply({"plan_id": plan_id, "owner_confirmed": True})

    assert result["status"] == "UNKNOWN_OUTCOME"
    assert fake_google.calls == ["validate", "apply", "search"]
    [campaign] = fake_google.campaigns
    assert [found["id"] for found in result["google_read"]["campaigns"]] == [campaign["id"]]
    assert fake_google.searches[-1][1].endswith("campaign.name = 'Water purifier - UK'")

    with pytest.raises(ValueError):
        apply({"plan_id": plan_id, "owner_confirmed": True})

    assert fake_google.calls == ["validate", "apply", "search"]
