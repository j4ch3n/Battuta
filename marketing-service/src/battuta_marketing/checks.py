"""The threshold arithmetic of the budget and test checks. Pure functions: no Google or landing page reads.

Ratios are exact. A number is read as its decimal text, so a value of 0.8 is 4/5 and a boundary is decided on the figure
the owner reads, not on a float rounding.
"""

from fractions import Fraction

from battuta_marketing.results import AdTestVerdict, BudgetVerdict

BUDGET_WARN_RATIO = Fraction(8, 10)
BUDGET_PAUSE_RATIO = Fraction(1)
TEST_MIN_CLICKS = 100
TEST_CONTINUE_RATE = Fraction(5, 100)
TEST_OWNER_RATE = Fraction(2, 100)


def _exact(value: int | float) -> Fraction:
    return Fraction(str(value))


def budget_ratio(spend: float, total_budget: float | None) -> Fraction | None:
    """Spend over the total budget. None when the total is missing or not above 0, since there is then no ratio."""
    if total_budget is None or total_budget <= 0:
        return None
    return _exact(spend) / _exact(total_budget)


def budget_verdict(ratio: Fraction | None) -> BudgetVerdict:
    if ratio is None:
        return BudgetVerdict.UNREADABLE
    if ratio >= BUDGET_PAUSE_RATIO:
        return BudgetVerdict.PAUSE
    if ratio >= BUDGET_WARN_RATIO:
        return BudgetVerdict.WARN
    return BudgetVerdict.OK


def sign_up_rate(clicks: int, sign_ups: int | None) -> Fraction | None:
    """Sign-ups per click. None when the sign-up count is missing or there are no clicks."""
    if sign_ups is None or clicks <= 0:
        return None
    return Fraction(sign_ups, clicks)


def ad_test_verdict(clicks: int, sign_ups: int | None) -> AdTestVerdict:
    """No verdict without the landing page's count. Below the minimum of clicks there is no rate to judge."""
    if sign_ups is None:
        return AdTestVerdict.UNREADABLE
    if clicks < TEST_MIN_CLICKS:
        return AdTestVerdict.NOT_ENOUGH_CLICKS
    rate = Fraction(sign_ups, clicks)
    if rate >= TEST_CONTINUE_RATE:
        return AdTestVerdict.CONTINUE
    if rate >= TEST_OWNER_RATE:
        return AdTestVerdict.OWNER_DECIDES
    return AdTestVerdict.STOP_OR_CHANGE
