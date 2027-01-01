"""Project config model contracts: optional ads section and its strict fields."""

import pytest
from pydantic import ValidationError

from battuta_project.models import ProjectConfig

INVALID_ADS_IDS = ["12345", "123-456-789", "1234-567-890", "12345678901", "abc-def-ghij", "123 456 7890", "", "   "]


def test_project_without_ads_section_loads():
    config = ProjectConfig.model_validate({"version": 1})
    assert config.ads is None


def test_ads_section_with_customer_id_only_loads():
    config = ProjectConfig.model_validate({"version": 1, "ads": {"customer_id": "1234567890"}})
    assert config.ads.customer_id == "1234567890"
    assert config.ads.login_customer_id is None


def test_ads_section_with_login_customer_id_loads():
    config = ProjectConfig.model_validate(
        {"version": 1, "ads": {"customer_id": "1234567890", "login_customer_id": "0987654321"}}
    )
    assert config.ads.login_customer_id == "0987654321"


@pytest.mark.parametrize(
    "ads",
    [
        {"login_customer_id": "0987654321"},
        {"customer_id": ""},
        {"customer_id": "   "},
    ],
    ids=["missing-customer-id", "empty-customer-id", "blank-customer-id"],
)
def test_ads_section_requires_customer_id(ads):
    with pytest.raises(ValidationError):
        ProjectConfig.model_validate({"version": 1, "ads": ads})


@pytest.mark.parametrize("customer_id", ["123-456-7890", "1234567890"], ids=["hyphenated", "digits"])
def test_ads_customer_id_is_stored_as_ten_digits(customer_id):
    config = ProjectConfig.model_validate({"version": 1, "ads": {"customer_id": customer_id}})
    assert config.ads.customer_id == "1234567890"


@pytest.mark.parametrize("login_customer_id", ["123-456-7890", "1234567890"], ids=["hyphenated", "digits"])
def test_ads_login_customer_id_is_stored_as_ten_digits(login_customer_id):
    config = ProjectConfig.model_validate(
        {"version": 1, "ads": {"customer_id": "1234567890", "login_customer_id": login_customer_id}}
    )
    assert config.ads.login_customer_id == "1234567890"


@pytest.mark.parametrize("value", INVALID_ADS_IDS, ids=repr)
def test_ads_customer_id_outside_google_formats_is_refused(value):
    with pytest.raises(ValidationError):
        ProjectConfig.model_validate({"version": 1, "ads": {"customer_id": value}})


@pytest.mark.parametrize("value", INVALID_ADS_IDS, ids=repr)
def test_ads_login_customer_id_outside_google_formats_is_refused(value):
    with pytest.raises(ValidationError):
        ProjectConfig.model_validate({"version": 1, "ads": {"customer_id": "1234567890", "login_customer_id": value}})


def test_ads_section_rejects_unknown_key():
    with pytest.raises(ValidationError):
        ProjectConfig.model_validate({"version": 1, "ads": {"customer_id": "1234567890", "budget": 10}})


def test_ads_section_with_landing_slug_only_loads_without_customer_id():
    config = ProjectConfig.model_validate({"version": 1, "ads": {"landing_slug": "atlas-landing"}})
    assert config.ads.customer_id is None
    assert config.ads.login_customer_id is None
    assert config.ads.landing_slug == "atlas-landing"


def test_ads_section_with_customer_id_and_landing_slug_loads():
    config = ProjectConfig.model_validate(
        {"version": 1, "ads": {"customer_id": "1234567890", "landing_slug": "atlas-landing"}}
    )
    assert config.ads.customer_id == "1234567890"
    assert config.ads.landing_slug == "atlas-landing"


def test_ads_section_without_landing_slug_keeps_it_unset():
    config = ProjectConfig.model_validate({"version": 1, "ads": {"customer_id": "1234567890"}})
    assert config.ads.landing_slug is None


@pytest.mark.parametrize(
    "ads",
    [
        {},
        {"login_customer_id": "0987654321"},
        {"customer_id": None, "landing_slug": None},
        {"landing_slug": ""},
        {"landing_slug": "   "},
    ],
    ids=["empty", "login-only", "both-null", "empty-slug", "blank-slug"],
)
def test_ads_section_needs_customer_id_or_landing_slug(ads):
    with pytest.raises(ValidationError):
        ProjectConfig.model_validate({"version": 1, "ads": ads})
