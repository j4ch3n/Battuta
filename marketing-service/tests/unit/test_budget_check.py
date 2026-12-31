"""ads_budget_check: a campaign's spend over its run against its total budget, read through the campaign status and
spend reads. An unreadable figure gives an UNREADABLE verdict, not an exception."""

import datetime

import pytest
from fakes import campaign_row

from battuta_marketing import reads, tools
from battuta_marketing.results import BudgetVerdict

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
CAMPAIGN_ID = 1
TOTAL_MICROS = 100_000_000


@pytest.fixture(autouse=True)
def today(monkeypatch):
    """The campaign starts 2027-01-10 in the fake; the check's window runs from there to this day."""
    monkeypatch.setattr(reads, "_today", lambda: datetime.date(2027, 1, 20))


def check(campaign_id: int = CAMPAIGN_ID) -> dict:
    return tools.call_tool("ads_budget_check", {"customer_id": ADS_ID, "campaign_id": campaign_id})


@pytest.mark.parametrize(
    "spend_micros, verdict",
    [
        pytest.param(79_000_000, BudgetVerdict.OK, id="0.79"),
        pytest.param(80_000_000, BudgetVerdict.WARN, id="0.8"),
        pytest.param(99_000_000, BudgetVerdict.WARN, id="0.99"),
        pytest.param(100_000_000, BudgetVerdict.PAUSE, id="1.0"),
    ],
)
def test_verdict_at_each_threshold(fake_google, spend_micros, verdict):
    fake_google.rows = [
        campaign_row(
            CAMPAIGN_ID, "Water purifier - UK", "ENABLED", total_amount_micros=TOTAL_MICROS, cost_micros=spend_micros
        )
    ]

    result = check()

    assert result["verdict"] == verdict
    assert result["spend"] == spend_micros / 1_000_000
    assert result["total_budget"] == 100.0
    assert result["ratio"] == pytest.approx(spend_micros / TOTAL_MICROS)
    assert result["read_error"] is None


def test_only_this_campaigns_spend_counts(fake_google):
    fake_google.rows = [
        campaign_row(
            CAMPAIGN_ID, "Water purifier - UK", "ENABLED", total_amount_micros=TOTAL_MICROS, cost_micros=10_000_000
        ),
        campaign_row(2, "Old test", "PAUSED", total_amount_micros=TOTAL_MICROS, cost_micros=90_000_000),
    ]

    result = check()

    assert result["spend"] == 10.0
    assert result["verdict"] == BudgetVerdict.OK


def test_zero_total_is_unreadable_with_no_ratio(fake_google):
    fake_google.rows = [campaign_row(CAMPAIGN_ID, "Water purifier - UK", "ENABLED", cost_micros=50_000_000)]

    result = check()

    assert result["verdict"] == BudgetVerdict.UNREADABLE
    assert result["ratio"] is None
    assert result["spend"] == 50.0
    assert result["total_budget"] == 0.0


def test_a_campaign_not_in_the_account_is_unreadable(fake_google):
    fake_google.rows = []

    result = check()

    assert result["verdict"] == BudgetVerdict.UNREADABLE
    assert result["spend"] is None
    assert result["ratio"] is None


@pytest.mark.parametrize("status", ["ENABLED", "PAUSED"])
def test_the_campaigns_status_is_returned_with_the_verdict(fake_google, status):
    fake_google.rows = [
        campaign_row(CAMPAIGN_ID, "Water purifier - UK", status, total_amount_micros=TOTAL_MICROS, cost_micros=10_000_000)
    ]

    result = check()

    assert result["status"] == status
    assert result["verdict"] == BudgetVerdict.OK


def test_a_check_that_cannot_read_the_campaign_has_no_status(fake_google):
    fake_google.rows = []

    result = check()

    assert result["status"] is None


def test_a_google_failure_is_unreadable_not_raised(fake_google):
    fake_google.error = RuntimeError("UNAVAILABLE")

    result = check()

    assert result["verdict"] == BudgetVerdict.UNREADABLE
    assert result["read_error"] == "RuntimeError"
    assert result["spend"] is None


def test_the_check_only_reads(fake_google):
    fake_google.rows = [campaign_row(CAMPAIGN_ID, "Water purifier - UK", "ENABLED", total_amount_micros=TOTAL_MICROS)]

    check()

    assert set(fake_google.calls) == {"search"}
