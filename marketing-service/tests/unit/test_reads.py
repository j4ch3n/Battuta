"""Read tools: spend, sign-up count, keyword ideas and budget estimate. Each reads Google Ads and changes nothing."""

import pytest
from fakes import campaign_row

from battuta_marketing import tools

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
CUSTOMER_ID = "1234567890"
WINDOW = {"date_range_start": "2026-12-01", "date_range_end": "2026-12-31"}


def test_spend_adds_each_campaigns_daily_cost_for_the_window(fake_google):
    fake_google.rows = [
        campaign_row(1, "Water purifier - UK", "ENABLED", cost_micros=2_000_000),
        campaign_row(1, "Water purifier - UK", "ENABLED", cost_micros=2_500_000),
        campaign_row(2, "Old test", "PAUSED", cost_micros=0),
    ]

    result = tools.call_tool("ads_spend", {"customer_id": ADS_ID, **WINDOW})

    assert result == {
        "customer_id": CUSTOMER_ID,
        "campaigns": [
            {"id": 1, "name": "Water purifier - UK", "spend": 4.5},
            {"id": 2, "name": "Old test", "spend": 0},
        ],
        "total_spend": 4.5,
    }
    assert "BETWEEN '2026-12-01' AND '2026-12-31'" in fake_google.searches[-1][1]


def test_sign_up_count_adds_each_campaigns_conversions_for_the_window(fake_google):
    fake_google.rows = [
        campaign_row(1, "Water purifier - UK", "ENABLED", conversions=3.0),
        campaign_row(1, "Water purifier - UK", "ENABLED", conversions=2.0),
    ]

    result = tools.call_tool("ads_sign_up_count", {"customer_id": ADS_ID, **WINDOW})

    assert result["campaigns"] == [{"id": 1, "name": "Water purifier - UK", "conversions": 5.0}]
    assert result["total_conversions"] == 5.0


@pytest.mark.parametrize(
    "window",
    [
        pytest.param({"date_range_start": "2026-12-31", "date_range_end": "2026-12-01"}, id="end-before-start"),
        pytest.param({"date_range_start": "2026/12/01", "date_range_end": "2026-12-31"}, id="bad-start-format"),
        pytest.param({"date_range_end": "2026-12-31"}, id="no-start"),
    ],
)
@pytest.mark.parametrize("name", ["ads_spend", "ads_sign_up_count"])
def test_bad_window_is_refused_before_google_is_called(name, window, fake_google):
    with pytest.raises(ValueError):
        tools.call_tool(name, {"customer_id": ADS_ID, **window})

    assert fake_google.calls == []
    assert fake_google.configs == []


@pytest.fixture
def keyword_ideas_api(monkeypatch):
    """AdLoop reads keyword ideas from Google's REST endpoint rather than the client, so that one call is stubbed."""
    bodies = []

    def post(config, customer_id, body):
        bodies.append(body)
        return {
            "results": [
                {
                    "text": "water filter",
                    "keywordIdeaMetrics": {
                        "avgMonthlySearches": "1000",
                        "competition": "LOW",
                        "competitionIndex": "12",
                    },
                }
            ]
        }

    monkeypatch.setattr("adloop.ads.forecast._post_keyword_ideas_rest_page", post)
    return bodies


def test_keyword_ideas_returns_ideas_for_seed_keywords(keyword_ideas_api, fake_google):
    result = tools.call_tool("ads_keyword_ideas", {"customer_id": ADS_ID, "seed_keywords": ["water filter"]})

    assert result["keyword_ideas"][0]["keyword"] == "water filter"
    assert result["keyword_ideas"][0]["avg_monthly_searches"] == 1000
    assert len(keyword_ideas_api) == 1
    assert fake_google.calls == []


@pytest.mark.parametrize("extra", [{}, {"seed_keywords": []}], ids=["neither", "empty-seeds"])
def test_keyword_ideas_needs_seed_keywords_or_a_url(extra, keyword_ideas_api):
    with pytest.raises(ValueError):
        tools.call_tool("ads_keyword_ideas", {"customer_id": ADS_ID, **extra})

    assert keyword_ideas_api == []


def test_estimate_forecasts_clicks_and_cost_for_keywords(fake_google):
    fake_google.forecast = {
        "clicks": 40,
        "cost_micros": 60_000_000,
        "conversions": 2.0,
        "average_cpc_micros": 1_500_000,
    }

    result = tools.call_tool(
        "ads_estimate",
        {"customer_id": ADS_ID, "keywords": [{"text": "water filter", "match_type": "PHRASE"}], "daily_budget": 5},
    )

    assert result["estimated_clicks"] == 40
    assert result["estimated_cost"] == 60.0
    assert fake_google.calls == ["forecast"]


@pytest.mark.parametrize("keywords", [[], None], ids=["empty", "missing"])
def test_estimate_needs_a_keyword(keywords, fake_google):
    arguments = {"customer_id": ADS_ID} if keywords is None else {"customer_id": ADS_ID, "keywords": keywords}

    with pytest.raises(ValueError):
        tools.call_tool("ads_estimate", arguments)

    assert fake_google.calls == []
