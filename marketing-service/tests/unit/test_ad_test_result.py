"""ads_test_result: clicks from Google and sign-ups from the named project's landing page over the campaign's run. Google's
conversions are never the sign-up count, and an unreadable count gives an UNREADABLE verdict, not an exception."""

import datetime

import pytest
from fakes import campaign_row, make_app_database, write_settings_file

from battuta_marketing import env_file, reads, tools
from battuta_marketing.d1 import D1Error
from battuta_marketing.results import AdTestVerdict

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
CAMPAIGN_ID = 1
CAMPAIGN_START = "2027-01-10"
GOOGLE_CONVERSIONS = 999.0
PROJECT = "water-purifier"


@pytest.fixture(autouse=True)
def today(monkeypatch):
    """The campaign starts 2027-01-10 in the fake; the check's window runs from there to this day."""
    monkeypatch.setattr(reads, "_today", lambda: datetime.date(2027, 1, 20))


@pytest.fixture
def named_project(d1_database, tmp_path, commands):
    """The project water-purifier, linked to a landing slug, with the read-only key. Returns holds(count), which gives its
    landing page's database that many sign-ups."""
    write_settings_file(
        ["BATTUTA_CLOUDFLARE_ACCOUNT_ID=acct-test-0001", "BATTUTA_CLOUDFLARE_D1_READ_TOKEN=read-only-token-test"]
    )
    env_file.load()
    commands.link(PROJECT, "water-landing", "db-water")

    def holds(count: int) -> None:
        # Signed up after the campaign starts, so the check's window from its start date counts them.
        sign_ups = [(f"user{number}@x.test", "2027-01-15 10:00:00") for number in range(count)]
        d1_database.databases["db-water"] = make_app_database(tmp_path / "water.sqlite3", sign_ups)

    holds.d1 = d1_database
    return holds


def use_campaign(fake_google, clicks: int) -> None:
    fake_google.rows = [
        campaign_row(CAMPAIGN_ID, "Water purifier - UK", "ENABLED", clicks=clicks, conversions=GOOGLE_CONVERSIONS)
    ]


def check(project: str | None = PROJECT) -> dict:
    args = {"customer_id": ADS_ID, "campaign_id": CAMPAIGN_ID}
    if project is not None:
        args["project"] = project
    return tools.call_tool("ads_test_result", args)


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
    fake_google, named_project, clicks, sign_ups, verdict
):
    use_campaign(fake_google, clicks)
    named_project(sign_ups)

    result = check()

    assert result["verdict"] == verdict
    assert result["clicks"] == clicks
    assert result["rate"] == pytest.approx(sign_ups / clicks)
    assert result["landing_page_sign_ups"]["sign_ups"] == sign_ups
    assert result["read_error"] is None


def test_the_landing_page_count_covers_the_campaigns_run(fake_google, named_project):
    use_campaign(fake_google, clicks=100)
    named_project(3)

    check()

    [call] = named_project.d1.calls
    assert call["params"] == [CAMPAIGN_START]


def test_no_clicks_gives_a_verdict_without_a_rate(fake_google, named_project):
    use_campaign(fake_google, clicks=0)
    named_project(0)

    result = check()

    assert result["verdict"] == AdTestVerdict.NOT_ENOUGH_CLICKS
    assert result["rate"] is None


@pytest.mark.parametrize("clicks", [99, 100])
def test_no_project_named_is_unreadable_whatever_the_clicks(fake_google, named_project, clicks):
    use_campaign(fake_google, clicks)

    result = check(project=None)

    assert result["verdict"] == AdTestVerdict.UNREADABLE
    assert result["landing_page_sign_ups"]["status"] == "UNREADABLE"
    assert result["landing_page_sign_ups"]["sign_ups"] is None
    assert result["rate"] is None
    assert named_project.d1.calls == []


def test_an_unreadable_landing_page_count_is_unreadable(fake_google, named_project):
    use_campaign(fake_google, clicks=1000)
    named_project(1)
    named_project.d1.error = D1Error("HTTP 500")

    result = check()

    assert result["verdict"] == AdTestVerdict.UNREADABLE
    assert result["landing_page_sign_ups"]["status"] == "UNREADABLE"
    assert result["rate"] is None


def test_a_campaign_not_in_the_account_is_unreadable_and_the_landing_page_is_not_read(fake_google, named_project):
    fake_google.rows = []
    named_project(1)

    result = check()

    assert result["verdict"] == AdTestVerdict.UNREADABLE
    assert result["clicks"] is None
    assert result["landing_page_sign_ups"] is None
    assert named_project.d1.calls == []


def test_a_google_failure_is_unreadable_not_raised(fake_google, named_project):
    fake_google.error = RuntimeError("UNAVAILABLE")
    named_project(1)

    result = check()

    assert result["verdict"] == AdTestVerdict.UNREADABLE
    assert result["read_error"] == "RuntimeError"
    assert result["clicks"] is None
    assert named_project.d1.calls == []
