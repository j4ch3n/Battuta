"""ads_test_result: clicks from Google and sign-ups from the landing page's own count over the campaign's run. Google's
conversions are never the sign-up count, and an unreadable count gives an UNREADABLE verdict, not an exception."""

import datetime
import json
import urllib.error

import pytest
from fakes import campaign_row

from battuta_marketing import reads, tools
from battuta_marketing.results import AdTestVerdict

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
CAMPAIGN_ID = 1
CAMPAIGN_START = "start_date=2027-01-10"
GOOGLE_CONVERSIONS = 999.0


@pytest.fixture(autouse=True)
def today(monkeypatch):
    """The campaign starts 2027-01-10 in the fake; the check's window runs from there to this day."""
    monkeypatch.setattr(reads, "_today", lambda: datetime.date(2027, 1, 20))


def use_campaign(fake_google, clicks: int) -> None:
    fake_google.rows = [
        campaign_row(CAMPAIGN_ID, "Water purifier - UK", "ENABLED", clicks=clicks, conversions=GOOGLE_CONVERSIONS)
    ]


def check() -> dict:
    return tools.call_tool("ads_test_result", {"customer_id": ADS_ID, "campaign_id": CAMPAIGN_ID})


@pytest.mark.parametrize(
    "clicks, sign_ups, verdict",
    [
        pytest.param(99, 50, AdTestVerdict.NOT_ENOUGH_CLICKS, id="99-clicks"),
        pytest.param(100, 5, AdTestVerdict.CONTINUE, id="100-clicks-0.05"),
        pytest.param(100, 2, AdTestVerdict.OWNER_DECIDES, id="100-clicks-0.02"),
        pytest.param(100, 1, AdTestVerdict.STOP_OR_CHANGE, id="100-clicks-0.01"),
        pytest.param(1000, 19, AdTestVerdict.STOP_OR_CHANGE, id="0.019"),
        pytest.param(1000, 20, AdTestVerdict.OWNER_DECIDES, id="0.02"),
        pytest.param(1000, 49, AdTestVerdict.OWNER_DECIDES, id="0.049"),
        pytest.param(1000, 50, AdTestVerdict.CONTINUE, id="0.05"),
    ],
)
def test_verdict_uses_the_landing_page_count_not_googles_conversions(
    fake_google, landing_address, landing_page, clicks, sign_ups, verdict
):
    use_campaign(fake_google, clicks)
    landing_page.body = json.dumps({"count": sign_ups}).encode()

    result = check()

    assert result["verdict"] == verdict
    assert result["clicks"] == clicks
    assert result["rate"] == pytest.approx(sign_ups / clicks)
    assert result["landing_page_sign_ups"]["sign_ups"] == sign_ups
    assert result["read_error"] is None


def test_the_landing_page_count_covers_the_campaigns_run(fake_google, landing_address, landing_page):
    use_campaign(fake_google, clicks=100)

    check()

    [request] = landing_page.requests
    assert CAMPAIGN_START in request.full_url


def test_no_clicks_gives_a_verdict_without_a_rate(fake_google, landing_address, landing_page):
    use_campaign(fake_google, clicks=0)
    landing_page.body = b'{"count": 0}'

    result = check()

    assert result["verdict"] == AdTestVerdict.NOT_ENOUGH_CLICKS
    assert result["rate"] is None


@pytest.mark.parametrize("clicks", [99, 100])
def test_an_unconfigured_landing_page_count_is_unreadable_whatever_the_clicks(
    fake_google, landing_page, clicks
):
    use_campaign(fake_google, clicks)

    result = check()

    assert result["verdict"] == AdTestVerdict.UNREADABLE
    assert result["landing_page_sign_ups"]["status"] == "NOT_CONFIGURED"
    assert result["landing_page_sign_ups"]["sign_ups"] is None
    assert result["rate"] is None
    assert landing_page.requests == []


def test_an_unreadable_landing_page_count_is_unreadable(fake_google, landing_address, landing_page):
    use_campaign(fake_google, clicks=1000)
    landing_page.error = urllib.error.HTTPError(landing_address, 500, "Server Error", {}, None)

    result = check()

    assert result["verdict"] == AdTestVerdict.UNREADABLE
    assert result["landing_page_sign_ups"]["status"] == "UNREADABLE"
    assert result["rate"] is None


def test_a_campaign_not_in_the_account_is_unreadable_and_the_landing_page_is_not_read(
    fake_google, landing_address, landing_page
):
    fake_google.rows = []

    result = check()

    assert result["verdict"] == AdTestVerdict.UNREADABLE
    assert result["clicks"] is None
    assert result["landing_page_sign_ups"] is None
    assert landing_page.requests == []


def test_a_google_failure_is_unreadable_not_raised(fake_google, landing_address, landing_page):
    fake_google.error = RuntimeError("UNAVAILABLE")

    result = check()

    assert result["verdict"] == AdTestVerdict.UNREADABLE
    assert result["read_error"] == "RuntimeError"
    assert result["clicks"] is None
    assert landing_page.requests == []
