"""The threshold arithmetic of the budget and test checks, at each boundary. Pure: no Google or landing page is read."""

import pytest

from battuta_marketing import checks
from battuta_marketing.results import AdTestVerdict, BudgetVerdict


@pytest.mark.parametrize(
    "spend, total_budget, verdict",
    [
        pytest.param(79.0, 100.0, BudgetVerdict.OK, id="0.79-ok"),
        pytest.param(80.0, 100.0, BudgetVerdict.WARN, id="0.8-warn"),
        pytest.param(99.0, 100.0, BudgetVerdict.WARN, id="0.99-warn"),
        pytest.param(100.0, 100.0, BudgetVerdict.PAUSE, id="1.0-pause"),
        pytest.param(150.0, 100.0, BudgetVerdict.PAUSE, id="over-budget-pause"),
        pytest.param(0.0, 100.0, BudgetVerdict.OK, id="nothing-spent-ok"),
        pytest.param(50.0, 0.0, BudgetVerdict.UNREADABLE, id="zero-total"),
        pytest.param(50.0, None, BudgetVerdict.UNREADABLE, id="missing-total"),
    ],
)
def test_budget_verdict_at_each_threshold(spend, total_budget, verdict):
    assert checks.budget_verdict(checks.budget_ratio(spend, total_budget)) == verdict


@pytest.mark.parametrize(
    "clicks, sign_ups, verdict",
    [
        pytest.param(99, 50, AdTestVerdict.NOT_ENOUGH_CLICKS, id="99-clicks"),
        pytest.param(0, 0, AdTestVerdict.NOT_ENOUGH_CLICKS, id="no-clicks"),
        pytest.param(100, 5, AdTestVerdict.CONTINUE, id="100-clicks-0.05"),
        pytest.param(100, 2, AdTestVerdict.OWNER_DECIDES, id="100-clicks-0.02"),
        pytest.param(100, 1, AdTestVerdict.STOP_OR_CHANGE, id="100-clicks-0.01"),
        pytest.param(1000, 19, AdTestVerdict.STOP_OR_CHANGE, id="0.019-stop"),
        pytest.param(1000, 20, AdTestVerdict.OWNER_DECIDES, id="0.02-owner"),
        pytest.param(1000, 49, AdTestVerdict.OWNER_DECIDES, id="0.049-owner"),
        pytest.param(1000, 50, AdTestVerdict.CONTINUE, id="0.05-continue"),
    ],
)
def test_test_verdict_at_each_threshold(clicks, sign_ups, verdict):
    assert checks.ad_test_verdict(clicks, sign_ups) == verdict


@pytest.mark.parametrize("clicks", [99, 100, 1000])
def test_no_sign_up_count_means_no_verdict_at_any_click_count(clicks):
    assert checks.ad_test_verdict(clicks, None) == AdTestVerdict.UNREADABLE


def test_sign_up_rate_is_none_without_clicks():
    assert checks.sign_up_rate(0, 0) is None
    assert checks.sign_up_rate(100, None) is None
