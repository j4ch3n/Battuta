"""The service's settings: defaults for locations, languages, day limits and the landing page, and the landing-page
address from the environment. load() runs on each call, so the address is read at call time."""

import os
from dataclasses import dataclass

from adloop.config import SafetyConfig

LANDING_PAGE_VARIABLE = "BATTUTA_MARKETING_SIGN_UP_COUNT_URL"
LANDING_PAGE_TIMEOUT_SECONDS = 10
# AdLoop's default audit log. Tests point this at a temporary file.
DEFAULT_AUDIT_LOG_FILE = SafetyConfig().log_file
DEFAULT_LOCATION = ("2826",)  # United Kingdom
DEFAULT_LANGUAGE_ID = "1000"  # English
MIN_CAMPAIGN_DAYS = 3
MAX_CAMPAIGN_DAYS = 90


@dataclass(frozen=True)
class Settings:
    landing_page_address: str
    landing_page_timeout_seconds: int
    audit_log_file: str
    default_location: tuple[str, ...]
    default_language_id: str
    min_campaign_days: int
    max_campaign_days: int


def load() -> Settings:
    return Settings(
        landing_page_address=os.environ.get(LANDING_PAGE_VARIABLE, "").strip(),
        landing_page_timeout_seconds=LANDING_PAGE_TIMEOUT_SECONDS,
        audit_log_file=DEFAULT_AUDIT_LOG_FILE,
        default_location=DEFAULT_LOCATION,
        default_language_id=DEFAULT_LANGUAGE_ID,
        min_campaign_days=MIN_CAMPAIGN_DAYS,
        max_campaign_days=MAX_CAMPAIGN_DAYS,
    )
