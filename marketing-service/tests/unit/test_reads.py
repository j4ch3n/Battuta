"""Read tools: spend, sign-up count, keyword ideas and budget estimate. Each reads Google Ads and changes nothing."""

import pytest
from fakes import campaign_row, make_app_database, search_term_row, write_settings_file

from battuta_marketing import env_file, tools
from battuta_marketing.d1 import D1Error

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
CUSTOMER_ID = "1234567890"
WINDOW = {"date_range_start": "2026-12-01", "date_range_end": "2026-12-31"}
PROJECT = "water-purifier"


@pytest.fixture
def named_project(d1_database, tmp_path, commands):
    """The project water-purifier, linked to a landing slug whose app database holds two sign-ups, with the read-only key."""
    write_settings_file(
        ["BATTUTA_CLOUDFLARE_ACCOUNT_ID=acct-test-0001", "BATTUTA_CLOUDFLARE_D1_READ_TOKEN=read-only-token-test"]
    )
    env_file.load()
    commands.link(PROJECT, "water-landing", "db-water")
    d1_database.databases["db-water"] = make_app_database(tmp_path / "water.sqlite3", ["ann@x.test", "bob@x.test"])
    return d1_database


def test_spend_adds_each_campaigns_daily_cost_for_the_window(fake_google):
    fake_google.rows = [
        campaign_row(1, "Water purifier - UK", "ENABLED", cost_micros=2_000_000, clicks=3),
        campaign_row(1, "Water purifier - UK", "ENABLED", cost_micros=2_500_000, clicks=4),
        campaign_row(2, "Old test", "PAUSED", cost_micros=0, clicks=0),
    ]

    result = tools.call_tool("ads_spend", {"customer_id": ADS_ID, **WINDOW})

    assert result == {
        "customer_id": CUSTOMER_ID,
        "campaigns": [
            {"id": 1, "name": "Water purifier - UK", "spend": 4.5, "clicks": 7},
            {"id": 2, "name": "Old test", "spend": 0, "clicks": 0},
        ],
        "total_spend": 4.5,
        "total_clicks": 7,
    }
    assert fake_google.calls == ["search"]
    assert "BETWEEN '2026-12-01' AND '2026-12-31'" in fake_google.searches[-1][1]


def test_search_terms_adds_each_terms_daily_rows_and_lists_the_costliest_first(fake_google):
    fake_google.rows = [
        search_term_row("cheap water", status="EXCLUDED", clicks=0, impressions=4),
        search_term_row("water filter", clicks=2, impressions=10, cost_micros=1_000_000, conversions=1.0),
        search_term_row("water filter", clicks=3, impressions=20, cost_micros=2_000_000),
    ]

    result = tools.call_tool("ads_search_terms", {"customer_id": ADS_ID, **WINDOW})

    assert result == {
        "customer_id": CUSTOMER_ID,
        "search_terms": [
            {
                "search_term": "water filter",
                "status": "ADDED",
                "campaign_id": 1,
                "campaign_name": "Water purifier - UK",
                "ad_group_id": 555,
                "ad_group_name": "Water filters",
                "clicks": 5,
                "impressions": 30,
                "spend": 3.0,
                "google_recorded_conversions": 1.0,
            },
            {
                "search_term": "cheap water",
                "status": "EXCLUDED",
                "campaign_id": 1,
                "campaign_name": "Water purifier - UK",
                "ad_group_id": 555,
                "ad_group_name": "Water filters",
                "clicks": 0,
                "impressions": 4,
                "spend": 0.0,
                "google_recorded_conversions": 0.0,
            },
        ],
    }
    assert fake_google.calls == ["search"]
    query = fake_google.searches[-1][1]
    assert "FROM search_term_view" in query
    assert "BETWEEN '2026-12-01' AND '2026-12-31'" in query


def test_sign_up_count_adds_each_campaigns_conversions_for_the_window(fake_google):
    fake_google.rows = [
        campaign_row(1, "Water purifier - UK", "ENABLED", conversions=3.0),
        campaign_row(1, "Water purifier - UK", "ENABLED", conversions=2.0),
    ]

    result = tools.call_tool("ads_sign_up_count", {"customer_id": ADS_ID, **WINDOW})

    assert result["campaigns"] == [{"id": 1, "name": "Water purifier - UK", "google_recorded_conversions": 5.0}]
    assert result["total_google_recorded_conversions"] == 5.0


def test_sign_up_count_reports_the_named_projects_total_next_to_googles_conversions(fake_google, named_project):
    fake_google.rows = [campaign_row(1, "Water purifier - UK", "ENABLED", conversions=5.0)]

    result = tools.call_tool("ads_sign_up_count", {"customer_id": ADS_ID, **WINDOW, "project": PROJECT})

    assert result["total_google_recorded_conversions"] == 5.0
    assert result["landing_page_sign_ups"]["status"] == "READ"
    assert result["landing_page_sign_ups"]["sign_ups"] == 2


def test_no_project_named_is_unreadable_and_not_replaced_by_googles_conversions(fake_google, named_project):
    fake_google.rows = [campaign_row(1, "Water purifier - UK", "ENABLED", conversions=5.0)]

    result = tools.call_tool("ads_sign_up_count", {"customer_id": ADS_ID, **WINDOW})

    assert result["landing_page_sign_ups"]["status"] == "UNREADABLE"
    assert result["landing_page_sign_ups"]["sign_ups"] is None
    assert result["total_google_recorded_conversions"] == 5.0
    assert fake_google.calls == ["search"]
    assert named_project.calls == []


def test_an_unreadable_landing_page_is_not_replaced_by_googles_conversions(fake_google, named_project):
    fake_google.rows = [campaign_row(1, "Water purifier - UK", "ENABLED", conversions=5.0)]
    named_project.error = D1Error("HTTP 500")

    result = tools.call_tool("ads_sign_up_count", {"customer_id": ADS_ID, **WINDOW, "project": PROJECT})

    assert result["landing_page_sign_ups"]["status"] == "UNREADABLE"
    assert result["landing_page_sign_ups"]["sign_ups"] is None
    assert result["total_google_recorded_conversions"] == 5.0


def test_a_bad_landing_page_start_date_is_refused_before_google_or_the_landing_page_is_called(
    fake_google, named_project
):
    with pytest.raises(ValueError):
        tools.call_tool(
            "ads_sign_up_count",
            {"customer_id": ADS_ID, **WINDOW, "project": PROJECT, "landing_page_start_date": "2026/12/01"},
        )

    assert fake_google.calls == []
    assert named_project.calls == []


@pytest.mark.parametrize(
    "window",
    [
        pytest.param({"date_range_start": "2026-12-31", "date_range_end": "2026-12-01"}, id="end-before-start"),
        pytest.param({"date_range_start": "2026/12/01", "date_range_end": "2026-12-31"}, id="bad-start-format"),
        pytest.param({"date_range_end": "2026-12-31"}, id="no-start"),
    ],
)
@pytest.mark.parametrize("name", ["ads_spend", "ads_search_terms", "ads_sign_up_count"])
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


UK_GEO = "geoTargetConstants/2826"
ENGLISH = "languageConstants/1000"


def test_keyword_ideas_uses_the_united_kingdom_and_english_when_geo_and_language_are_omitted(keyword_ideas_api):
    tools.call_tool("ads_keyword_ideas", {"customer_id": ADS_ID, "seed_keywords": ["water filter"]})

    [body] = keyword_ideas_api
    assert body["geoTargetConstants"] == [UK_GEO]
    assert body["language"] == ENGLISH


def test_estimate_uses_the_united_kingdom_and_english_when_geo_and_language_are_omitted(fake_google):
    tools.call_tool("ads_estimate", {"customer_id": ADS_ID, "keywords": [{"text": "water filter"}]})

    [request] = fake_google.forecast_requests
    assert list(request.campaign.geo_target_constants) == [UK_GEO]
    assert list(request.campaign.language_constants) == [ENGLISH]


@pytest.mark.parametrize("geo, language", [("2840", "1002"), ("2250", "1001")], ids=["usa-french", "france-german"])
def test_keyword_ideas_sends_an_explicit_geo_and_language_unchanged(geo, language, keyword_ideas_api):
    tools.call_tool(
        "ads_keyword_ideas",
        {"customer_id": ADS_ID, "seed_keywords": ["water filter"], "geo_target_id": geo, "language_id": language},
    )

    [body] = keyword_ideas_api
    assert body["geoTargetConstants"] == [f"geoTargetConstants/{geo}"]
    assert body["language"] == f"languageConstants/{language}"


@pytest.mark.parametrize("geo, language", [("2840", "1002"), ("2250", "1001")], ids=["usa-french", "france-german"])
def test_estimate_sends_an_explicit_geo_and_language_unchanged(geo, language, fake_google):
    tools.call_tool(
        "ads_estimate",
        {"customer_id": ADS_ID, "keywords": [{"text": "water filter"}], "geo_target_id": geo, "language_id": language},
    )

    [request] = fake_google.forecast_requests
    assert list(request.campaign.geo_target_constants) == [f"geoTargetConstants/{geo}"]
    assert list(request.campaign.language_constants) == [f"languageConstants/{language}"]
