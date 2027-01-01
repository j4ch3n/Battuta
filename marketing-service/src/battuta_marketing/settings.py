"""The service's settings: defaults for locations, languages and day limits, and the Cloudflare account ID and read-only token
for the sign-up totals. load() runs on each call, so the environment is read at call time."""

import os
from dataclasses import dataclass, field

from adloop.config import SafetyConfig

CLOUDFLARE_ACCOUNT_VARIABLE = "BATTUTA_CLOUDFLARE_ACCOUNT_ID"
CLOUDFLARE_READ_TOKEN_VARIABLE = "BATTUTA_CLOUDFLARE_D1_READ_TOKEN"
# AdLoop's default audit log. Tests point this at a temporary file.
DEFAULT_AUDIT_LOG_FILE = SafetyConfig().log_file
DEFAULT_LOCATION = ("2826",)  # United Kingdom
DEFAULT_LANGUAGE_ID = "1000"  # English
MIN_CAMPAIGN_DAYS = 3
MAX_CAMPAIGN_DAYS = 90


@dataclass(frozen=True)
class Settings:
    audit_log_file: str
    default_location: tuple[str, ...]
    default_language_id: str
    min_campaign_days: int
    max_campaign_days: int
    cloudflare_account_id: str = ""
    cloudflare_read_token: str = field(default="", repr=False)


def load() -> Settings:
    return Settings(
        audit_log_file=DEFAULT_AUDIT_LOG_FILE,
        default_location=DEFAULT_LOCATION,
        default_language_id=DEFAULT_LANGUAGE_ID,
        min_campaign_days=MIN_CAMPAIGN_DAYS,
        max_campaign_days=MAX_CAMPAIGN_DAYS,
        cloudflare_account_id=os.environ.get(CLOUDFLARE_ACCOUNT_VARIABLE, "").strip(),
        cloudflare_read_token=os.environ.get(CLOUDFLARE_READ_TOKEN_VARIABLE, "").strip(),
    )

