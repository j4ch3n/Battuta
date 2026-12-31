"""The AdLoop config for one Google Ads account."""

from adloop.config import AdLoopConfig, AdsConfig, SafetyConfig


def config_for(customer_id: str, login: str = "", safety: SafetyConfig | None = None) -> AdLoopConfig:
    return AdLoopConfig(
        ads=AdsConfig(customer_id=customer_id, login_customer_id=login),
        safety=safety or SafetyConfig(),
    )
