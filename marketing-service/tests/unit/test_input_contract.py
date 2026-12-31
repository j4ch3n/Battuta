"""The input contract, checked through call_tool: a value the schema refuses is refused before any Google call, naming
its field; a value it accepts is not refused by the contract. A few cases per rule, against the fake client.
"""

import pytest

from battuta_marketing import tools

pytestmark = pytest.mark.usefixtures("no_sockets")

ADS_ID = "123-456-7890"
WINDOW = {"date_range_start": "2026-12-01", "date_range_end": "2026-12-31"}
CREATE = {
    "customer_id": ADS_ID,
    "campaign_name": "Water purifier - UK",
    "total_budget": 300,
    "start_date": "2027-01-10",
    "end_date": "2027-02-09",
    "max_cpc": 1.5,
    "owner_confirmed": False,
}


@pytest.mark.parametrize("flag", [{}, {"owner_confirmed": "true"}, {"owner_confirmed": 1}, {"owner_confirmed": None}])
@pytest.mark.parametrize(
    "name, base",
    [
        ("ads_enable_campaign", {"customer_id": ADS_ID, "campaign_id": 1}),
        ("ads_create_search_campaign", {key: value for key, value in CREATE.items() if key != "owner_confirmed"}),
        ("ads_add_keywords", {"customer_id": ADS_ID, "ad_group_id": 555, "keywords": [{"text": "water", "match_type": "PHRASE"}]}),
    ],
)
def test_the_owner_flag_must_be_a_real_boolean_and_is_refused_before_google(name, base, flag, fake_google):
    with pytest.raises(ValueError, match="owner_confirmed"):
        tools.call_tool(name, {**base, **flag})

    assert fake_google.calls == []


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("ads_add_keywords", {"customer_id": ADS_ID, "ad_group_id": 555, "keywords": [{"text": "water", "match_type": "exact"}], "owner_confirmed": False}),
        ("ads_add_negative_keywords", {"customer_id": ADS_ID, "campaign_id": 1, "keywords": ["free"], "match_type": "exact", "owner_confirmed": False}),
        ("ads_estimate", {"customer_id": ADS_ID, "keywords": [{"text": "water", "match_type": "exact"}]}),
    ],
)
def test_a_lowercase_match_type_is_refused_naming_the_field_and_the_allowed_values(name, arguments, fake_google):
    with pytest.raises(ValueError, match="match_type") as refusal:
        tools.call_tool(name, arguments)

    assert "EXACT" in str(refusal.value)
    assert fake_google.calls == []


@pytest.mark.parametrize(
    "name, arguments, field",
    [
        ("ads_campaign_status", {"customer_id": ADS_ID, "login_customer_id": None}, "login_customer_id"),
        ("ads_spend", {"customer_id": ADS_ID, "login_customer_id": None, **WINDOW}, "login_customer_id"),
        ("ads_estimate", {"customer_id": ADS_ID, "keywords": [{"text": "water"}], "forecast_days": True}, "forecast_days"),
        ("ads_create_search_campaign", {**CREATE, "total_budget": "300"}, "total_budget"),
        ("ads_spend", {"customer_id": ADS_ID, "date_range_start": 20261201, "date_range_end": "2026-12-31"}, "date_range_start"),
        ("ads_spend", {"customer_id": ADS_ID, "date_range_start": "2026-1-01", "date_range_end": "2026-12-31"}, "date_range_start"),
        ("ads_keyword_ideas", {"customer_id": ADS_ID, "seed_keywords": ["water"], "geo_target_id": 2826}, "geo_target_id"),
    ],
)
def test_a_value_the_schema_refuses_is_refused_before_google_naming_its_field(name, arguments, field, fake_google):
    with pytest.raises(ValueError, match=field):
        tools.call_tool(name, arguments)

    assert fake_google.calls == []


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("ads_campaign_status", {"customer_id": "1234567890"}),
        ("ads_spend", {"customer_id": ADS_ID, **WINDOW}),
    ],
)
def test_a_value_the_schema_accepts_is_not_refused_by_the_contract(name, arguments, fake_google):
    tools.call_tool(name, arguments)

    assert fake_google.calls
